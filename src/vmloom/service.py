"""Single business-logic layer for safeguards, audit, dry runs, and mutation limits.
Both MCP (including Code Mode) and the CLI use this layer and share the same rules."""
from __future__ import annotations
import asyncio, contextvars, hashlib, re, time, uuid
from pathlib import Path
from collections import deque
from typing import Any, Awaitable, Callable

from . import plans as P
from .audit import Audit
from .config import Config
from .diagnostics import find_issues, hint_line
from .guest import (SshChannel, SshTarget, ensure_key, normalize_package_name, normalize_service_name,
                    prepare_instructions, usable_ipv4)
from .errors import AmbiguousError, ExecError, HintedExecError, NotFoundError, NotSupportedError, PolicyError, StateError, VmloomError
from .executor import Executor, PlanExecutor, SubprocessExecutor
from .policy import Policy
from .plan_locks import FileLock
from .providers import PROVIDERS
from . import snapshots as SN

_PLAN = contextvars.ContextVar("vmloom_plan", default=None)

# Expected state after each action (None means state cannot be verified by reading it).
EXPECTED = {"start": ["running"], "poweroff": ["poweroff", "aborted"], "pause": ["paused"],
            "resume": ["running"], "save_state": ["saved", "poweroff"]}

# Provider method -> required capability.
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
        self._plan_file_locks: dict[str, list[FileLock]] = {}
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

    # ---- guest ----------------------------------------------------------------------------------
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
            if state and state != "running":          # Saved or paused VMs may retain stale properties such as IP addresses.
                return {"vm": name, "provider": p.name, "ips": [], "hint": f"VM is {state}: no live IP (it must be running)"}
            ips = await self._ips(p, name)
            return {"vm": name, "provider": p.name, "ips": ips,
                    "hint": None if ips else "no IP: the VM must be running with guest tools / guest agent"}
        return await self._call("guest_ip", "read", fn, ref=vm, provider=provider)

    async def _target(self, p, name: str, host: str | None, user: str | None, port: int | None) -> SshTarget:
        over = self._guest_vm_config(name)
        h = host or over.get("host")
        if not h:
            ips = await self._ips(p, name)
            if not ips:
                raise VmloomError("guest_no_ip", vm=name)
            h = ips[0]
        guest = self.cfg.guest_cfg()
        selected_port = port if port is not None else over.get("port", guest["port"])
        if isinstance(selected_port, bool):
            port_value = selected_port
        else:
            try:
                port_value = int(selected_port)
            except (TypeError, ValueError):
                raise VmloomError("guest_bad_target", what="port", value=str(selected_port))
        return SshTarget(h, user or over.get("user") or guest["user"], port_value)

    def _guest_vm_config(self, name: str) -> dict:
        from fnmatch import fnmatch
        g = self.cfg.guest_cfg()
        configs = g.get("vms") or {}
        if not isinstance(configs, dict):
            raise VmloomError("guest_service_config", vm=name, detail="guest.vms must be a mapping")
        for pattern, config in configs.items():
            if fnmatch(name, pattern):
                if not isinstance(config, dict):
                    raise VmloomError("guest_service_config", vm=name, detail=f"guest.vms.{pattern} must be a mapping")
                return config
        return {}

    def _guest_service_allowlist(self, name: str) -> list[str]:
        raw = self._guest_vm_config(name).get("services", [])
        if not isinstance(raw, list) or len(raw) > 20:
            raise VmloomError("guest_service_config", vm=name,
                              detail="guest.vms.<pattern>.services must be a list of at most 20 services")
        try:
            services = [normalize_service_name(service) for service in raw]
        except VmloomError as e:
            raise VmloomError("guest_service_config", vm=name, detail=str(e)) from e
        if len(set(services)) != len(services):
            raise VmloomError("guest_service_config", vm=name, detail="guest service names must be unique")
        return services

    def _guest_package_allowlist(self, name: str) -> list[str]:
        raw = self._guest_vm_config(name).get("packages", [])
        if not isinstance(raw, list) or len(raw) > 20:
            raise VmloomError("guest_service_config", vm=name,
                              detail="guest.vms.<pattern>.packages must be a list of at most 20 packages")
        try:
            packages = [normalize_package_name(package) for package in raw]
        except VmloomError as e:
            raise VmloomError("guest_service_config", vm=name, detail=str(e)) from e
        if len(set(packages)) != len(packages):
            raise VmloomError("guest_service_config", vm=name, detail="guest package names must be unique")
        return packages

    def _require_guest_service(self, name: str, service: str) -> str:
        unit = normalize_service_name(service)
        if unit not in self._guest_service_allowlist(name):
            raise VmloomError("guest_service_not_allowed", service=unit, vm=name)
        return unit

    def _require_guest_package(self, name: str, package: str) -> str:
        normalized = normalize_package_name(package)
        if normalized not in self._guest_package_allowlist(name):
            raise VmloomError("guest_package_not_allowed", package=normalized, vm=name)
        return normalized

    def _bind_plan_guest_changes(self, steps: list[dict], targets: list[dict]) -> None:
        by_ref = {target["ref"]: target for target in targets}
        for step in steps:
            if step["op"] in {"guest_service_start", "guest_service_stop", "guest_service_restart",
                              "guest_service_enable", "guest_service_disable"}:
                field, require = "service", self._require_guest_service
            elif step["op"] == "guest_package_install":
                field, require = "package", self._require_guest_package
            else:
                continue
            ref = step.get("vm") or targets[0]["ref"]
            step[field] = require(by_ref[ref]["vm"], step[field])

    async def _preview_plan_packages(self, provs: dict, steps: list[dict], targets: list[dict]) -> None:
        by_ref = {target["ref"]: target for target in targets}
        for step in steps:
            if step["op"] != "guest_package_install":
                continue
            ref = step.get("vm") or targets[0]["ref"]
            target = by_ref[ref]
            provider = provs.get(target["provider"])
            info = await provider.info(target["vm"])
            if info.state != "running":
                raise StateError("state_required", vm=target["vm"], required="running",
                                 action="preview package install", state=info.state or "unknown")
            ssh_target = await self._target(provider, target["vm"], None, None, None)
            channel = self._ssh()
            status = await channel.package_status(ssh_target, step["package"])
            if status["installed"]:
                raise VmloomError("guest_package_already_installed", package=step["package"], vm=target["vm"])
            preview = await channel.package_preview(ssh_target, step["package"])
            if not preview["operations"]:
                raise VmloomError("guest_package_preview_empty", package=step["package"], vm=target["vm"])
            step["preview"] = preview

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

    async def guest_services(self, vm: str, host: str | None = None, user: str | None = None,
                             port: int | None = None, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if info.state != "running":
                raise StateError("state_required", vm=name, required="running", action="inspect services",
                                 state=info.state or "unknown")
            t = await self._target(p, name, host, user, port)
            result = await self._ssh().services(t)
            return {"vm": name, "provider": p.name, **result}
        return await self._call("guest_services", "read", fn, ref=vm, provider=provider)

    async def guest_service_status(self, vm: str, service: str, host: str | None = None, user: str | None = None,
                                   port: int | None = None, provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            unit = self._require_guest_service(name, service)
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if info.state != "running":
                raise StateError("state_required", vm=name, required="running", action="inspect service",
                                 state=info.state or "unknown")
            t = await self._target(p, name, host, user, port)
            return {"vm": name, "provider": p.name, "service": await self._ssh().service_status(t, unit)}
        return await self._call("guest_service_status", "read", fn, ref=vm, provider=provider)

    async def guest_service_control(self, vm: str, service: str, action: str,
                                    provider: str | None = None) -> dict:
        if action not in {"start", "stop", "restart", "enable", "disable"}:
            raise VmloomError("guest_bad_target", what="service action", value=action)
        level = "full" if action in {"enable", "disable"} else "exec"

        async def fn(provs, prov_name, name):
            unit = self._require_guest_service(name, service)
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if info.state != "running":
                raise StateError("state_required", vm=name, required="running", action=f"{action} service",
                                 state=info.state or "unknown")
            t = await self._target(p, name, None, None, None)
            channel = self._ssh()
            before = await channel.service_status(t, unit)
            await channel.control_service(t, unit, action)
            after = await channel.service_status(t, unit)
            field, expected = (("enabled_state", "disabled") if action == "disable" else
                               ("enabled_state", "enabled") if action == "enable" else
                               ("active_state", "inactive") if action == "stop" else
                               ("active_state", "active"))
            if after[field] != expected:
                raise VmloomError("guest_service_unverified", service=unit, expected=expected,
                                  observed=after[field])
            return {"status": "verified", "operation": f"service_{action}", "vm": name, "provider": p.name,
                    "service": unit, "before": before, "after": after,
                    "verification": {"checked": True, "field": field, "expected": expected,
                                     "observed": after[field]}}
        return await self._call(f"guest_service_{action}", level, fn, ref=vm, provider=provider)

    async def guest_package_preview(self, vm: str, package: str, host: str | None = None,
                                    user: str | None = None, port: int | None = None,
                                    provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            pkg = self._require_guest_package(name, package)
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if info.state != "running":
                raise StateError("state_required", vm=name, required="running", action="preview package install",
                                 state=info.state or "unknown")
            t = await self._target(p, name, host, user, port)
            channel = self._ssh()
            status = await channel.package_status(t, pkg)
            if status["installed"]:
                return {"vm": name, "provider": p.name, "status": status, "preview": {"operations": []}}
            return {"vm": name, "provider": p.name, "status": status,
                    "preview": await channel.package_preview(t, pkg)}
        return await self._call("guest_package_preview", "read", fn, ref=vm, provider=provider)

    async def guest_package_install(self, vm: str, package: str, approved_preview: dict,
                                    provider: str | None = None) -> dict:
        async def fn(provs, prov_name, name):
            pkg = self._require_guest_package(name, package)
            p = await self._pick(provs, prov_name, name)
            info = await p.info(name)
            if info.state != "running":
                raise StateError("state_required", vm=name, required="running", action="install package",
                                 state=info.state or "unknown")
            t = await self._target(p, name, None, None, None)
            channel = self._ssh()
            before = await channel.package_status(t, pkg)
            if before["installed"]:
                raise VmloomError("guest_package_already_installed", package=pkg, vm=name)
            current_preview = await channel.package_preview(t, pkg)
            if current_preview != approved_preview:
                raise VmloomError("guest_package_preview_changed", package=pkg, vm=name)
            await channel.install_package(t, pkg)
            after = await channel.package_status(t, pkg)
            if not after["installed"]:
                raise VmloomError("guest_package_unverified", package=pkg, vm=name, observed=after["version"] or "not installed")
            return {"status": "verified", "operation": "package_install", "vm": name, "provider": p.name,
                    "package": pkg, "before": before, "after": after, "preview": current_preview,
                    "verification": {"checked": True, "expected": "installed", "observed": after}}
        return await self._call("guest_package_install", "full", fn, ref=vm, provider=provider)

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
            services = self._guest_service_allowlist(name)
            packages = self._guest_package_allowlist(name)
            res = prepare_instructions(name, pub, user or self.cfg.guest_cfg()["user"], lang, services, packages)
            res.update({"provider": p.name, "key_created": created, "detected_ips": ips})
            return res
        return await self._call("guest_prepare", "read", fn, ref=vm, mutation=False)

    # ---- plans and jobs -----------------------------------------------------------------------
    def _store(self) -> P.Store:
        return P.Store(self.cfg.data_dir)

    def _acquire_plan_locks(self, refs: list[str], job_id: str) -> None:
        if self.cfg.data_dir is None:
            raise VmloomError("plan_no_dir")
        acquired = []
        try:
            for ref in sorted(refs):
                digest = hashlib.sha256(ref.encode("utf-8")).hexdigest()
                lock = FileLock(self.cfg.data_dir / "plan-locks" / f"{digest}.lock")
                try:
                    lock.acquire()
                except BlockingIOError as e:
                    raise VmloomError("job_conflict", vm=ref, job="another vmloom process") from e
                acquired.append(lock)
        except Exception:
            for lock in reversed(acquired):
                lock.release()
            raise
        self._plan_file_locks[job_id] = acquired

    def _release_plan_locks(self, job_id: str, refs: list[str]) -> None:
        for ref in refs:
            if self._locks.get(ref) == job_id:
                self._locks.pop(ref, None)
        for lock in reversed(self._plan_file_locks.pop(job_id, [])):
            lock.release()

    @staticmethod
    def _plan_targets(plan: dict) -> list[dict]:
        return plan.get("targets") or [
            {"vm": plan["vm"], "provider": plan["provider"], "ref": f'{plan["provider"]}:{plan["vm"]}'}
        ]

    async def plan_create(self, vm: str | list[str], title: str, steps: list, ttl_s: int = 3600, on_failure: str = "stop",
                          provider: str | None = None) -> dict:
        multi = isinstance(vm, list)
        selectors = [selector.strip() if isinstance(selector, str) else selector
                     for selector in (vm if multi else [vm])]
        invalid_targets = ((multi and not 2 <= len(selectors) <= P.MAX_TARGETS) or any(
            not isinstance(selector, str) or not selector for selector in selectors))

        async def fn(provs, *_):
            if invalid_targets:
                raise VmloomError("plan_invalid", detail=f"vm must be a name or a list of 2 to {P.MAX_TARGETS} VM names")
            targets = []
            for index, selector in enumerate(selectors):
                target_provider, target_name = self._split(selector, provider)
                if index:
                    try:
                        self.policy.check("plan_create", "read", target_name)
                    except PolicyError as e:
                        self._event(tool="plan_create", vm=target_name, provider=target_provider,
                                    level="read", allowed=False, reason=str(e))
                        raise
                    self._event(tool="plan_create_target", vm=target_name, provider=target_provider,
                                level="read", allowed=True)
                selected = await self._pick(provs, target_provider, target_name)
                target = {"vm": target_name, "provider": selected.name, "ref": f"{selected.name}:{target_name}"}
                if any(existing["ref"] == target["ref"] for existing in targets):
                    raise VmloomError("plan_invalid", detail=f"duplicate VM target '{target['ref']}'")
                targets.append(target)
            normalized = P.bind_step_targets(P.validate_steps(steps), targets, multi)
            self._bind_plan_guest_changes(normalized, targets)
            await self._preview_plan_packages(provs, normalized, targets)
            primary = targets[0]
            plan = P.new_plan(primary["vm"], primary["provider"], title, normalized, ttl_s, on_failure,
                              targets if multi else None)
            self._store().save_plan(plan)
            result = {"plan_id": plan["id"], "status": "pending", "vm": primary["vm"], "provider": primary["provider"],
                    "steps": plan["steps"],
                    "approved": False, "expires_after_approval_s": ttl_s,
                    "next": f'A human must approve it in a terminal: vmloom plan approve {plan["id"]}   (then plan_apply)'}
            if multi:
                result["targets"] = targets
            return result
        first_selector = selectors[0] if selectors else None
        ref = first_selector if isinstance(first_selector, str) and first_selector else None
        return await self._call("plan_create", "read", fn, ref=ref, provider=provider, mutation=False)

    def plan_show(self, plan_id: str) -> dict:
        plan = self._store().load_plan(plan_id)
        result = {k: plan.get(k) for k in ("id", "title", "vm", "provider", "status", "steps", "on_failure", "ttl_s", "runs")} | \
                 {"approved": bool(plan.get("approved")), "hash": plan["hash"]}
        if plan.get("targets"):
            result["targets"] = plan["targets"]
        return result

    def plan_list(self) -> dict:
        return {"plans": self._store().list_plans()}

    async def plan_apply(self, plan_id: str, background: bool = False) -> dict:
        store = self._store()
        plan = store.load_plan(plan_id)
        ref = self._plan_targets(plan)[0]["ref"]

        async def fn(*_):
            current = store.load_plan(plan_id)
            P.applicable(current)                                       # Approved, unchanged, not expired, and not yet applied.
            targets = self._plan_targets(current)
            self._bind_plan_guest_changes(current["steps"], targets)
            for target in targets:
                try:
                    self.policy.check("plan_apply", "exec", target["vm"])
                except PolicyError as e:
                    self._event(tool="plan_apply", vm=target["vm"], provider=target["provider"],
                                level="exec", allowed=False, reason=str(e))
                    raise
                self._event(tool="plan_apply_target", vm=target["vm"], provider=target["provider"],
                            level="exec", allowed=True)
            targets_by_ref = {target["ref"]: target for target in targets}
            for step in current["steps"]:
                if step["op"] in {"guest_service_enable", "guest_service_disable", "guest_package_install"}:
                    target = targets_by_ref[step.get("vm") or targets[0]["ref"]]
                    try:
                        self.policy.check("plan_apply", "full", target["vm"])
                    except PolicyError as e:
                        self._event(tool="plan_apply", vm=target["vm"], provider=target["provider"],
                                    level="full", allowed=False, reason=str(e))
                        raise
                    self._event(tool="plan_apply_full_step", vm=target["vm"], provider=target["provider"],
                                level="full", allowed=True)
            lock_keys = [target["ref"] for target in targets]
            for key in lock_keys:
                if key in self._locks:
                    raise VmloomError("job_conflict", vm=key, job=self._locks[key])
            job = {"id": "j-" + uuid.uuid4().hex[:12], "plan": current["id"], "vm": current["vm"],
                   "provider": current["provider"],
                   "status": "running", "current": 0, "total": len(current["steps"]), "steps": [], "started": time.time(),
                   "ended": None, "cancel": False, "error": None}
            if current.get("targets"):
                job["targets"] = targets
            self._acquire_plan_locks(lock_keys, job["id"])
            try:
                for key in lock_keys:
                    self._locks[key] = job["id"]
                self.jobs[job["id"]] = job
                current["status"] = "running"
                store.save_plan(current)
                store.save_job(job)
            except Exception:
                self.jobs.pop(job["id"], None)
                current["status"] = "pending"
                try:
                    store.save_plan(current)
                finally:
                    self._release_plan_locks(job["id"], lock_keys)
                raise
            coro = self._run_plan(current, job, lock_keys)
            if background:
                self._tasks[job["id"]] = asyncio.create_task(coro)
                return {"job_id": job["id"], "status": "running", "plan_id": current["id"],
                        "next": "poll job_status(job_id); job_cancel(job_id) stops after the current step"}
            await coro
            return self._job_view(job)
        return await self._call("plan_apply", "exec", fn, ref=ref)

    @staticmethod
    def _job_view(job: dict) -> dict:
        result = {k: job[k] for k in ("id", "plan", "vm", "provider", "status", "current", "total", "steps", "error")}
        if job.get("targets"):
            result["targets"] = job["targets"]
        return result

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

    async def _run_plan(self, plan: dict, job: dict, lock_keys: list[str]) -> None:
        store = self._store()
        token = _PLAN.set(plan["id"])
        targets = self._plan_targets(plan)
        by_ref = {target["ref"]: target for target in targets}
        initial = {}
        try:
            provs = self._active(self.executor)
            for target in targets:
                prov = provs.get(target["provider"])
                initial[target["ref"]] = await self._state(prov, target["vm"]) if prov else None
            for i, step in enumerate(plan["steps"]):
                if job["cancel"]:
                    job["status"] = "cancelled"
                    break
                job["current"] = i
                rec = {"i": i + 1, "op": step["op"], "status": "running"}
                step_ref = step.get("vm") or targets[0]["ref"]
                step_target = by_ref[step_ref]
                if plan.get("targets") and step.get("vm"):
                    rec["vm"] = step_ref
                job["steps"].append(rec)
                store.save_job({k: v for k, v in job.items()})
                try:
                    rec["detail"] = await self._exec_step(step_ref, step_target["vm"], step, job)
                    rec["status"] = "ok"
                except Exception as e:                       # Stop after a failed step; NEVER continue.
                    rec["status"], rec["detail"] = "failed", str(e)[:300]
                    job["status"], job["error"] = "failed", f'step {i + 1} ({step["op"]}): {str(e)[:300]}'
                    if plan["on_failure"] == "restore_power":
                        restored = {target["ref"]: await self._restore_power(target["ref"], initial[target["ref"]])
                                    for target in targets}
                        job["restore"] = restored if plan.get("targets") else restored[targets[0]["ref"]]
                    break
            else:
                job["status"] = "done"
                job["current"] = len(plan["steps"])
        finally:
            job["ended"] = time.time()
            if job["status"] == "running":
                job["status"] = "failed"
            try:
                fresh = store.load_plan(plan["id"])
                fresh["status"] = "applied" if job["status"] == "done" else job["status"]
                fresh["runs"].append({"job": job["id"], "status": job["status"], "at": job["ended"]})
                store.save_plan(fresh)
                store.save_job(job)
            finally:
                self._release_plan_locks(job["id"], lock_keys)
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
        if op in {"guest_service_start", "guest_service_stop", "guest_service_restart",
                  "guest_service_enable", "guest_service_disable"}:
            action = op.rsplit("_", 1)[1]
            res = await self.guest_service_control(ref, step["service"], action)
            if res["status"] != "verified":
                raise VmloomError("plan_step_failed", detail=f'{op}: {res["status"]}')
            return res["status"]
        if op == "guest_package_install":
            res = await self.guest_package_install(ref, step["package"], step["preview"])
            if res["status"] != "verified":
                raise VmloomError("plan_step_failed", detail=f'{op}: {res["status"]}')
            return res["status"]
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
            validated = cls.validated_for(opts) if hasattr(cls, "validated_for") else cls.validated
            out[name] = {"enabled": opts.get("enabled", "auto"), "available": prov.available(),
                         "validated": validated, "capabilities": sorted(cls.capabilities)}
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
        """Uniform result contract: verified | completed_unverified (never report success without evidence)."""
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
        """Deletion is verified when the snapshot is no longer listed. Restoration is provable only on hypervisors
        that expose the current snapshot (VirtualBox, libvirt); otherwise report it as unverified."""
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
        """Require an existing snapshot by exact name and, outside dry-run, confirmation of the exact VM name."""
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
