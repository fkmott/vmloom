"""Serveur MCP : Code Mode au centre (search / get_schema / execute) ou mode direct."""
from __future__ import annotations
import asyncio, sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastmcp import FastMCP
from fastmcp.experimental.transforms.code_mode import CodeMode

from .errors import VmloomError
from .sandbox import BuiltinSandboxProvider
from .service import Service

_PROBE: tuple[bool, str | None] | None = None
PROBE_TIMEOUT_S = 5.0                 # A working Monty responds in under a second; longer likely means it is blocked.
PROBE_TTL_S = 24 * 3600               # Keep the result for about 24 hours in the data directory.
PROBE_FILE = "monty-probe.json"


def _fingerprint() -> str:
    """The cache is valid only for this Python executable and fastmcp version."""
    try:
        from fastmcp import __version__ as fv
    except Exception:
        fv = "?"
    return f"{sys.version_info[:3]}|{sys.executable}|fastmcp {fv}"


def _cache_read(cache_dir, now: float):
    import json
    try:
        d = json.loads((cache_dir / PROBE_FILE).read_text(encoding="utf-8"))
        if d.get("fingerprint") == _fingerprint() and 0 <= now - float(d["at"]) < PROBE_TTL_S:
            return bool(d["ok"]), d.get("reason")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _cache_write(cache_dir, ok: bool, reason: str | None, now: float) -> None:
    import json
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / PROBE_FILE).write_text(json.dumps(
            {"ok": ok, "reason": reason, "at": now, "fingerprint": _fingerprint()}), encoding="utf-8")
    except OSError:
        pass                                  # An unreadable or unwritable cache must never block startup.


def probe_monty(timeout: float = PROBE_TIMEOUT_S, refresh: bool = False, cache_dir=None,
                now: float | None = None) -> tuple[bool, str | None]:
    """Actually launch the Monty sandbox in a separate thread, including from an asyncio loop.
    Cache the result in memory and in `cache_dir/monty-probe.json` for about 24 hours to avoid repeated startup delays."""
    import time
    global _PROBE
    now = time.time() if now is None else now
    if _PROBE is not None and not refresh:
        return _PROBE
    if cache_dir is not None and not refresh:
        cached = _cache_read(cache_dir, now)
        if cached is not None:
            _PROBE = cached
            return _PROBE

    def work() -> bool:
        async def go():
            from fastmcp.experimental.transforms.code_mode import MontySandboxProvider
            return await asyncio.wait_for(MontySandboxProvider().run("1 + 1"), timeout)
        return asyncio.run(go()) == 2

    try:
        with ThreadPoolExecutor(max_workers=1) as ex:
            ok = ex.submit(work).result(timeout + 2)
        _PROBE = (bool(ok), None if ok else "unexpected result")
    except Exception as e:                      # Windows block, missing executable, timeout, etc.
        detail = str(e).strip()
        if isinstance(e, (TimeoutError, asyncio.TimeoutError)) or not detail:
            detail = (f"no answer from Monty within {timeout:g} s (usually Windows application control blocking monty.exe)"
                      if isinstance(e, (TimeoutError, asyncio.TimeoutError)) else "no error message from Monty")
        _PROBE = (False, f"{type(e).__name__}: {detail[:300]}")
    if cache_dir is not None:
        _cache_write(cache_dir, _PROBE[0], _PROBE[1], now)
    return _PROBE


def pick_sandbox(cfg):
    """Return (provider, name, fallback reason)."""
    pref = cfg.sandbox
    if pref == "builtin":
        return BuiltinSandboxProvider(), "builtin", None
    ok, reason = probe_monty(cache_dir=cfg.data_dir)
    if ok:
        from fastmcp.experimental.transforms.code_mode import MontySandboxProvider
        return MontySandboxProvider(), "monty", None
    if pref == "monty":
        raise VmloomError("sandbox_unavailable", detail=reason)
    return BuiltinSandboxProvider(), "builtin", reason

INSTRUCTIONS = """\
vmloom controls virtual machines across hypervisors (VirtualBox and VMware supported; QEMU/libvirt, Hyper-V and Proxmox experimental).
A VM is referenced by name or UUID, optionally prefixed with its provider ("vmware:web-1");
use the prefix when the same name exists in several providers.
Workflow: use `search` to find tools, `get_schema` for their parameters, then `execute`
to run a Python script that chains `await call_tool(name, params)`.
Every tool returns an object with named keys (e.g. {"vms": [...]}).
Permissions: read < exec < full. The mode is a ceiling set by a human; you cannot raise it.
If a call is denied, tell the human which level is needed instead of retrying.
Mutating tools return a status: verified (state confirmed), completed_unverified (accepted, not confirmed:
check again, never claim success), or planned (dry run). They accept dry_run=true to preview the exact commands,
and are rate-limited (changes per minute). Prefer one script chaining several calls.
For an approved multi-VM plan, pass vm as a list of 2-10 names and set vm on every VM-specific step
to one of those names (provider:name when needed). Plans execute in order and stop at the first failure.
Linux service changes and apt package installation are available only as typed, human-approved plan steps and only for entries
explicitly allowlisted under guest.vms.<pattern>.services/packages. Start/stop/restart require exec; enable/disable and installs require full.
Package plans seal an apt simulation into the approval and refuse to apply if it changes. An administrator must configure the guest's exact sudoers rule.
"""


def create_server(svc: Service) -> FastMCP:
    cfg = svc.cfg
    transforms = []
    svc.runtime = {"exposure": cfg.exposure, "sandbox": None, "note": None}
    if cfg.exposure == "code":
        provider, name, reason = pick_sandbox(cfg)
        svc.runtime.update(sandbox=name, note=reason)
        if reason:
            print(f"[vmloom] Code Mode: Monty unavailable ({reason}); using the built-in interpreter.",
                  file=sys.stderr)
        transforms = [CodeMode(max_tool_calls=cfg.max_tool_calls, wall_clock_timeout_secs=cfg.script_timeout_s,
                               sandbox_provider=provider)]
    mcp = FastMCP("vmloom", instructions=INSTRUCTIONS, transforms=transforms)

    @mcp.tool(tags={"inventory", "read"})
    async def vm_list(provider: str | None = None, state: str | None = None) -> dict[str, Any]:
        """List VMs from all enabled providers (provider, id, name, state). Optional filters: provider, state (running, poweroff, paused, saved). Per-provider failures are reported in `errors`."""
        return await svc.vm_list(provider, state)

    @mcp.tool(tags={"inventory", "read"})
    async def vm_info(vm: str, provider: str | None = None) -> dict[str, Any]:
        """Details of one VM: state, OS type, RAM, CPUs, network adapters, disks. `vm` is a name or UUID, optionally "provider:name"."""
        return await svc.vm_info(vm, provider)

    @mcp.tool(tags={"inventory", "read"})
    async def provider_capabilities() -> dict[str, Any]:
        """List the available hypervisor providers and what each one supports."""
        return svc.provider_capabilities()

    @mcp.tool(tags={"plan", "read"})
    async def plan_create(vm: str | list[str], title: str, steps: list[dict[str, Any]], ttl_s: int = 3600,
                          on_failure: str = "stop", provider: str | None = None) -> dict[str, Any]:
        """Prepare a change plan (changes nothing). vm is one name, or a list of 2-10 names for a multi-VM plan. In multi-VM plans, each VM-specific step must include "vm":"provider:name" (or an unambiguous listed name); sleep does not need a target. steps are typed: {"op":"snapshot","name":..} | start | shutdown | pause | resume | save_state | {"op":"poweroff","force":true} | {"op":"wait_state","state":"running|poweroff|paused|saved","timeout_s":120} | {"op":"verify_state","state":..} | guest_service_start/guest_service_stop/guest_service_restart (exec) | guest_service_enable/guest_service_disable (full) | guest_package_install (full, includes an apt simulation preview) | guest_check | {"op":"sleep","seconds":n}. Guest changes require an explicit per-VM allowlist. A step may add "allow_unverified": true. on_failure: stop | restore_power. A HUMAN must approve it (vmloom plan approve <id>) before plan_apply works; you cannot approve it yourself. Suggested safe pattern: snapshot first, then the change, then wait_state/verify_state."""
        return await svc.plan_create(vm, title, steps, ttl_s, on_failure, provider)

    @mcp.tool(tags={"plan", "read"})
    async def plan_show(plan_id: str) -> dict[str, Any]:
        """Show a plan: steps, status (pending/running/applied/failed/cancelled), whether a human approved it."""
        return svc.plan_show(plan_id)

    @mcp.tool(tags={"plan", "read"})
    async def plan_list() -> dict[str, Any]:
        """List recent plans with their status and approval."""
        return svc.plan_list()

    @mcp.tool(tags={"plan", "exec"})
    async def plan_apply(plan_id: str, background: bool = False) -> dict[str, Any]:
        """Apply an APPROVED plan step by step (each step goes through the normal permission, rate-limit, audit and verification). Stops at the first failed step. One approval = one execution. background=true returns a job_id to poll with job_status (use it for long plans: scripts are short)."""
        return await svc.plan_apply(plan_id, background)

    @mcp.tool(tags={"plan", "read"})
    async def job_status(job_id: str) -> dict[str, Any]:
        """Progress of a plan execution: status, current step, per-step results, error."""
        return svc.job_status(job_id)

    @mcp.tool(tags={"plan", "exec"})
    async def job_cancel(job_id: str) -> dict[str, Any]:
        """Ask a running job to stop after its current step."""
        return svc.job_cancel(job_id)

    @mcp.tool(tags={"guest", "read"})
    async def guest_ip(vm: str, provider: str | None = None) -> dict[str, Any]:
        """IPv4 address(es) of a running VM, from the hypervisor (needs guest tools/agent in the VM)."""
        return await svc.guest_ip(vm, provider)

    @mcp.tool(tags={"guest", "read"})
    async def guest_inspect(vm: str, host: str | None = None, user: str | None = None, port: int | None = None,
                            provider: str | None = None) -> dict[str, Any]:
        """Read-only look INSIDE a running Linux VM over SSH (key only, fixed commands): OS, hostname, interfaces/IPv4/IPv6, routes, gateway, DNS, disks, memory, failed services, listening ports, network manager. The VM must be prepared first (see guest_prepare)."""
        return await svc.guest_inspect(vm, host, user, port, provider)

    @mcp.tool(tags={"guest", "read"})
    async def guest_services(vm: str, host: str | None = None, user: str | None = None, port: int | None = None,
                             provider: str | None = None) -> dict[str, Any]:
        """List up to 100 systemd services in a running Linux VM using fixed, read-only SSH commands."""
        return await svc.guest_services(vm, host, user, port, provider)

    @mcp.tool(tags={"guest", "read"})
    async def guest_service_status(vm: str, service: str, host: str | None = None, user: str | None = None,
                                   port: int | None = None, provider: str | None = None) -> dict[str, Any]:
        """Read the status of one service explicitly allowlisted in guest.vms.<pattern>.services."""
        return await svc.guest_service_status(vm, service, host, user, port, provider)

    @mcp.tool(tags={"guest", "read"})
    async def guest_package_preview(vm: str, package: str, host: str | None = None, user: str | None = None,
                                    port: int | None = None, provider: str | None = None) -> dict[str, Any]:
        """Preview an apt installation without changing the guest. The package must be allowlisted in guest.vms.<pattern>.packages."""
        return await svc.guest_package_preview(vm, package, host, user, port, provider)

    @mcp.tool(tags={"guest", "exec"})
    async def guest_probe(vm: str, kind: str, target: str, port: int | None = None, host: str | None = None,
                          provider: str | None = None) -> dict[str, Any]:
        """Network test run FROM the VM toward a lab target: kind = ping | tcp (needs port) | dns | http (port optional, default 80). Target must be a lab address (private IP, single-label name, .lan/.local). Use it to verify services from a client VM."""
        return await svc.guest_probe(vm, kind, target, port, host, provider)

    @mcp.tool(tags={"guest", "read"})
    async def guest_prepare(vm: str, user: str | None = None) -> dict[str, Any]:
        """Instructions (for a HUMAN to run inside the VM as admin) that authorize vmloom's SSH key on a dedicated account. With services/packages allowlisted in host config, also prints the exact narrow sudoers rule required for approved plans. Does not run anything."""
        return await svc.guest_prepare(vm, user, create_key=False)

    @mcp.tool(tags={"health", "read"})
    async def vm_health(vm: str | None = None, provider: str | None = None, record: bool = True,
                        only_problems: bool = True) -> dict[str, Any]:
        """Health check (read-only): abnormal states, missing VM files, stale locks, low host disk space, long snapshot chains, VMs that disappeared or stopped since the last check. Every finding has evidence, a confidence level and next steps. With no `vm`, checks all visible VMs and updates the inventory journal (record=true)."""
        return await svc.vm_health(vm, provider, record, only_problems)

    @mcp.tool(tags={"health", "read"})
    async def vm_logs(vm: str, lines: int = 100, errors_only: bool = False, provider: str | None = None) -> dict[str, Any]:
        """Last lines of a VM's own log file (VBox.log, vmware.log, libvirt qemu log). Bounded (300 lines, 64 KB). errors_only keeps lines mentioning errors, warnings, locks, crashes."""
        return await svc.vm_logs(vm, lines, errors_only, provider)

    @mcp.tool(tags={"health", "read"})
    async def explain_error(query: str) -> dict[str, Any]:
        """Explain a vmloom error code (VML-E001...) or paste a raw hypervisor error message: returns known causes and fixes."""
        return svc.explain_error(query)

    @mcp.tool(tags={"governance", "read"})
    async def policy_show() -> dict[str, Any]:
        """Show the effective permission policy (mode, allowed VMs, per-VM caps)."""
        return svc.policy_show()

    @mcp.tool(tags={"governance", "read"})
    async def audit_tail(n: int = 20) -> dict[str, Any]:
        """Latest audit log entries (max 200)."""
        return svc.audit_tail(n)

    @mcp.tool(tags={"snapshot", "read"})
    async def snapshot_list(vm: str, provider: str | None = None) -> dict[str, Any]:
        """List the snapshots of a VM (max 40 lines)."""
        return await svc.snapshot_list(vm, provider)

    @mcp.tool(tags={"power", "exec"})
    async def vm_start(vm: str, headless: bool = True, provider: str | None = None,
                       dry_run: bool = False) -> dict[str, Any]:
        """Start a powered-off or saved VM (headless by default). Needs level exec."""
        return await svc.vm_start(vm, headless, provider, dry_run)

    @mcp.tool(tags={"power", "exec"})
    async def vm_shutdown(vm: str, provider: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        """Request a graceful (ACPI) shutdown of a running VM. Needs level exec."""
        return await svc.vm_shutdown(vm, provider, dry_run)

    @mcp.tool(tags={"power", "exec"})
    async def vm_pause(vm: str, provider: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        """Pause a running VM. Needs level exec."""
        return await svc.vm_pause(vm, provider, dry_run)

    @mcp.tool(tags={"power", "exec"})
    async def vm_resume(vm: str, provider: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        """Resume a paused VM. Needs level exec."""
        return await svc.vm_resume(vm, provider, dry_run)

    @mcp.tool(tags={"power", "exec"})
    async def vm_save_state(vm: str, provider: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        """Save the state of a running or paused VM to disk and stop it. Needs level exec."""
        return await svc.vm_save_state(vm, provider, dry_run)

    @mcp.tool(tags={"power", "exec"})
    async def vm_poweroff(vm: str, force: bool = False, provider: str | None = None,
                          dry_run: bool = False) -> dict[str, Any]:
        """ABRUPT power off (like pulling the plug). Requires force=true. Prefer vm_shutdown."""
        return await svc.vm_poweroff(vm, force, provider, dry_run)

    @mcp.tool(tags={"snapshot", "exec"})
    async def snapshot_take(vm: str, name: str, provider: str | None = None,
                            dry_run: bool = False) -> dict[str, Any]:
        """Take a snapshot. The VM must be powered off. Needs level exec."""
        return await svc.snapshot_take(vm, name, provider, dry_run)

    @mcp.tool(tags={"snapshot", "full", "destructive"})
    async def snapshot_restore(vm: str, name: str, confirm: str | None = None, provider: str | None = None,
                               dry_run: bool = False) -> dict[str, Any]:
        """DESTRUCTIVE: roll the VM back to a snapshot (everything done since is lost). Needs level full and a powered-off VM. confirm must be the EXACT VM name (ask the human first); dry_run=true previews without confirm. Returns verified only if the hypervisor reports the new current snapshot; otherwise completed_unverified."""
        return await svc.snapshot_restore(vm, name, confirm, provider, dry_run)

    @mcp.tool(tags={"snapshot", "full", "destructive"})
    async def snapshot_delete(vm: str, name: str, confirm: str | None = None, provider: str | None = None,
                              dry_run: bool = False) -> dict[str, Any]:
        """DESTRUCTIVE: delete one snapshot (the disk changes it holds are merged; it cannot be undone). Needs level full and a powered-off VM. confirm must be the EXACT VM name (ask the human first); dry_run=true previews."""
        return await svc.snapshot_delete(vm, name, confirm, provider, dry_run)

    return mcp
