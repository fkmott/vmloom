"""Santé des VM : règles lisibles (faits -> constat avec preuve et confiance) + journal d'inventaire.

Aucune règle ne MODIFIE quoi que ce soit : elles lisent, constatent, proposent une suite.
Ajouter une règle = une petite fonction + un test. Chaque panne rencontrée sur le terrain peut devenir une règle.
"""
from __future__ import annotations
import json, os, shutil, time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .diagnostics import find_issues, hint_line
from .errors import VmloomError
from .models import VM

ABNORMAL = {"aborted", "inaccessible", "gurumeditation", "stuck", "crashed"}
STOPPED = {"poweroff", "saved", "aborted", "inaccessible", "gurumeditation", "crashed"}
STOP_TOOLS = {"vm_shutdown", "vm_poweroff", "vm_save_state"}


@dataclass
class Finding:
    rule: str
    status: str                     # ok | warn | ko | unknown
    evidence: str
    confidence: str = "high"        # high | medium | low
    next: list[str] = field(default_factory=list)


class Journal:
    """Dernier inventaire connu (pour détecter disparitions, apparitions et changements d'état)."""

    def __init__(self, path: Path | None):
        self.path = path

    def load(self) -> dict:
        if not self.path or not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("vms", {})
        except (OSError, ValueError):
            return {}

    def save(self, vms: dict) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"vms": vms}, indent=1, ensure_ascii=False), encoding="utf-8")


def key_of(vm: VM) -> str:
    return f"{vm.provider}:{vm.id}"


# ---------------------------------------------------------------------------------------- règles
def rule_state(vm: VM, ctx) -> list[Finding]:
    if vm.state in ABNORMAL:
        return [Finding("state_abnormal", "ko", f"state is '{vm.state}'", "high",
                        ["vm_logs (errors_only=true)", "explain_error VML-E009"])]
    if vm.state in (None, "unknown"):
        return [Finding("state_abnormal", "unknown", "state could not be read", "low", ["vm_info"])]
    return [Finding("state_abnormal", "ok", f"state is '{vm.state}'")]


def rule_files(vm: VM, ctx) -> list[Finding]:
    if not vm.local or not vm.files:
        return [Finding("files_present", "unknown", "files are not on this machine or not listed", "low")]
    missing, denied = [], []
    for f in vm.files:
        try:
            if not os.path.exists(f):
                missing.append(f)
        except PermissionError:
            denied.append(f)
    out = []
    if missing:
        out.append(Finding("files_present", "ko", "missing: " + "; ".join(missing[:5]), "high",
                           ["explain_error VML-E006", "restore from backup or re-attach the disk"]))
    if denied:
        out.append(Finding("files_present", "warn", "cannot read: " + "; ".join(denied[:5]), "medium",
                           ["explain_error VML-E007"]))
    return out or [Finding("files_present", "ok", f"{len(vm.files)} file(s) found")]


def rule_stale_lock(vm: VM, ctx) -> list[Finding]:
    if vm.provider != "vmware" or vm.state == "running":
        return []
    folder = Path(vm.id).parent
    try:
        locks = sorted(p.name for p in folder.glob("*.lck"))
    except OSError:
        return []
    if locks:
        return [Finding("stale_lock", "warn", f"lock folder(s) while the VM is not running: {', '.join(locks)}",
                        "medium", ["make sure the VM runs nowhere", "explain_error VML-E010"])]
    return []


def rule_host_disk(vm: VM, ctx) -> list[Finding]:
    if not vm.local or not vm.files:
        return []
    worst = None
    for f in vm.files:
        folder = Path(f).parent
        if folder.exists():
            free = shutil.disk_usage(folder).free / 1e9
            if worst is None or free < worst[0]:
                worst = (free, str(folder))
    if worst is None:
        return []
    free, where = worst
    if free < 1:
        return [Finding("host_disk_free", "ko", f"only {free:.1f} GB free on {where}", "high", ["explain_error VML-E018"])]
    if free < ctx.min_free_gb:
        return [Finding("host_disk_free", "warn", f"{free:.1f} GB free on {where} (threshold {ctx.min_free_gb} GB)", "high",
                        ["explain_error VML-E018"])]
    return [Finding("host_disk_free", "ok", f"{free:.0f} GB free")]


def rule_snapshots(vm: VM, ctx) -> list[Finding]:
    n = ctx.snapshot_count
    if n is None:
        return []
    if n > ctx.max_snapshots:
        return [Finding("snapshot_chain", "warn", f"{n} snapshots (threshold {ctx.max_snapshots}): long chains slow the disk",
                        "medium", ["consider merging/deleting old snapshots (human decision)"])]
    return [Finding("snapshot_chain", "ok", f"{n} snapshot(s)")]


def rule_state_changed(vm: VM, ctx) -> list[Finding]:
    prev = ctx.previous
    if not prev or prev.get("state") == vm.state:
        return []
    was_running = prev.get("state") == "running"
    if not (was_running and vm.state in STOPPED):
        return []
    ours = [e for e in ctx.audit_since(vm.name, prev.get("epoch", 0)) if e.get("tool") in STOP_TOOLS and e.get("allowed")]
    if ours:
        return [Finding("state_changed", "ok", f"was running, now '{vm.state}': stopped through vmloom ({ours[-1]['tool']})", "high")]
    sev = "ko" if vm.state in ABNORMAL else "warn"
    return [Finding("state_changed", sev, f"was running at last check, now '{vm.state}', and no vmloom stop action is recorded",
                    "medium", ["vm_logs (errors_only=true)"])]


RULES = [rule_state, rule_files, rule_stale_lock, rule_host_disk, rule_snapshots, rule_state_changed]


@dataclass
class Ctx:
    min_free_gb: float
    max_snapshots: int
    previous: dict | None
    snapshot_count: int | None
    audit_since: object


async def run_health(svc, vm: str | None, prov_name: str | None, provs: dict, record: bool, only_problems: bool) -> dict:
    cfg = svc.cfg
    journal = Journal(svc.journal_path)
    old = journal.load()
    now = time.time()
    results, errors, listed_ok = [], [], set()
    current: dict[str, dict] = {}
    seen_keys: set[str] = set()
    for pname, p in provs.items():
        if prov_name and pname != prov_name:
            continue
        try:
            vms = await p.list_vms()
        except VmloomError as e:
            issues = find_issues(str(e))
            errors.append({"provider": pname, "error": str(e), "issues": [i.code for i in issues],
                           "hint": hint_line(issues) if issues else None})
            continue
        listed_ok.add(pname)
        for v in vms[:60]:
            if not svc.policy.visible(v.name) or (vm and v.name != vm and v.id != vm):
                continue
            extra: list[Finding] = []
            full = v
            try:
                full = await p.info(v.name if not v.name.startswith("<inaccessible") else v.id)
            except VmloomError as e:
                extra.append(Finding("info_readable", "ko", f"cannot read the VM details: {str(e)[:200]}", "high",
                                     [f"explain_error {c.code}" for c in find_issues(str(e))] or ["vm_logs"]))
            snap_count = None
            if "snapshot.list" in p.capabilities and full.state != "inaccessible":
                try:
                    snap_count = len(await p.snapshot_list(full.name))
                except VmloomError:
                    snap_count = None
            k = key_of(full)
            seen_keys.add(k)
            ctx = Ctx(cfg.health_min_free_gb, cfg.health_max_snapshots, old.get(k), snap_count,
                      lambda name, since: svc.audit.events_since(name, since))
            findings = list(extra)
            for rule in RULES:
                try:
                    findings += rule(full, ctx)
                except Exception as e:                       # une règle ne doit jamais casser le diagnostic
                    findings.append(Finding(rule.__name__, "unknown", f"rule failed: {type(e).__name__}", "low"))
            results.append({"vm": full.name, "provider": pname, "state": full.state,
                            "findings": [asdict(f) for f in findings]})
            current[k] = {"provider": pname, "name": full.name, "state": full.state, "files": full.files,
                          "last_seen": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "epoch": now}
    disappeared, appeared = [], []
    if not vm:
        for k, e in old.items():
            if e.get("provider") in listed_ok and k not in seen_keys and svc.policy.visible(e.get("name", "")):
                still = [f for f in e.get("files", []) if os.path.exists(f)]
                ours = svc.audit.events_since(e.get("name", ""), e.get("epoch", 0))
                disappeared.append(asdict(Finding(
                    "vm_disappeared", "ko",
                    f"'{e.get('name')}' ({e.get('provider')}) was listed at {e.get('last_seen')} and is gone now; "
                    f"{len(still)}/{len(e.get('files', []))} of its files still exist; vmloom has no tool that deletes VMs"
                    + (f"; vmloom actions since: {[x.get('tool') for x in ours]}" if ours else "; no vmloom action recorded for it since"),
                    "high" if e.get("files") else "medium",
                    ["files still on disk => re-register the VM from its config file", "files gone => restore from backup",
                     "explain_error VML-E005"])))
        if old:
            appeared = [{"vm": c["name"], "provider": c["provider"]} for k, c in current.items() if k not in old]
    if record and not vm:
        keep = {k: e for k, e in old.items() if e.get("provider") not in listed_ok}   # fournisseur muet : on garde l'ancien relevé
        keep.update(current)
        journal.save(keep)
    rank = {"ok": 0, "unknown": 1, "warn": 2, "ko": 3}
    summary = {"ok": 0, "warn": 0, "ko": 0, "unknown": 0}
    for r in results:
        worst = max((f["status"] for f in r["findings"]), key=rank.get, default="ok")
        r["health"] = worst
        summary[worst] += 1
        if only_problems:
            r["findings"] = [f for f in r["findings"] if f["status"] != "ok"]
    summary["ko"] += len(disappeared)
    vms_out = [r for r in results if r["health"] != "ok" or not only_problems]
    return {"summary": summary, "vms": vms_out, "disappeared": disappeared, "appeared": appeared, "errors": errors,
            "checked": len(results), "journal": bool(svc.journal_path)}


def tail_file(path: Path, lines: int = 100, errors_only: bool = False, max_bytes: int = 65536) -> tuple[list[str], bool]:
    import re
    lines = max(1, min(int(lines), 300))
    size = path.stat().st_size
    with path.open("rb") as f:
        f.seek(max(0, size - max_bytes))
        data = f.read().decode("utf-8", "replace")
    out = data.replace("\r\n", "\n").splitlines()
    truncated = size > max_bytes
    if truncated and out:
        out = out[1:]                       # première ligne probablement coupée
    if errors_only:
        rx = re.compile(r"error|warn|fatal|fail|VERR_|panic|crash|denied|lock|abort", re.I)
        out = [l for l in out if rx.search(l)]
    return [l[:500] for l in out[-lines:]], truncated
