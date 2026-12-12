"""Couche métier unique : garde-fou + audit + dry-run + limite de modifications.
Le MCP (donc le Code Mode) et la CLI passent tous par ici : mêmes règles pour tout le monde."""
from __future__ import annotations
import asyncio, contextvars, re, time, uuid
from pathlib import Path
from collections import deque
from typing import Any, Awaitable, Callable

from . import plans as P
from .audit import Audit
from .config import Config
from .diagnostics import find_issues, hint_line
from .guest import SshChannel, SshTarget, ensure_key, prepare_instructions, usable_ipv4
from .errors import AmbiguousError, ExecError, HintedExecError, NotFoundError, NotSupportedError, PolicyError, StateError, VmloomError
from .executor import Executor, PlanExecutor, SubprocessExecutor
from .policy import Policy
from .providers import PROVIDERS
from . import snapshots as SN

_PLAN = contextvars.ContextVar("vmloom_plan", default=None)

# état attendu après chaque action (None = non vérifiable par simple lecture d'état)
EXPECTED = {"start": ["running"], "poweroff": ["poweroff", "aborted"], "pause": ["paused"],
            "resume": ["running"], "save_state": ["saved", "poweroff"]}

# méthode du provider -> capacité requise
CAPABILITY = {
    "start": "power", "shutdown": "power", "poweroff": "power",
    "pause": "pause", "resume": "pause", "save_state": "save_state",
    "snapshot_take": "snapshot.take", "snapshot_list": "snapshot.list",
    "snapshot_restore": "snapshot.restore", "snapshot_delete": "snapshot.delete",
}


_SNAPSHOT_NAME = re.compile(r"^[A-Za-z0-9_(][A-Za-z0-9_ .:()\-]{0,63}$")


class Service:
    def __init__(self, cfg: Config, executor: Executor | None = None, source: str = "mcp",
                 tty: bool = False, clock: Callable[[], float] = time.monotonic, sleep=asyncio.sleep):
        self.cfg = cfg
        self.source = source
        self.tty = tty
        self.policy = Policy.from_config(cfg)
        self.audit = Audit(cfg.audit_log)
        self.executor: Executor = executor or SubprocessExecutor()
        self._clock = clock
        self._sleep = sleep
        self._mutations: deque[float] = deque()
        self.runtime: dict = {}
        self.jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._locks: dict[str, str] = {}
        self.journal_path = (cfg.audit_log.parent / "inventory.json") if cfg.audit_log else None

    # ---- providers ---------------------------------------------------------
    def _active(self, ex: Executor) -> dict[str, Any]:
        active = {}
        for name, cls in PROVIDERS.items():
            opts = self.cfg.provider_cfg(name)
            enabled = opts.get("enabled", "auto")
            if enabled is False:
                continue
            prov = cls(ex, opts)
            if enabled is True or prov.available():
                active[name] = prov
        return active

    @staticmethod
    def _split(ref: str | None, provider: str | None) -> tuple[str | None, str | None]:
        if ref and ":" in ref:
            head, _, rest = ref.partition(":")
            if head in PROVIDERS:
                return head, rest
        return provider, ref

    async def _pick(self, provs: dict, prov_name: str | None, vm: str):
        if not provs:
            raise NotFoundError("no_provider")
        if prov_name:
            p = provs.get(prov_name)
            if p is None:
                raise NotFoundError("provider_unavailable", provider=prov_name)
            if not await p.exists(vm):
                raise NotFoundError("vm_unknown", vm=vm)
            return p
        found = [p for p in provs.values() if await p.exists(vm)]
        if not found:
            raise NotFoundError("vm_unknown", vm=vm)
        if len(found) > 1:
            raise AmbiguousError("vm_ambiguous", vm=vm, where=", ".join(p.name for p in found))
        return found[0]

    # ---- coeur : politique, limite, audit, dry-run --------------------------
    def _rate_limit(self) -> None:
        now = self._clock()
        while self._mutations and now - self._mutations[0] > 60:
            self._mutations.popleft()
        limit = self.cfg.max_mutations_per_minute
        if len(self._mutations) >= limit:
            raise PolicyError("policy_rate", limit=limit)
        self._mutations.append(now)

    def _event(self, **kw):
        plan = _PLAN.get()
        if plan:
            kw["plan"] = plan
        self.audit.write(source=self.source, tty=self.tty, **kw)

    async def _call(self, tool: str, level: str, fn: Callable[..., Awaitable[Any]], *,
                    ref: str | None = None, provider: str | None = None, dry_run: bool = False,
                    mutation: bool | None = None) -> Any:
        call = Audit.new_call_id()
        prov_name, vm = self._split(ref, provider)
        try:
            self.policy.check(tool, level, vm)
            if (level != "read" if mutation is None else mutation) and not dry_run:
                self._rate_limit()
        except PolicyError as e:
            self._event(call=call, tool=tool, vm=vm, level=level, allowed=False, reason=str(e))
            raise
        plan = PlanExecutor(self.executor) if dry_run else None
        self._event(call=call, tool=tool, vm=vm, provider=prov_name, level=level, allowed=True, dry_run=dry_run)
        try:
            result = await fn(self._active(plan or self.executor), prov_name, vm)
        except ExecError as e:
            issues = find_issues(str(e))
            err = HintedExecError(e, issues) if issues and not isinstance(e, HintedExecError) else e
            self._event(call=call, outcome="error", error=str(err), issues=[i.code for i in issues])
            if err is e:
                raise
            raise err from e
        except Exception as e:
            self._event(call=call, outcome="error", error=str(e))
            raise
        self._event(call=call, outcome="ok")
        if dry_run:
            return {"status": "planned", "changed": False, "operation": tool, "vm": vm,
                    "dry_run": True, "would_run": plan.planned}
        return result

    # ---- lecture ---------------------------------------------------------
    async def vm_list(self, provider: str | None = None, state: str | None = None) -> dict:
        async def fn(provs, prov_name, _vm):
            vms, errors = [], []
            for name, p in provs.items():
                if prov_name and name != prov_name:
                    continue
                try:
                    items = await p.list_vms()
                except VmloomError as e:
                    issues = find_issues(str(e))
                    errors.append({"provider": name, "error": str(e), "issues": [i.code for i in issues],
                                   "hint": hint_line(issues, "en") if issues else None})
                    continue
                vms += [v for v in items if self.policy.visible(v.name)]
            if state:
                vms = [v for v in vms if v.state == state]
            return {"vms": [v.to_dict() for v in vms], "errors": errors}
        return await self._call("vm_list", "read", fn, provider=provider)

    async def vm_info(self, vm: str, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            return {"vm": (await p.info(name)).to_dict()}
        return await self._call("vm_info", "read", fn, ref=vm, provider=provider)

    async def snapshot_list(self, vm: str, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            if "snapshot.list" not in p.capabilities:
                raise NotSupportedError("not_supported", provider=p.name, capability="snapshot.list")
            return {"vm": name, "provider": p.name, "snapshots": await p.snapshot_list(name)}
        return await self._call("snapshot_list", "read", fn, ref=vm, provider=provider)

    async def vm_health(self, vm: str | None = None, provider: str | None = None, record: bool = True,
                        only_problems: bool = True) -> dict:
        async def fn(provs, prov_name, name):
            from .health import run_health
            return await run_health(self, name, prov_name, provs, record, only_problems)
        return await self._call("vm_health", "read", fn, ref=vm, provider=provider)

    async def vm_logs(self, vm: str, lines: int = 100, errors_only: bool = False, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            from pathlib import Path
            from .health import tail_file
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if not info.log_file or not info.local:
                raise NotSupportedError("not_supported", provider=p.name, capability="logs (local files only)")
            path = Path(info.log_file)
            try:
                got, truncated = tail_file(path, lines, errors_only)
            except FileNotFoundError:
                raise VmloomError("log_missing", path=str(path))
            except OSError as e:
                raise VmloomError("log_unreadable", path=str(path), detail=str(e))
            return {"vm": info.name, "provider": p.name, "path": str(path), "lines": got,
                    "truncated": truncated, "errors_only": errors_only}
        return await self._call("vm_logs", "read", fn, ref=vm, provider=provider)

    def explain_error(self, query: str) -> dict:
        from .diagnostics import describe, find_issues, get_issue
        one = get_issue(query)
        found = [one] if one else find_issues(query or "", limit=5)
        return {"matches": [describe(i, "en") for i in found], "known_codes": len(__import__("vmloom.diagnostics", fromlist=["CATALOG"]).CATALOG)}

    # ---- invité ---------------------------------------------------------------------------------
    def _ssh(self) -> SshChannel:
        d = self.cfg.data_dir
        if d is None:
            raise VmloomError("guest_no_key", path="(no data folder)")
        key = self.cfg.guest_cfg().get("key")
        ch = SshChannel(self.executor, d, key=Path(key) if key else None)
        if not ch.available():
            raise VmloomError("guest_no_ssh")
        return ch

    async def _ips(self, p, name: str) -> list[str]:
        if "guest.ip" not in p.capabilities:
            raise NotSupportedError("not_supported", provider=p.name, capability="guest.ip")
        return usable_ipv4(await p.guest_ips(name))

    async def guest_ip(self, vm: str, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            state = (await p.info(name)).state
            if state and state != "running":          # une VM sauvegardée/en pause garde d'anciennes propriétés : IP périmées
                return {"vm": name, "provider": p.name, "ips": [], "hint": f"VM is {state}: no live IP (it must be running)"}
            ips = await self._ips(p, name)
            return {"vm": name, "provider": p.name, "ips": ips,
                    "hint": None if ips else "no IP: the VM must be running with guest tools / guest agent"}
        return await self._call("guest_ip", "read", fn, ref=vm, provider=provider)

    async def _target(self, p, name: str, host: str | None, user: str | None, port: int | None) -> SshTarget:
        from fnmatch import fnmatch
        g = self.cfg.guest_cfg()
        over = next((v for pat, v in (g.get("vms") or {}).items() if fnmatch(name, pat)), {}) or {}
        h = host or over.get("host")
        if not h:
            ips = await self._ips(p, name)
            if not ips:
                raise VmloomError("guest_no_ip", vm=name)
            h = ips[0]
        return SshTarget(h, user or over.get("user") or g["user"], int(port or over.get("port") or g["port"]))

    async def guest_inspect(self, vm: str, host: str | None = None, user: str | None = None,
                            port: int | None = None, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if info.state != "running":
                raise StateError("state_required", vm=name, required="running", action="inspect", state=info.state or "unknown")
            t = await self._target(p, name, host, user, port)
            data = await self._ssh().inspect(t)
            return {"vm": name, "provider": p.name, "target": {"host": t.host, "user": t.user, "port": t.port},
                    "guest": data}
        return await self._call("guest_inspect", "read", fn, ref=vm, provider=provider)

    async def guest_probe(self, vm: str, kind: str, target: str, port: int | None = None, host: str | None = None,
                          provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            t = await self._target(p, name, host, None, None)
            res = await self._ssh().probe(t, kind, target, port, bool(self.cfg.guest_cfg().get("allow_public_probes")))
            return {"vm": name, "provider": p.name, "from_guest": t.host, **res}
        return await self._call("guest_probe", "exec", fn, ref=vm, provider=provider, mutation=False)

    async def guest_prepare(self, vm: str, user: str | None = None, create_key: bool = False, lang: str = "en") -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            ch = self._ssh()
            created = False
            if not ch.key.exists():
                if not create_key:
                    raise VmloomError("guest_no_key", path=str(ch.key))
                created = await ensure_key(self.executor, ch.key)
            pub = Path(str(ch.key) + ".pub").read_text(encoding="utf-8")
            ips = []
            try:
                ips = await self._ips(p, name)
            except VmloomError:
                pass
            res = prepare_instructions(name, pub, user or self.cfg.guest_cfg()["user"], lang)
            res.update({"provider": p.name, "key_created": created, "detected_ips": ips})
            return res
        return await self._call("guest_prepare", "read", fn, ref=vm, mutation=False)

    # ---- plans et tâches ----------------------------------------------------------------------
    def _store(self) -> P.Store:
        return P.Store(self.cfg.data_dir)

    async def plan_create(self, vm: str, title: str, steps: list, ttl_s: int = 3600, on_failure: str = "stop",
                          provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            plan = P.new_plan(name, p.name, title, P.validate_steps(steps), ttl_s, on_failure)
            self._store().save_plan(plan)
            return {"plan_id": plan["id"], "status": "pending", "vm": name, "provider": p.name, "steps": plan["steps"],
                    "approved": False, "expires_after_approval_s": ttl_s,
                    "next": f'A human must approve it in a terminal: vmloom plan approve {plan["id"]}   (then plan_apply)'}
        return await self._call("plan_create", "read", fn, ref=vm, provider=provider, mutation=False)

    def plan_show(self, plan_id: str) -> dict:
        plan = self._store().load_plan(plan_id)
        return {k: plan.get(k) for k in ("id", "title", "vm", "provider", "status", "steps", "on_failure", "ttl_s", "runs")} | \
               {"approved": bool(plan.get("approved")), "hash": plan["hash"]}

    def plan_list(self) -> dict:
        return {"plans": self._store().list_plans()}

    async def plan_apply(self, plan_id: str, background: bool = False) -> dict:
        store = self._store()
        plan = store.load_plan(plan_id)
        ref = f'{plan["provider"]}:{plan["vm"]}'

        async def fn(provs, prov_name, name):
            P.applicable(store.load_plan(plan_id))                      # approuvé, intact, non expiré, jamais appliqué
            key = ref
            if key in self._locks:
                raise VmloomError("job_conflict", vm=name, job=self._locks[key])
            job = {"id": "j-" + uuid.uuid4().hex[:12], "plan": plan["id"], "vm": plan["vm"], "provider": plan["provider"],
                   "status": "running", "current": 0, "total": len(plan["steps"]), "steps": [], "started": time.time(),
                   "ended": None, "cancel": False, "error": None}
            self.jobs[job["id"]] = job
            self._locks[key] = job["id"]
            fresh = store.load_plan(plan_id)
            fresh["status"] = "running"
            store.save_plan(fresh)
            store.save_job(job)
            coro = self._run_plan(fresh, job, key)
            if background:
                self._tasks[job["id"]] = asyncio.create_task(coro)
                return {"job_id": job["id"], "status": "running", "plan_id": plan["id"],
                        "next": "poll job_status(job_id); job_cancel(job_id) stops after the current step"}
            await coro
            return self._job_view(job)
        return await self._call("plan_apply", "exec", fn, ref=ref)

    @staticmethod
    def _job_view(job: dict) -> dict:
        return {k: job[k] for k in ("id", "plan", "vm", "provider", "status", "current", "total", "steps", "error")}

    def job_status(self, job_id: str) -> dict:
        job = self.jobs.get(job_id) or self._store().load_job(job_id)
        return self._job_view(job)

    def job_cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise VmloomError("job_unknown", ident=job_id)
        if job["status"] == "running":
            job["cancel"] = True
        return {"id": job_id, "status": job["status"], "cancel_requested": job["cancel"]}

    async def _run_plan(self, plan: dict, job: dict, lock_key: str) -> None:
        store = self._store()
        token = _PLAN.set(plan["id"])
        ref = f'{plan["provider"]}:{plan["vm"]}'
        try:
            provs = self._active(self.executor)
            prov = provs.get(plan["provider"])
            initial = await self._state(prov, plan["vm"]) if prov else None
            for i, step in enumerate(plan["steps"]):
                if job["cancel"]:
                    job["status"] = "cancelled"
                    break
                job["current"] = i
                rec = {"i": i + 1, "op": step["op"], "status": "running"}
                job["steps"].append(rec)
                store.save_job({k: v for k, v in job.items()})
                try:
                    rec["detail"] = await self._exec_step(ref, plan["vm"], step, job)
                    rec["status"] = "ok"
                except Exception as e:                       # étape échouée : on s'arrête, on ne continue JAMAIS
                    rec["status"], rec["detail"] = "failed", str(e)[:300]
                    job["status"], job["error"] = "failed", f'step {i + 1} ({step["op"]}): {str(e)[:300]}'
                    if plan["on_failure"] == "restore_power":
                        job["restore"] = await self._restore_power(ref, initial)
                    break
            else:
                job["status"] = "done"
                job["current"] = len(plan["steps"])
        finally:
            job["ended"] = time.time()
            if job["status"] == "running":
                job["status"] = "failed"
            fresh = store.load_plan(plan["id"])
            fresh["status"] = "applied" if job["status"] == "done" else job["status"]
            fresh["runs"].append({"job": job["id"], "status": job["status"], "at": job["ended"]})
            store.save_plan(fresh)
            store.save_job(job)
            self._locks.pop(lock_key, None)
            self._tasks.pop(job["id"], None)
            _PLAN.reset(token)

    async def _restore_power(self, ref: str, initial: str | None) -> str:
        try:
            now = (await self.vm_info(ref))["vm"]["state"]
            if initial == "running" and now != "running":
                return f"restore: start -> {(await self.vm_start(ref))['status']}"
            if initial == "poweroff" and now == "running":
                return f"restore: shutdown -> {(await self.vm_shutdown(ref))['status']}"
            return f"restore: nothing to do (state {now})"
        except Exception as e:
            return f"restore failed: {str(e)[:150]}"

    async def _exec_step(self, ref: str, name: str, step: dict, job: dict) -> str:
        op = step["op"]
        if op in ("wait_state", "verify_state"):
            want, end = step["state"], time.monotonic() + (step.get("timeout_s", 120) if op == "wait_state" else 0)
            while True:
                if job["cancel"]:
                    raise VmloomError("job_cancelled")
                state = (await self.vm_info(ref))["vm"]["state"]
                if state == want:
                    return f"state is {state}"
                if time.monotonic() >= end:
                    raise VmloomError("plan_step_failed", detail=f"state is '{state}', expected '{want}'")
                await self._sleep(3.0)
        if op == "sleep":
            end = time.monotonic() + step["seconds"]
            while time.monotonic() < end:
                if job["cancel"]:
                    raise VmloomError("job_cancelled")
                await self._sleep(min(2.0, max(0.0, end - time.monotonic())))
            return f'slept {step["seconds"]}s'
        if op == "guest_check":
            res = await self.guest_inspect(ref)
            return f'ssh ok, host {res["guest"].get("hostname")}'
        shown = (await self.vm_info(ref))["vm"]["name"] if op in ("snapshot_restore", "snapshot_delete") else name
        calls = {"snapshot": lambda: self.snapshot_take(ref, step.get("name", "")), "start": lambda: self.vm_start(ref),
                 "snapshot_restore": lambda: self.snapshot_restore(ref, step.get("name", ""), confirm=shown),
                 "snapshot_delete": lambda: self.snapshot_delete(ref, step.get("name", ""), confirm=shown),
                 "shutdown": lambda: self.vm_shutdown(ref), "poweroff": lambda: self.vm_poweroff(ref, force=True),
                 "pause": lambda: self.vm_pause(ref), "resume": lambda: self.vm_resume(ref),
                 "save_state": lambda: self.vm_save_state(ref)}
        res = await calls[op]()
        if res["status"] == "verified" or op == "shutdown" or step.get("allow_unverified"):
            return res["status"]
        raise VmloomError("plan_step_failed", detail=f'{op}: {res["status"]} ({"; ".join(res["warnings"])})')

    def provider_capabilities(self) -> dict:
        out = {}
        for name, cls in PROVIDERS.items():
            opts = self.cfg.provider_cfg(name)
            prov = cls(self.executor, opts)
            out[name] = {"enabled": opts.get("enabled", "auto"), "available": prov.available(),
                         "validated": cls.validated, "capabilities": sorted(cls.capabilities)}
        return {"providers": out}

    def policy_show(self) -> dict:
        d = self.policy.describe()
        d.update({"ceiling": self.cfg.mode_ceiling, "max_mutations_per_minute": self.cfg.max_mutations_per_minute})
        sysp = self.cfg.system
        d["runtime"] = self.runtime
        d["system_policy"] = ({"path": str(sysp.path), "max_mode": sysp.max_mode} if sysp and sysp.loaded else None)
        return d

    def audit_tail(self, n: int = 20) -> dict:
        return {"entries": self.audit.tail(n)}

    # ---- actions (exec) ----------------------------------------------------
    async def _state(self, p, name: str) -> str | None:
        try:
            return (await p.info(name)).state
        except VmloomError:
            return None

    async def _poll(self, p, name: str, expected: list[str]) -> tuple[str | None, bool]:
        end = time.monotonic() + max(0.0, self.cfg.verify_timeout_s)
        while True:
            state = await self._state(p, name)
            if state in expected:
                return state, True
            if time.monotonic() >= end:
                return state, False
            await self._sleep(1.0)

    async def _finish(self, p, name: str, tool: str, method: str, before: str | None, message: str, margs) -> dict:
        """Contrat uniforme : verified | completed_unverified (jamais « réussi » sans preuve)."""
        res = {"status": "completed_unverified", "operation": tool, "vm": name, "provider": p.name,
               "message": message, "changed": None, "before": {"state": before}, "after": {"state": None},
               "verification": {"checked": False}, "warnings": []}
        if method == "snapshot_take":
            end, ok = time.monotonic() + max(0.0, self.cfg.verify_timeout_s), False
            while True:
                try:
                    lines = await p.snapshot_list(name)
                except VmloomError:
                    lines = []
                ok = any(margs[0] in line for line in lines)
                if ok or time.monotonic() >= end:
                    break
                await self._sleep(1.0)
            res["verification"] = {"checked": True, "expected": f"snapshot '{margs[0]}' listed", "observed": ok}
            if ok:
                res.update(status="verified", changed=True)
            else:
                res["warnings"].append("snapshot was requested but is not listed (yet)")
            return res
        if method in ("snapshot_delete", "snapshot_restore"):
            return await self._finish_snapshot(p, name, method, res, margs[0])
        expected = EXPECTED.get(method)
        blind = method in ("pause", "resume") and not getattr(p, "observes_paused", True)
        if expected is None or blind:
            res["warnings"].append("graceful shutdown depends on the guest: check the state later" if method == "shutdown"
                                   else f"{p.name} cannot report this state: not verifiable")
            res["verification"] = {"checked": False, "expected": expected}
            return res
        state, ok = await self._poll(p, name, expected)
        res["after"] = {"state": state}
        res["verification"] = {"checked": True, "expected": expected, "observed": state}
        if ok:
            res.update(status="verified", changed=before != state)
        else:
            res["warnings"].append(f"action accepted but state is '{state}', expected one of {expected} (may still be in progress)")
        return res

    async def _finish_snapshot(self, p, name: str, method: str, res: dict, snap: str) -> dict:
        """Suppression : le snapshot ne doit plus être listé. Restauration : seul un hyperviseur qui expose le snapshot
        « courant » (VirtualBox, libvirt) permet de le prouver ; sinon on le dit au lieu d'annoncer un succès."""
        end = time.monotonic() + max(0.0, self.cfg.verify_timeout_s)
        if method == "snapshot_delete":
            while True:
                try:
                    gone = snap not in SN.names(await p.snapshot_list(name))
                except VmloomError:
                    gone = False
                if gone or time.monotonic() >= end:
                    break
                await self._sleep(1.0)
            res["verification"] = {"checked": True, "expected": f"snapshot '{snap}' no longer listed", "observed": gone}
            if gone:
                res.update(status="verified", changed=True)
            else:
                res["warnings"].append("deletion was requested but the snapshot is still listed (it may still be merging disks)")
            return res
        cur = getattr(p, "current_snapshot", None)
        if cur is None:
            res["verification"] = {"checked": False, "expected": f"current snapshot is '{snap}'"}
            res["warnings"].append(f"{p.name} does not report the current snapshot: the restore cannot be confirmed from outside "
                                   "(the request was accepted; check the VM before relying on it)")
            return res
        while True:
            try:
                seen = await cur(name)
            except VmloomError:
                seen = None
            if seen == snap or time.monotonic() >= end:
                break
            await self._sleep(1.0)
        res["verification"] = {"checked": True, "expected": f"current snapshot is '{snap}'", "observed": seen}
        if seen == snap:
            res.update(status="verified", changed=True)
        else:
            res["warnings"].append(f"restore was requested but the current snapshot is '{seen}'")
        return res

    async def _act(self, tool: str, level: str, vm: str, method: str, provider, dry_run, *margs, **mkw):
        pre = mkw.pop("_pre", None)

        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            cap = CAPABILITY[method]
            if cap not in p.capabilities:
                raise NotSupportedError("not_supported", provider=p.name, capability=cap)
            if pre is not None:
                await pre(p, name)
            before = await self._state(p, name)
            message = await getattr(p, method)(name, *margs, **mkw)
            if dry_run:
                return {"message": message}
            return await self._finish(p, name, tool, method, before, message, margs)
        return await self._call(tool, level, fn, ref=vm, provider=provider, dry_run=dry_run)

    async def vm_start(self, vm, headless=True, provider=None, dry_run=False):
        return await self._act("vm_start", "exec", vm, "start", provider, dry_run, headless=headless)

    async def vm_shutdown(self, vm, provider=None, dry_run=False):
        return await self._act("vm_shutdown", "exec", vm, "shutdown", provider, dry_run)

    async def vm_pause(self, vm, provider=None, dry_run=False):
        return await self._act("vm_pause", "exec", vm, "pause", provider, dry_run)

    async def vm_resume(self, vm, provider=None, dry_run=False):
        return await self._act("vm_resume", "exec", vm, "resume", provider, dry_run)

    async def vm_save_state(self, vm, provider=None, dry_run=False):
        return await self._act("vm_save_state", "exec", vm, "save_state", provider, dry_run)

    async def vm_poweroff(self, vm, force=False, provider=None, dry_run=False):
        if not force:
            raise VmloomError("force_required", action="poweroff")
        return await self._act("vm_poweroff", "exec", vm, "poweroff", provider, dry_run)

    async def snapshot_take(self, vm, name, provider=None, dry_run=False):
        if not _SNAPSHOT_NAME.match(name or ""):
            raise VmloomError("invalid_name", name=name)
        return await self._act("snapshot_take", "exec", vm, "snapshot_take", provider, dry_run, name)

    # ---- snapshots destructifs (niveau full) --------------------------------------------------------------
    async def _snapshot_guard(self, tool: str, vm: str, snap: str, confirm: str | None, dry_run: bool, p, name: str) -> None:
        """Le snapshot doit exister (nom exact) ; hors simulation, l'appelant doit retaper le NOM EXACT de la VM."""
        if not _SNAPSHOT_NAME.match(snap or ""):
            raise VmloomError("invalid_name", name=snap)
        shown = (await p.info(name)).name
        if snap not in SN.names(await p.snapshot_list(name)):
            raise NotFoundError("snapshot_unknown", name=snap, vm=shown)
        if not dry_run and confirm != shown:
            raise VmloomError("confirm_required", action=tool, vm=shown)

    async def snapshot_restore(self, vm, name, confirm=None, provider=None, dry_run=False):
        async def pre(p, n):
            await self._snapshot_guard("snapshot_restore", vm, name, confirm, dry_run, p, n)
        return await self._act("snapshot_restore", "full", vm, "snapshot_restore", provider, dry_run, name, _pre=pre)

    async def snapshot_delete(self, vm, name, confirm=None, provider=None, dry_run=False):
        async def pre(p, n):
            await self._snapshot_guard("snapshot_delete", vm, name, confirm, dry_run, p, n)
        return await self._act("snapshot_delete", "full", vm, "snapshot_delete", provider, dry_run, name, _pre=pre)
