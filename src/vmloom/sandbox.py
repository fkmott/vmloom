"""Interpréteur de scripts intégré : Code Mode SANS programme externe.

Pourquoi : le bac à sable par défaut (Monty) lance `monty.exe`, que certaines stratégies de contrôle
d'application Windows (Smart App Control, WDAC) bloquent. Ici, le script de l'IA n'est JAMAIS passé à
exec()/eval() : on parcourt son arbre syntaxique et on n'exécute que ce qui est explicitement autorisé.

Ce qui est autorisé : variables, nombres/chaînes/listes/dicts/tuples/ensembles, if/for/while/try-except/raise,
compréhensions, f-strings, lambdas, `await call_tool(...)`, et une liste blanche de fonctions et de méthodes.
Interdit : import, def/class, with, accès aux attributs (sauf appels de méthodes en liste blanche), noms en `__`.
Limites : nombre d'étapes, durée (hors temps d'attente des outils), tailles de chaînes/collections, ranges.
Cet interpréteur est du code récent : Monty reste préféré quand il fonctionne (sandbox: auto).
"""
from __future__ import annotations
import ast, asyncio, operator, time
from typing import Any, Callable

MAX_STEPS = 300_000
MAX_SECONDS = 30.0          # hors temps passé dans les outils
MAX_ITEMS = 100_000
MAX_STR = 1_000_000
MAX_RANGE = 100_000
MAX_DEPTH = 60
MAX_CODE = 100_000


class ScriptError(Exception):
    """Erreur du script (syntaxe, nom inconnu, fonctionnalité non supportée...). Rattrapable par `except Exception`."""


class _Limit(BaseException):
    """Limite de ressources : jamais rattrapable par le script."""


class _Return(BaseException):
    def __init__(self, value):
        self.value = value


class _Break(BaseException): ...
class _Continue(BaseException): ...


class _Pending:
    """Résultat d'un appel d'outil pas encore attendu (`await` requis)."""
    __slots__ = ("coro",)

    def __init__(self, coro):
        self.coro = coro


class _Builtin:
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name


class _Lambda:
    __slots__ = ("params", "body", "env")

    def __init__(self, params, body, env):
        self.params, self.body, self.env = params, body, env


class _Env:
    __slots__ = ("vars", "parent")

    def __init__(self, parent=None):
        self.vars, self.parent = {}, parent

    def find(self, name):
        e = self
        while e is not None:
            if name in e.vars:
                return e
            e = e.parent
        return None


_EXC = {"Exception": Exception, "ValueError": ValueError, "KeyError": KeyError, "TypeError": TypeError,
        "IndexError": IndexError, "ZeroDivisionError": ZeroDivisionError, "RuntimeError": RuntimeError}
_TYPES = {"int": int, "float": float, "str": str, "bool": bool, "list": list, "dict": dict, "set": set, "tuple": tuple}
_FUNCS = {"len", "range", "sorted", "reversed", "enumerate", "zip", "min", "max", "sum", "any", "all",
          "abs", "round", "isinstance", "print"}
_PLAIN = (int, float, str, bool, type(None), list, dict, tuple, set)

_METHODS = {
    str: {"lower", "upper", "strip", "lstrip", "rstrip", "split", "rsplit", "join", "startswith", "endswith",
          "replace", "find", "rfind", "count", "isdigit", "isalpha", "isalnum", "title", "capitalize",
          "splitlines", "partition", "rpartition", "removeprefix", "removesuffix", "zfill", "center",
          "ljust", "rjust", "casefold", "swapcase", "index"},
    list: {"append", "extend", "pop", "index", "count", "reverse", "copy", "insert", "remove", "clear", "sort"},
    dict: {"get", "keys", "values", "items", "update", "pop", "setdefault", "copy", "clear"},
    set: {"add", "discard", "remove", "union", "intersection", "difference", "update", "copy", "issubset"},
    tuple: {"count", "index"},
}
_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_CMPOPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
           ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not}


def _plain(v: Any, depth: int = 0) -> Any:
    """Convertit en types JSON simples (jamais d'objet arbitraire dans le script)."""
    if depth > 30:
        return str(v)
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (list, tuple, set, frozenset)):
        out = [_plain(x, depth + 1) for x in v]
        return tuple(out) if isinstance(v, tuple) else (set(out) if isinstance(v, (set, frozenset)) else out)
    if isinstance(v, dict):
        return {(_plain(k, depth + 1) if not isinstance(k, str) else k): _plain(x, depth + 1) for k, x in v.items()}
    for attr in ("model_dump", "_asdict"):
        fn = getattr(v, attr, None)
        if callable(fn):
            try:
                return _plain(fn(), depth + 1)
            except Exception:
                break
    return str(v)


class _Interp:
    def __init__(self, ext: dict[str, Callable], max_steps: int, max_seconds: float):
        self.ext, self.max_steps, self.max_seconds = ext, max_steps, max_seconds
        self.steps, self.host_time, self.start, self.depth = 0, 0.0, time.monotonic(), 0
        self._exc_stack: list[BaseException] = []
        self.pending: list[_Pending] = []

    # ---- limites ---------------------------------------------------------------
    async def tick(self) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            raise _Limit(f"step limit exceeded ({self.max_steps})")
        if self.steps % 400 == 0:
            if time.monotonic() - self.start - self.host_time > self.max_seconds:
                raise _Limit(f"time limit exceeded ({self.max_seconds}s of script time)")
            await asyncio.sleep(0)          # laisse l'annulation / le timeout agir

    @staticmethod
    def guard(v):
        t = type(v)
        if t is str and len(v) > MAX_STR:
            raise _Limit("string too large")
        if t in (list, tuple, set, dict) and len(v) > MAX_ITEMS:
            raise _Limit("collection too large")
        return v

    # ---- exécution ---------------------------------------------------------------
    async def run_module(self, body: list[ast.stmt], env: _Env):
        last = None
        try:
            for stmt in body:
                if isinstance(stmt, ast.Expr):
                    last = await self.ev(stmt.value, env)
                else:
                    last = None
                    await self.exec_stmt(stmt, env)
        except _Return as r:
            return r.value
        return last

    async def block(self, stmts, env):
        for s in stmts:
            await self.exec_stmt(s, env)

    async def exec_stmt(self, n: ast.stmt, env: _Env) -> None:
        await self.tick()
        t = type(n)
        if t is ast.Expr:
            await self.ev(n.value, env)
        elif t is ast.Assign:
            val = await self.ev(n.value, env)
            for target in n.targets:
                await self.assign(target, val, env)
        elif t is ast.AugAssign:
            cur = await self.ev(self._as_load(n.target), env)
            await self.assign(n.target, self.binop(type(n.op), cur, await self.ev(n.value, env)), env)
        elif t is ast.If:
            await self.block(n.body if self.truthy(await self.ev(n.test, env)) else n.orelse, env)
        elif t is ast.For:
            it = await self.iterate(await self.ev(n.iter, env))
            broke = False
            for item in it:
                await self.assign(n.target, item, env)
                try:
                    await self.block(n.body, env)
                except _Break:
                    broke = True
                    break
                except _Continue:
                    continue
            if not broke:
                await self.block(n.orelse, env)
        elif t is ast.While:
            while self.truthy(await self.ev(n.test, env)):
                await self.tick()
                try:
                    await self.block(n.body, env)
                except _Break:
                    break
                except _Continue:
                    continue
        elif t is ast.Break:
            raise _Break()
        elif t is ast.Continue:
            raise _Continue()
        elif t is ast.Pass:
            return
        elif t is ast.Return:
            raise _Return(None if n.value is None else await self.ev(n.value, env))
        elif t is ast.Try:
            await self.exec_try(n, env)
        elif t is ast.Raise:
            await self.exec_raise(n, env)
        elif t is ast.Assert:
            if not self.truthy(await self.ev(n.test, env)):
                raise AssertionError("" if n.msg is None else str(await self.ev(n.msg, env)))
        elif t is ast.Delete:
            for target in n.targets:
                if isinstance(target, ast.Subscript):
                    del (await self.ev(target.value, env))[await self.ev(target.slice, env)]
                else:
                    raise ScriptError("only 'del x[key]' is supported")
        else:
            raise ScriptError(f"'{t.__name__}' is not supported in vmloom scripts "
                              "(no import, def, class, with, global...)")

    async def exec_try(self, n: ast.Try, env: _Env) -> None:
        try:
            try:
                await self.block(n.body, env)
            except Exception as exc:                      # _Limit/_Return/... sont des BaseException : jamais ici
                for h in n.handlers:
                    if await self.handler_matches(h, exc, env):
                        if h.name:
                            env.vars[h.name] = str(exc)   # `e` = message (chaîne)
                        self._exc_stack.append(exc)
                        try:
                            await self.block(h.body, env)
                        finally:
                            self._exc_stack.pop()
                        break
                else:
                    raise
            else:
                await self.block(n.orelse, env)
        finally:
            await self.block(n.finalbody, env)

    async def handler_matches(self, h: ast.ExceptHandler, exc: Exception, env: _Env) -> bool:
        if h.type is None:
            return True
        names = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
        classes = []
        for nm in names:
            if not isinstance(nm, ast.Name) or nm.id not in _EXC:
                raise ScriptError("except: use Exception, ValueError, KeyError, TypeError, IndexError, "
                                  "ZeroDivisionError or RuntimeError")
            classes.append(_EXC[nm.id])
        return isinstance(exc, tuple(classes))

    async def exec_raise(self, n: ast.Raise, env: _Env) -> None:
        if n.exc is None:
            if self._exc_stack:
                raise self._exc_stack[-1]
            raise RuntimeError("no active exception to re-raise")
        node = n.exc
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _EXC:
            msg = "" if not node.args else str(await self.ev(node.args[0], env))
            raise _EXC[node.func.id](msg)
        if isinstance(node, ast.Name) and node.id in _EXC:
            raise _EXC[node.id]()
        raise ScriptError("raise: use raise Exception('message')")

    @staticmethod
    def _as_load(target):
        if isinstance(target, (ast.Name, ast.Subscript)):
            node = ast.copy_location(type(target)(**{f: getattr(target, f) for f in target._fields if f != "ctx"},
                                                 ctx=ast.Load()), target)
            return node
        raise ScriptError("unsupported assignment target")

    async def assign(self, target, value, env: _Env) -> None:
        t = type(target)
        if t is ast.Name:
            self.check_name(target.id)
            e = env.find(target.id) or env
            e.vars[target.id] = value
        elif t in (ast.Tuple, ast.List):
            items = await self.iterate(value)
            if len(items) != len(target.elts):
                raise ValueError(f"cannot unpack {len(items)} values into {len(target.elts)} names")
            for sub, item in zip(target.elts, items):
                await self.assign(sub, item, env)
        elif t is ast.Subscript:
            obj = await self.ev(target.value, env)
            key = await self.ev(target.slice, env)
            if type(obj) not in (list, dict):
                raise TypeError("item assignment is only supported on lists and dicts")
            obj[key] = value
            self.guard(obj)
        else:
            raise ScriptError("unsupported assignment target (attributes cannot be assigned)")

    @staticmethod
    def check_name(name: str) -> None:
        if "__" in name:
            raise ScriptError("names containing '__' are not allowed")

    @staticmethod
    def truthy(v) -> bool:
        return bool(v)

    async def iterate(self, v) -> list:
        t = type(v)
        if t in (list, tuple, set):
            return list(v)
        if t is dict:
            return list(v.keys())
        if t is str:
            return list(v)
        raise TypeError(f"'{t.__name__}' object is not iterable")

    # ---- expressions --------------------------------------------------------------
    async def ev(self, n: ast.expr, env: _Env):
        await self.tick()
        self.depth += 1
        try:
            if self.depth > MAX_DEPTH:
                raise _Limit("expression nested too deeply")
            return await self._ev(n, env)
        finally:
            self.depth -= 1

    async def _ev(self, n, env):
        t = type(n)
        if t is ast.Constant:
            if isinstance(n.value, (bytes, complex)) or n.value is Ellipsis:
                raise ScriptError("unsupported constant")
            return n.value
        if t is ast.Name:
            return self.lookup(n.id, env)
        if t is ast.JoinedStr:
            out = []
            for part in n.values:
                if isinstance(part, ast.Constant):
                    out.append(part.value)
                else:
                    val = await self.ev(part.value, env)
                    if part.conversion == 115:
                        val = str(val)
                    elif part.conversion == 114:
                        val = repr(val)
                    elif part.conversion == 97:
                        val = ascii(val)
                    spec = "" if part.format_spec is None else await self.ev(part.format_spec, env)
                    out.append(format(val, spec))
            return self.guard("".join(out))
        if t is ast.BinOp:
            return self.binop(type(n.op), await self.ev(n.left, env), await self.ev(n.right, env))
        if t is ast.UnaryOp:
            v = await self.ev(n.operand, env)
            if isinstance(n.op, ast.Not):
                return not v
            if isinstance(n.op, ast.USub):
                return -v
            if isinstance(n.op, ast.UAdd):
                return +v
            raise ScriptError("unsupported unary operator")
        if t is ast.BoolOp:
            val = None
            for node in n.values:
                val = await self.ev(node, env)
                if isinstance(n.op, ast.And) and not val:
                    return val
                if isinstance(n.op, ast.Or) and val:
                    return val
            return val
        if t is ast.Compare:
            left = await self.ev(n.left, env)
            for op, comp in zip(n.ops, n.comparators):
                right = await self.ev(comp, env)
                if isinstance(op, (ast.In, ast.NotIn)):
                    if type(right) not in (str, list, tuple, set, dict):
                        raise TypeError("'in' needs a string, list, tuple, set or dict")
                    ok = left in right
                    ok = ok if isinstance(op, ast.In) else not ok
                else:
                    fn = _CMPOPS.get(type(op))
                    if fn is None:
                        raise ScriptError("unsupported comparison")
                    ok = fn(left, right)
                if not ok:
                    return False
                left = right
            return True
        if t is ast.IfExp:
            return await self.ev(n.body if await self.ev(n.test, env) else n.orelse, env)
        if t is ast.List:
            return self.guard([await self.ev(e, env) for e in n.elts])
        if t is ast.Tuple:
            return tuple([await self.ev(e, env) for e in n.elts])
        if t is ast.Set:
            return self.guard({await self.ev(e, env) for e in n.elts})
        if t is ast.Dict:
            out = {}
            for k, v in zip(n.keys, n.values):
                if k is None:
                    raise ScriptError("dict unpacking (**) is not supported")
                out[await self.ev(k, env)] = await self.ev(v, env)
            return self.guard(out)
        if t is ast.Subscript:
            obj = await self.ev(n.value, env)
            if type(obj) not in (list, tuple, str, dict):
                raise TypeError(f"'{type(obj).__name__}' object is not subscriptable")
            return obj[await self.slice_value(n.slice, env)]
        if t is ast.Await:
            v = await self.ev(n.value, env)
            if not isinstance(v, _Pending):
                raise ScriptError("'await' is only for call_tool(...) calls")
            t0 = time.monotonic()
            coro, v.coro = v.coro, None
            if coro is None:
                raise ScriptError("this call was already awaited")
            try:
                return _plain(await coro)
            finally:
                self.host_time += time.monotonic() - t0
        if t is ast.Call:
            return await self.call(n, env)
        if t is ast.Lambda:
            params = [a.arg for a in n.args.args]
            if n.args.vararg or n.args.kwarg or n.args.kwonlyargs or n.args.defaults:
                raise ScriptError("lambda: only simple positional parameters")
            return _Lambda(params, n.body, env)
        if t in (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp):
            return await self.comprehension(n, env)
        raise ScriptError(f"'{t.__name__}' is not supported in vmloom scripts")

    async def slice_value(self, s, env):
        if isinstance(s, ast.Slice):
            parts = [None if x is None else await self.ev(x, env) for x in (s.lower, s.upper, s.step)]
            return slice(*parts)
        return await self.ev(s, env)

    def lookup(self, name: str, env: _Env):
        self.check_name(name)
        e = env.find(name)
        if e is not None:
            return e.vars[name]
        if name in self.ext:
            return _ExtRef(name)
        if name in _FUNCS:
            return _Builtin(name)
        if name in _TYPES:
            return _TypeRef(name)
        if name in _EXC:
            return _TypeRef(name)
        raise ScriptError(f"name '{name}' is not defined")

    def binop(self, op, a, b):
        if op is ast.Pow:
            if type(a) in (int, float) and type(b) in (int, float) and abs(b) <= 64 and abs(a) <= 10**6:
                return a ** b
            raise ScriptError("'**' is limited to small numbers")
        fn = _BINOPS.get(op)
        if fn is None:
            raise ScriptError("unsupported operator")
        if op is ast.Mult:
            for seq, k in ((a, b), (b, a)):
                if type(seq) in (str, list, tuple) and type(k) is int and k * len(seq) > MAX_STR:
                    raise _Limit("result too large")
        if type(a) not in _PLAIN or type(b) not in _PLAIN:
            raise TypeError("unsupported operand types")
        return self.guard(fn(a, b))

    async def comprehension(self, n, env: _Env):
        results: list = []
        pairs: dict = {}

        async def rec(i: int, scope: _Env):
            if i == len(n.generators):
                if isinstance(n, ast.DictComp):
                    pairs[await self.ev(n.key, scope)] = await self.ev(n.value, scope)
                else:
                    results.append(await self.ev(n.elt, scope))
                if len(results) + len(pairs) > MAX_ITEMS:
                    raise _Limit("collection too large")
                return
            g = n.generators[i]
            if g.is_async:
                raise ScriptError("async comprehensions are not supported")
            for item in await self.iterate(await self.ev(g.iter, scope)):
                inner = _Env(scope)
                await self.assign(g.target, item, inner)
                if all([self.truthy(await self.ev(c, inner)) for c in g.ifs]):
                    await rec(i + 1, inner)

        await rec(0, _Env(env))
        if isinstance(n, ast.DictComp):
            return pairs
        return set(results) if isinstance(n, ast.SetComp) else results

    # ---- appels ------------------------------------------------------------------------
    async def call(self, n: ast.Call, env: _Env):
        if any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords):
            raise ScriptError("*args / **kwargs are not supported")
        if isinstance(n.func, ast.Attribute):
            obj = await self.ev(n.func.value, env)
            args = [await self.ev(a, env) for a in n.args]
            kwargs = {k.arg: await self.ev(k.value, env) for k in n.keywords}
            return await self.call_method(obj, n.func.attr, args, kwargs)
        fn = await self.ev(n.func, env)
        args = [await self.ev(a, env) for a in n.args]
        kwargs = {k.arg: await self.ev(k.value, env) for k in n.keywords}
        return await self.call_value(fn, args, kwargs)

    async def call_value(self, fn, args, kwargs):
        if isinstance(fn, _ExtRef):
            p = _Pending(self.ext[fn.name](*args, **kwargs))
            self.pending.append(p)
            return p
        if isinstance(fn, _Lambda):
            if len(args) != len(fn.params) or kwargs:
                raise TypeError("lambda called with the wrong arguments")
            scope = _Env(fn.env)
            scope.vars.update(zip(fn.params, args))
            return await self.ev(fn.body, scope)
        if isinstance(fn, _Builtin):
            return await self.builtin(fn.name, args, kwargs)
        if isinstance(fn, _TypeRef):
            return self.convert(fn.name, args)
        raise TypeError("object is not callable")

    def convert(self, name: str, args):
        if name in _EXC:
            return _EXC[name](*[str(a) for a in args])
        typ = _TYPES[name]
        if name in ("list", "tuple", "set", "dict") and args and type(args[0]) not in (list, tuple, set, dict, str):
            raise TypeError(f"{name}() needs a list, tuple, set, dict or string")
        if name == "str" and args and type(args[0]) not in _PLAIN:
            raise TypeError("str() on an unsupported value")
        return self.guard(typ(*args))

    async def key_func(self, key):
        if key is None:
            return None
        return lambda v: v   # remplacé par évaluation asynchrone dans keys()

    async def keys(self, items: list, key) -> list:
        if key is None:
            return items
        return [await self.call_value(key, [x], {}) for x in items]

    async def builtin(self, name: str, args, kwargs):
        if name == "len":
            if type(args[0]) not in (str, list, tuple, set, dict):
                raise TypeError("len() needs a string, list, tuple, set or dict")
            return len(args[0])
        if name == "range":
            r = range(*args)
            if len(r) > MAX_RANGE:
                raise _Limit(f"range too large (max {MAX_RANGE})")
            return list(r)
        if name == "sorted":
            items = await self.iterate(args[0])
            ks = await self.keys(items, kwargs.get("key"))
            order = sorted(range(len(items)), key=lambda i: ks[i], reverse=bool(kwargs.get("reverse", False)))
            return [items[i] for i in order]
        if name == "reversed":
            return list(reversed(await self.iterate(args[0])))
        if name == "enumerate":
            return list(enumerate(await self.iterate(args[0]), kwargs.get("start", args[1] if len(args) > 1 else 0)))
        if name == "zip":
            return list(zip(*[await self.iterate(a) for a in args]))
        if name in ("min", "max"):
            items = await self.iterate(args[0]) if len(args) == 1 else list(args)
            if not items:
                if "default" in kwargs:
                    return kwargs["default"]
                raise ValueError(f"{name}() of an empty sequence")
            ks = await self.keys(items, kwargs.get("key"))
            pick = min if name == "min" else max
            return items[pick(range(len(items)), key=lambda i: ks[i])]
        if name == "sum":
            return sum(await self.iterate(args[0]), *(args[1:] or []))
        if name == "any":
            return any(await self.iterate(args[0]))
        if name == "all":
            return all(await self.iterate(args[0]))
        if name == "abs":
            return abs(args[0])
        if name == "round":
            return round(*args)
        if name == "isinstance":
            kinds = args[1] if isinstance(args[1], tuple) else (args[1],)
            if not all(isinstance(k, _TypeRef) and k.name in _TYPES for k in kinds):
                raise TypeError("isinstance() supports int, float, str, bool, list, dict, set, tuple")
            return isinstance(args[0], tuple(_TYPES[k.name] for k in kinds))
        if name == "print":
            return None
        raise ScriptError(f"unknown function {name}")

    async def call_method(self, obj, name: str, args, kwargs):
        allowed = _METHODS.get(type(obj))
        if allowed is None or name not in allowed or name.startswith("_"):
            raise ScriptError(f"method '{name}' is not available on {type(obj).__name__}")
        if name in ("zfill", "center", "ljust", "rjust") and args and isinstance(args[0], int) and args[0] > 10_000:
            raise _Limit("width too large")
        if name == "sort":
            items = list(obj)
            ks = await self.keys(items, kwargs.get("key"))
            order = sorted(range(len(items)), key=lambda i: ks[i], reverse=bool(kwargs.get("reverse", False)))
            obj[:] = [items[i] for i in order]
            return None
        if name in ("join",) and args and type(args[0]) not in (list, tuple, set):
            raise TypeError("join() needs a list, tuple or set of strings")
        result = getattr(obj, name)(*args, **kwargs)
        if name in ("append", "extend", "insert", "update", "add", "setdefault"):
            self.guard(obj)
        return self.guard(result)


class _ExtRef:
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name


class _TypeRef:
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name


class BuiltinSandboxProvider:
    """Implémente l'interface SandboxProvider de FastMCP (run(code, inputs=..., external_functions=...))."""

    name = "builtin"

    def __init__(self, *, max_steps: int = MAX_STEPS, max_seconds: float = MAX_SECONDS):
        self.max_steps, self.max_seconds = max_steps, max_seconds

    async def run(self, code: str, *, inputs: dict[str, Any] | None = None,
                  external_functions: dict[str, Callable[..., Any]] | None = None) -> Any:
        if len(code) > MAX_CODE:
            raise ScriptError(f"script too long (max {MAX_CODE} characters)")
        try:
            tree = compile(code, "<vmloom-script>", "exec", dont_inherit=True,
                           flags=ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
            raise ScriptError(f"syntax error: {e}") from None
        interp = _Interp(external_functions or {}, self.max_steps, self.max_seconds)
        env = _Env()
        for k, v in (inputs or {}).items():
            env.vars[k] = _plain(v)
        try:
            result = await interp.run_module(tree.body, env)
        except _Limit as e:
            raise ScriptError(str(e)) from None
        except _Break:
            raise ScriptError("'break' outside a loop") from None
        except _Continue:
            raise ScriptError("'continue' outside a loop") from None
        except RecursionError:
            raise ScriptError("expression nested too deeply") from None
        finally:
            for p in interp.pending:            # appels jamais attendus : on les ferme proprement
                if p.coro is not None:
                    p.coro.close()
        if isinstance(result, (_Pending, _Lambda, _Builtin, _ExtRef, _TypeRef)):
            raise ScriptError("the script returned a function or an un-awaited call (use 'await call_tool(...)')")
        return _plain(result)
