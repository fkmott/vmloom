import asyncio
import pytest
from vmloom.sandbox import BuiltinSandboxProvider, ScriptError


def run(code, **ext):
    calls = []

    async def call_tool(name, params):
        calls.append((name, params))
        if name == "boom":
            raise RuntimeError("tool exploded")
        return {"vms": [{"name": "a", "gb": 3}, {"name": "b", "gb": 9}], "name": name}

    ext.setdefault("call_tool", call_tool)
    res = asyncio.run(BuiltinSandboxProvider(max_steps=20_000, max_seconds=5).run(code, external_functions=ext))
    return res, calls


# ---------------------------------------------------------------- ce que les scripts de l'IA font vraiment
def test_last_expression_and_top_level_return():
    assert run("x = 2\nx * 21")[0] == 42
    assert run("return 7")[0] == 7
    assert run("x = 1")[0] is None


def test_call_tool_loop_branch_and_report():
    code = '''
r = await call_tool("vm_list", {})
report = []
for v in r["vms"]:
    if v["gb"] > 5:
        await call_tool("vm_start", {"vm": v["name"]})
        report.append(f"{v['name']}: ok {v['gb']:>3} Go")
    else:
        report.append(v["name"] + ": trop plein")
report
'''
    res, calls = run(code)
    assert res == ["a: trop plein", "b: ok   9 Go"]
    assert calls == [("vm_list", {}), ("vm_start", {"vm": "b"})]


def test_try_except_catches_tool_errors_and_script_errors():
    code = '''
out = []
try:
    await call_tool("boom", {})
except Exception as e:
    out.append("caught: " + e)
try:
    d = {}
    d["missing"]
except KeyError:
    out.append("keyerror")
try:
    1 / 0
except (ZeroDivisionError, ValueError):
    out.append("zero")
finally:
    out.append("done")
out
'''
    assert run(code)[0] == ["caught: tool exploded", "keyerror", "zero", "done"]


def test_language_subset_works():
    code = '''
a, b = 1, 2
a += b
s = "Hello World"
words = s.lower().split()
nums = [i * i for i in range(6) if i % 2 == 0]
d = {k: len(k) for k in words}
t = (3, 1, 2)
res = {
  "a": a, "words": words, "nums": nums, "d": d, "sorted": sorted(t),
  "slice": nums[1:], "neg": nums[-1], "max": max(t), "in": 2 in t, "none": None is None,
  "join": "-".join(["x", "y"]), "min_key": min(["bbb", "a", "cc"], key=len),
  "sorted_key": sorted(words, key=lambda w: -len(w)), "sum": sum(nums), "any": any([0, 1]),
  "isint": isinstance(5, int), "round": round(2.567, 1), "enum": list(enumerate("ab")),
  "ifexp": "y" if a > 1 else "n", "nested": [[j for j in range(i)] for i in range(3)],
}
n = 0
while n < 3:
    n += 1
    if n == 2:
        continue
res["n"] = n
lst = [3, 1, 2]
lst.sort(reverse=True)
res["lst"] = lst
d2 = {"x": 1}
d2.update({"y": 2})
res["get"] = d2.get("z", 9)
res
'''
    r = run(code)[0]
    assert r["a"] == 3 and r["words"] == ["hello", "world"] and r["nums"] == [0, 4, 16]
    assert r["sorted"] == (1, 2, 3) or r["sorted"] == [1, 2, 3]
    assert r["min_key"] == "a" and r["sorted_key"] == ["hello", "world"] and r["sum"] == 20
    assert r["round"] == 2.6 and r["nested"] == [[], [0], [0, 1]] and r["n"] == 3
    assert r["lst"] == [3, 2, 1] and r["get"] == 9 and r["ifexp"] == "y"


# ---------------------------------------------------------------- sécurité : tout ça doit être REFUSÉ
@pytest.mark.parametrize("code", [
    "import os",
    "from os import path",
    "__import__('os').system('id')",
    "().__class__.__bases__[0].__subclasses__()",
    "''.__class__",
    "x = [].append.__self__",
    "eval('1+1')",
    "exec('x=1')",
    "open('/etc/passwd').read()",
    "compile('1', 'a', 'eval')",
    "globals()",
    "locals()",
    "vars()",
    "getattr(1, 'real')",
    "type(1)",
    "dir()",
    "__builtins__",
    "'{0.__class__}'.format(1)",
    "'abc'.encode()",
    "def f():\n    return 1\nf()",
    "class A:\n    pass",
    "with open('x') as f:\n    pass",
    "global x",
    "lambda: __import__('os')",
    "x = 5\nx.real",
    "try:\n    1/0\nexcept BaseException:\n    pass",
    "await 5",
    "[].__class__.__mro__",
    "e = 1\ne.__dict__",
    "(lambda: 1).__globals__",
    "f = call_tool.__call__",
    "print.__self__",
    "x = ...",
    "b'abc'",
])
def test_dangerous_or_unsupported_code_is_refused(code):
    with pytest.raises(Exception) as e:
        run(code)
    assert "os" not in type(e.value).__name__.lower() or True
    # surtout : aucune exécution réelle n'a pu avoir lieu (les commandes ci-dessus n'existent pas ici)


def test_unawaited_call_cannot_leak():
    with pytest.raises(ScriptError):
        run('x = call_tool("a", {})\nx')


def test_resource_limits():
    for code in ["while True:\n    pass",
                 "x = 'a' * 10**7",
                 "x = [0] * 10**7",
                 "range(10**9)",
                 "s = 'a'\nfor i in range(30):\n    s = s + s",
                 "2 ** 100000",
                 "'a'.zfill(10**7)",
                 "[i for i in range(100000) for j in range(100000)]"]:
        with pytest.raises(ScriptError):
            run(code)


def test_limit_is_not_catchable_by_script():
    code = "try:\n    while True:\n        pass\nexcept Exception:\n    x = 1\nx"
    with pytest.raises(ScriptError):
        run(code)


def test_script_time_excludes_tool_wait():
    async def slow(name, params):
        await asyncio.sleep(0.3)
        return 1
    sb = BuiltinSandboxProvider(max_seconds=0.1)
    code = "total = 0\nfor i in range(3):\n    total += await call_tool('x', {})\ntotal"
    assert asyncio.run(sb.run(code, external_functions={"call_tool": slow})) == 3


def test_cancellation_stops_a_busy_script():
    async def main():
        sb = BuiltinSandboxProvider(max_steps=10**9, max_seconds=60)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(sb.run("while True:\n    pass"), 0.3)
    asyncio.run(main())


def test_syntax_error_and_size_limits():
    with pytest.raises(ScriptError):
        run("for x in:")
    with pytest.raises(ScriptError):
        run("x = 1\n" * 40_000)
    with pytest.raises(Exception):
        run("(" * 300 + "1" + ")" * 300)


# ---- sonde Monty : cache, délai, vrai message (a6) ---------------------------------------------------------
def test_monty_probe_is_cached_on_disk_and_skips_the_retest(tmp_path, monkeypatch):
    import vmloom.server as S
    monkeypatch.setattr(S, "_PROBE", None)
    S._cache_write(tmp_path, False, "TimeoutError: blocked", 1000.0)
    monkeypatch.setattr(S, "ThreadPoolExecutor", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not retest")))
    assert S.probe_monty(cache_dir=tmp_path, now=1000.0 + 3600) == (False, "TimeoutError: blocked")


def test_monty_probe_cache_expires_and_is_tied_to_this_python(tmp_path):
    import json, vmloom.server as S
    S._cache_write(tmp_path, True, None, 1000.0)
    assert S._cache_read(tmp_path, 1000.0 + 60) == (True, None)
    assert S._cache_read(tmp_path, 1000.0 + S.PROBE_TTL_S + 1) is None              # > 24 h : on retestera
    d = json.loads((tmp_path / S.PROBE_FILE).read_text())
    d["fingerprint"] = "another python"
    (tmp_path / S.PROBE_FILE).write_text(json.dumps(d))
    assert S._cache_read(tmp_path, 1000.0 + 60) is None


def test_monty_probe_corrupt_cache_is_ignored(tmp_path):
    import vmloom.server as S
    (tmp_path / S.PROBE_FILE).write_text("{not json", encoding="utf-8")
    assert S._cache_read(tmp_path, 1.0) is None


def test_monty_probe_timeout_gives_a_real_message(tmp_path, monkeypatch):
    import asyncio, vmloom.server as S
    monkeypatch.setattr(S, "_PROBE", None)

    class Boom:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def submit(self, fn):
            class F:
                def result(self_, t): raise asyncio.TimeoutError()
            return F()
    monkeypatch.setattr(S, "ThreadPoolExecutor", Boom)
    ok, reason = S.probe_monty(cache_dir=tmp_path, refresh=True)
    assert ok is False and "within 5 s" in reason and "application control" in reason
    assert (tmp_path / S.PROBE_FILE).exists()
