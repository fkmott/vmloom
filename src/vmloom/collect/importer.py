"""`vmloom import` : transforme un dossier de collecte (privé) en rapport anonymisé, fixtures et éléments de compatibilité."""
from __future__ import annotations
import asyncio, dataclasses, datetime as dt, json, re, shutil, tempfile
from pathlib import Path

from .. import __build__, __version__
from ..config import Config
from ..diagnostics import find_issues
from ..errors import VmloomError
from ..service import Service
from ..validate import Sanitizer
from .bundle import Bundle, Record, read_folder
from .catalog import BY_ID, SCHEMA, extract_refs
from .replay import ReplayExecutor
from .scenario import KNOWN_STATES, PREFIXES

_VMX_NAME = re.compile(r'^displayName\s*=\s*"(.*)"\s*$', re.I | re.M)


# Noms de fichiers (disques, ISO, captures, journaux...) : ils contiennent souvent le NOM D'ORIGINE de la VM (renommée depuis)
# ou un nom personnel (ex. un ISO téléchargé). On garde l'extension, jamais le nom.
_FILE_EXT = ("vdi|vmdk|vhd|vhdx|iso|img|qcow2|raw|webm|nvram|vbox|vbox-prev|vmx|vmsd|vmxf|vmem|vmss|vmsn|sav|log|xml|dmg|ova|ovf")
_FILE = re.compile(rf'(?<=[\\/])([^\\/"\n=]+?)\.({_FILE_EXT})\b', re.I)
_KEEP_FILE = re.compile(r"^(vm-\d+|uuid-\d+|\{uuid-\d+\}|file-\d+|snap-\d+|vmloom-scn-[0-9a-f]+|VBoxGuestAdditions|VBoxSVC|VBox|vmware|vmware-\d*|vmx|ovmf.*|OVMF.*)$", re.I)
_SNAP_NAMES = (re.compile(r"^\s*Name: (.+?) \(UUID: ", re.M), re.compile(r'^SnapshotName(?:-\d+)?="(.*)"\s*$', re.M))


def _scrub_files(san: Sanitizer, text: str) -> str:
    def sub(m):
        base = m.group(1)
        if _KEEP_FILE.match(base.strip("{}")):
            return m.group(0)
        alias = san.files.setdefault(base, f"file-{len(san.files) + 1}")
        return f"{alias}.{m.group(2)}"
    return _FILE.sub(sub, text)


_NAT_RULE = re.compile(r'(Forwarding\(\d+\)=")([^,"]*)')


def _scrub_rules(san: Sanitizer, text: str) -> str:
    """Les noms de règles de redirection NAT sont saisis par l'utilisateur (ex. « GNS3VM ») : remplacés par rule-N."""
    def sub(m):
        return m.group(1) + san.files.setdefault("rule:" + m.group(2), f"rule-{sum(1 for k in san.files if k.startswith('rule:')) + 1}")
    return _NAT_RULE.sub(sub, text)


def _clean(san: Sanitizer, text):
    """Sanitizer + filet de sécurité : identifiants repérés remplacés même hors forme GUID ; noms de fichiers masqués."""
    if not hasattr(san, "files"):
        san.files = {}
    out = san.clean(text)
    if out:
        for raw, alias in san.guids.items():
            out = re.sub(re.escape(raw), alias, out, flags=re.I)
        out = _scrub_rules(san, _scrub_files(san, out))
    return out


def _register_names(b: Bundle, san: Sanitizer) -> None:
    rec = b.get("vbox.list_vms")
    if rec:
        for name, uuid in re.findall(r'^"(.*)"\s+\{([^}]+)\}', rec.stdout, re.M):
            san.register(name)
            san.guids.setdefault(uuid.lower(), f"uuid-{len(san.guids) + 1}")
    for r in b.all("libvirt.list"):
        for n in extract_refs("lines", r.stdout):
            san.register(n)
    # noms de snapshots : du contenu de l'utilisateur (ex. « avant-incident ») -> snap-N
    snaps = [n for pid in ("vbox.snapshot_list", "vbox.showvminfo", "libvirt.snapshot_list") for r in b.all(pid)
             for rx in _SNAP_NAMES for n in rx.findall(r.stdout)]
    snaps += [l.strip() for r in b.all("libvirt.snapshot_list") for l in r.stdout.splitlines() if l.strip()]
    for n in sorted({n.strip() for n in snaps if len(n.strip()) >= 2}, key=len, reverse=True):
        if n not in san.aliases:
            san.aliases[n] = f"snap-{sum(1 for a in san.aliases.values() if a.startswith('snap-')) + 1}"
    for pid in ("hyperv.vm_list", "hyperv.snapshots", "hyperv.adapters"):
        for r in b.all(pid):
            for n in re.findall(r'"(?:VM)?Name"\s*:\s*"((?:[^"\\]|\\.)*)"', r.stdout):
                if len(n) >= 2 and n not in san.aliases:
                    san.register(n)
    for r in b.all("vmware.vmx_text"):
        m = _VMX_NAME.search(r.stdout)
        if m:
            san.register(m.group(1))
        stem = r.param.replace("\\", "/").rsplit("/", 1)[-1]
        san.register(stem[:-4] if stem.lower().endswith(".vmx") else stem)
        parent = r.param.replace("\\", "/").rsplit("/", 2)
        if len(parent) == 3:
            san.register(parent[1])                            # le nom du dossier de la VM


def _replay_config(b: Bundle, ex: ReplayExecutor) -> Config:
    hyps = set(b.hypervisors())
    uri = b.manifest.get("libvirt_uri", "qemu:///system")
    providers = {
        "virtualbox": {"enabled": "virtualbox" in hyps, "bin": "VBoxManage"},
        "vmware": {"enabled": "vmware" in hyps or bool(ex.vm_dirs), "vmrun": "vmrun", "vm_dirs": [str(d) for d in ex.vm_dirs]},
        "libvirt": {"enabled": "libvirt" in hyps, "virsh": "virsh", "uri": uri},
        "hyperv": {"enabled": False}, "proxmox": {"enabled": False},
    }
    return Config(mode="read", providers=providers, audit_log=None, verify_timeout_s=0)


async def _analyse(b: Bundle, ex: ReplayExecutor) -> dict:
    svc = Service(_replay_config(b, ex), ex, source="import", tty=False)
    out: dict = {"hypervisors": {}, "errors": []}
    try:
        res = await svc.vm_list()
    except VmloomError as e:
        return {"hypervisors": {}, "errors": [str(e)]}
    out["errors"] += [f'{e["provider"]}: {e["error"][:200]}' for e in res["errors"]]
    for v in res["vms"]:
        h = out["hypervisors"].setdefault(v["provider"], {"vm_count": 0, "states": {}, "info_failed": [], "missing_fields": {},
                                                          "with_snapshots": 0, "snapshot_count": 0, "guest_ip": {"found": 0, "none": 0, "error": 0}})
        h["vm_count"] += 1
        h["states"][v["state"]] = h["states"].get(v["state"], 0) + 1
        try:
            info = (await svc.vm_info(v["id"], provider=v["provider"]))["vm"]
            for f in ("ram_mb", "cpus", "os", "disks", "adapters"):
                if not info.get(f):
                    h["missing_fields"][f] = h["missing_fields"].get(f, 0) + 1
        except VmloomError as e:
            h["info_failed"].append({"vm": v["name"], "error": str(e)[:200]})
        try:
            snaps = (await svc.snapshot_list(v["id"], provider=v["provider"]))["snapshots"]
            if snaps:
                h["with_snapshots"] += 1
                h["snapshot_count"] += len(snaps)
        except VmloomError:
            pass
        try:
            h["guest_ip"]["found" if (await svc.guest_ip(v["id"], provider=v["provider"]))["ips"] else "none"] += 1
        except VmloomError:
            h["guest_ip"]["error"] += 1
    try:
        hl = await svc.vm_health(record=False, only_problems=True)
        out["health"] = {"summary": hl["summary"], "findings": [
            {"rule": f.get("rule"), "severity": f.get("severity"), "evidence": f.get("evidence", "")[:200]}
            for r in hl["vms"] for f in r["findings"]][:30]}
    except VmloomError as e:
        out["health"] = {"error": str(e)[:200]}
    return out


_EXPECTED_FAILURES = (("vbox.snapshot_list", re.compile(r"does not have any snapshots", re.I)),
                      ("libvirt.snapshot_current", re.compile(r"has no current snapshot", re.I)),
                      # vmrun refuse l'IP / l'etat des Tools d'une VM arretee : attendu, pas une panne
                      ("vmware.guest_ip", re.compile(r"virtual machine is not powered on", re.I)),
                      ("vmware.check_tools", re.compile(r"virtual machine is not powered on", re.I)))
WANTED_STATES = ("running", "poweroff", "paused", "saved", "aborted")
WANTED_HYPERVISORS = ("virtualbox", "vmware", "libvirt")


def _is_expected_failure(r: Record) -> bool:
    text = (r.stderr or "") + (r.stdout or "")
    return any(r.probe == pid and rx.search(text) for pid, rx in _EXPECTED_FAILURES)


SIMULATED_STATES = ("running", "poweroff", "paused", "saved")     # ce que le scenario sait fabriquer
OPPORTUNISTIC_STATES = ("aborted",)                              # non simulable : a noter seulement si on le rencontre chez quelqu'un


def _cov_entry(h: str, seen: list[str], extra: dict) -> dict:
    limits = [s_ for s_ in SIMULATED_STATES if s_ not in seen and (h, s_) in KNOWN_LIMITS]
    return {"states_seen": seen,
            "states_missing": [s_ for s_ in SIMULATED_STATES if s_ not in seen and (h, s_) not in KNOWN_LIMITS],
            "states_known_limit": limits,
            "states_opportunistic": [s_ for s_ in OPPORTUNISTIC_STATES if s_ not in seen], **extra}


def _coverage(analysis: dict, b: Bundle, scenario: dict | None = None) -> dict:
    """Ce que cette collecte couvre deja, et ce qu'il manque pour valider (calcule a partir des donnees reelles, jamais fixe)."""
    hyps = analysis["hypervisors"]
    scn = (scenario or {}).get("hypervisors", {})
    cov = {"hypervisors_missing": [h for h in WANTED_HYPERVISORS if h not in hyps and h not in scn], "per_hypervisor": {}}
    for h in list(hyps) + [x for x in scn if x not in hyps]:
        d = hyps.get(h, {"states": {}, "with_snapshots": 0, "guest_ip": {"found": 0}})
        seen = sorted(set(d["states"]) | set(scn.get(h, {}).get("states_observed", [])))
        cov["per_hypervisor"][h] = _cov_entry(h, seen, {"with_snapshots": d["with_snapshots"], "guest_ip_found": d["guest_ip"]["found"],
                                                        "from_scenario": sorted(set(scn.get(h, {}).get("states_observed", [])))})
    return cov


def merge_coverage(reports: list[dict]) -> dict:
    """Couverture cumulee de plusieurs collectes (une tournee entiere) : ce qui manque APRES toutes les collectes."""
    per: dict[str, dict] = {}
    for r in reports:
        for h, c in (r.get("coverage") or {}).get("per_hypervisor", {}).items():
            e = per.setdefault(h, {"seen": set(), "snap": 0, "ip": 0, "scn": set()})
            e["seen"] |= set(c["states_seen"])
            e["snap"] += c.get("with_snapshots", 0)
            e["ip"] += c.get("guest_ip_found", 0)
            e["scn"] |= set(c.get("from_scenario", []))
    return {"hypervisors_missing": [h for h in WANTED_HYPERVISORS if h not in per],
            "per_hypervisor": {h: _cov_entry(h, sorted(e["seen"]), {"with_snapshots": e["snap"], "guest_ip_found": e["ip"],
                                                                    "from_scenario": sorted(e["scn"])}) for h, e in per.items()}}


KNOWN_LIMITS = {("vmware", "paused"): "vmrun cannot tell a paused VM from a running one (documented limit)"}
_HV_STATES = {"off": "poweroff", "running": "running", "paused": "paused", "saved": "saved"}


def _scenario(b: Bundle, san: Sanitizer) -> dict | None:
    """Étapes du scénario (VM jetable) : pour chaque étape, l'état attendu comparé à ce que les VRAIS providers lisent
    dans les sorties enregistrées. Un écart = une vraie information sur un provider ou sur l'hyperviseur."""
    by: dict[str, list[Record]] = {}
    for r in b.records:
        if r.phase:
            by.setdefault(r.phase, []).append(r)
    if not by:
        return None
    hyps: dict[str, dict] = {}
    for phase, recs in by.items():
        pfx, _, rest = phase.partition("-")
        hyp = PREFIXES.get(pfx)
        if not hyp:
            continue
        _, _, state = rest.partition("-")
        if state == "cleanup":                                    # nettoyage : on vérifie seulement que la VM jetable a bien été supprimée
            steps = [r for r in recs if r.probe == "scn.step"]
            hyps.setdefault(hyp, {"phases": []})["cleanup"] = {
                "steps": [{"step": r.param.split(":", 1)[-1], "rc": r.rc} for r in steps],
                "ok": bool(steps) and steps[-1].rc == 0,
                "error": _clean(san, (steps[-1].stderr or steps[-1].stdout)[:200]) if steps and steps[-1].rc else None}
            continue
        step = next((r for r in recs if r.probe == "scn.step"), None)
        e = {"phase": phase, "step": step.param.split(":", 1)[-1] if step else None, "step_rc": step.rc if step else None,
             "step_error": _clean(san, (step.stderr or step.stdout)[:200]) if step and step.rc else None,
             "expected": state if state in KNOWN_STATES else None, "observed": None, "match": None}
        reads = [dataclasses.replace(r, phase="") for r in recs if r.probe != "scn.step"]
        if reads and hyp in ("virtualbox", "vmware", "libvirt"):
            sub = Bundle(b.manifest, reads)
            with tempfile.TemporaryDirectory(prefix="vmloom-scn-") as td:
                ex = ReplayExecutor(sub, workdir=Path(td))
                a = asyncio.run(_analyse(sub, ex))
            h = a["hypervisors"].get(hyp)
            states = sorted(h["states"]) if h else []
            e["observed"] = states[0] if len(states) == 1 else (states or None)
            e["snapshots"] = h["snapshot_count"] if h else 0
            if ex.misses:
                e["replay_misses"] = sorted(set(ex.misses))[:10]
            if a["errors"]:
                e["errors"] = [_clean(san, x) for x in a["errors"][:3]]
        elif hyp == "hyperv" and step and step.rc == 0:
            e["observed"] = _HV_STATES.get(step.stdout.strip().splitlines()[-1].strip().lower()) if step.stdout.strip() else None
        if e["expected"] and isinstance(e["observed"], str):
            e["match"] = e["observed"] == e["expected"]
            if e["match"] is False and (hyp, e["expected"]) in KNOWN_LIMITS:
                e["match"], e["note"] = None, KNOWN_LIMITS[(hyp, e["expected"])]       # limite connue et documentée : pas un écart
        hyps.setdefault(hyp, {"phases": []})["phases"].append(e)
    for h in hyps.values():
        ph = h["phases"]
        h.update(steps=len(ph), steps_failed=sum(1 for e in ph if e["step_rc"] not in (0, None)),
                 matched=sum(1 for e in ph if e["match"] is True), mismatched=sum(1 for e in ph if e["match"] is False),
                 states_observed=sorted({e["observed"] for e in ph if isinstance(e["observed"], str)}))
    return {"vm": b.manifest.get("scenario_vm"), "hypervisors": hyps}


def _snapshot_sample(text: str) -> list[str]:
    return text.splitlines()[:3]


def _unique_dir(path: Path) -> Path:
    """Jamais deux imports dans le meme dossier (deux collectes importees dans la meme seconde) : suffixe -2, -3..."""
    if not path.exists():
        return path
    n = 2
    while (path.parent / f"{path.name}-{n}").exists():
        n += 1
    return path.parent / f"{path.name}-{n}"


def import_bundle(folder: Path, out_root: Path, delete_raw: bool = False) -> dict:
    b = read_folder(folder)
    san = Sanitizer()
    _register_names(b, san)
    base = Bundle(b.manifest, [r for r in b.records if not r.phase])
    ex = ReplayExecutor(base)
    analysis = asyncio.run(_analyse(base, ex))
    scenario = _scenario(b, san)

    failed, expected, ctx_failed = [], 0, 0
    for r in b.records:
        if r.phase or r.probe == "scn.step":
            continue                                               # scénario : analysé à part
        if r.rc != 0 and BY_ID[r.probe].context:
            ctx_failed += 1                                        # donnée de contexte indisponible (ex. outil absent) : informatif
        elif r.rc != 0 and _is_expected_failure(r):
            expected += 1                                          # ex. VirtualBox répond rc=1 pour une VM sans snapshot : normal
        elif r.rc != 0:
            issues = find_issues((r.stderr or r.stdout)[:2000])
            failed.append({"probe": r.probe, "param": _clean(san, r.param), "rc": r.rc,
                           "error": _clean(san, (r.stderr or r.stdout)[:240]),
                           "known_error": issues[0].code if issues else None})
    host = {}
    hr = b.get("host.info")
    if hr:
        host = dict(l.split("=", 1) for l in hr.stdout.splitlines() if "=" in l)
    ver = {}
    for pid, key in (("vbox.version", "virtualbox"), ("libvirt.version", "libvirt")):
        r = b.get(pid)
        if r and r.rc == 0:
            ver[key] = _clean(san, " | ".join(_snapshot_sample(r.stdout)))
    report = {
        "schema": SCHEMA, "imported_with": f"{__version__} (build {__build__})", "imported_at": dt.datetime.now().isoformat(timespec="seconds"),
        "collector": b.manifest.get("collector"), "collector_version": b.manifest.get("collector_version"),
        "mode": b.manifest.get("mode"), "host": {k: _clean(san, v) for k, v in host.items()},
        "commands": {"total": len(b.records), "failed": len(failed), "expected_nonzero": expected, "context_failed": ctx_failed, "failures": failed[:40]},
        "tool_versions": ver, "hypervisors_found": b.hypervisors(),
        "analysis": analysis, "coverage": _coverage(analysis, b, scenario), "scenario": scenario, "replay_misses": sorted(set(ex.misses))[:40],
        "unused_records": sorted({BY_ID[r.probe].id for r in b.records if r.seq not in ex.used and r.rc == 0 and not r.phase
                                  and BY_ID[r.probe].kind == "cmd" and not BY_ID[r.probe].context}),
        "context_records": sorted({r.probe for r in b.records if BY_ID[r.probe].context and r.rc == 0 and not r.phase}),
    }
    report = json.loads(_clean(san, json.dumps(report, ensure_ascii=False)))
    fixtures = [{"probe": r.probe, "param": _clean(san, r.param), "rc": r.rc,
                 "stdout": _clean(san, r.stdout), "stderr": _clean(san, r.stderr), **({"phase": r.phase} if r.phase else {})}
                for r in b.records]
    compat = {"schema": SCHEMA, "host": {k: report["host"].get(k) for k in ("os", "os_version", "os_release", "distro", "arch")},
              "tool_versions": ver,
              "hypervisors": {h: {"vm_count": d["vm_count"], "info_failed": len(d["info_failed"]),
                                  "missing_fields": d["missing_fields"], "guest_ip": d["guest_ip"]}
                              for h, d in analysis["hypervisors"].items()}}
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = _unique_dir(Path(out_root) / f"import-{stamp}")
    (out / "a-envoyer").mkdir(parents=True, exist_ok=True)
    (out / "prive").mkdir(parents=True, exist_ok=True)
    (out / "a-envoyer" / "rapport.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "a-envoyer" / "rapport.md").write_text(render_md(report), encoding="utf-8")
    (out / "a-envoyer" / "fixtures.json").write_text(json.dumps({"schema": SCHEMA, "manifest": {"collector": b.manifest.get("collector")},
                                                                "records": fixtures}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "a-envoyer" / "compat.json").write_text(json.dumps(compat, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "prive" / "correspondance.json").write_text(json.dumps({"vm": san.aliases, "uuid": san.guids}, indent=1), encoding="utf-8")
    deleted = False
    if delete_raw:
        shutil.rmtree(folder)
        deleted = True
    return {"out": str(out), "report": report, "raw_deleted": deleted}


def load_fixtures(path: Path) -> Bundle:
    """fixtures.json (anonymisé) -> Bundle rejouable : sert de jeu de tests de non-régression."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    recs = [Record(i, r["probe"], r["param"], int(r["rc"]), 0, r["stdout"], r["stderr"], r.get("phase", "")) for i, r in enumerate(d["records"], 1)
            if r["probe"] in BY_ID]
    return Bundle({"schema": str(d["schema"]), **{k: str(v) for k, v in d.get("manifest", {}).items()}}, recs)


def render_md(r: dict) -> str:
    L = [f"# vmloom import report (anonymised)", "",
         f"- collector: {r['collector']} {r['collector_version']} ({r['mode']}) · imported with vmloom {r['imported_with']}",
         f"- host: {r['host'].get('os', '?')} {r['host'].get('os_version', r['host'].get('os_release', ''))} {r['host'].get('arch', '')}",
         f"- commands: {r['commands']['total']} run, {r['commands']['failed']} failed"
         + (f" (+{r['commands']['expected_nonzero']} expected non-zero, e.g. a VM without snapshots)" if r["commands"].get("expected_nonzero") else ""),
         f"- tool versions: {r['tool_versions'] or 'n/a'}", ""]
    for h, d in r["analysis"]["hypervisors"].items():
        L += [f"## {h}", f"- VMs: {d['vm_count']} · states: {d['states']}",
              f"- info failures: {len(d['info_failed'])} · missing fields: {d['missing_fields'] or 'none'}",
              f"- VMs with snapshots: {d['with_snapshots']} · guest IP: {d['guest_ip']}", ""]
    if r["analysis"]["errors"]:
        L += ["## provider errors"] + [f"- {e}" for e in r["analysis"]["errors"]] + [""]
    if r["commands"]["failures"]:
        L += ["## failed commands"] + [f"- {f['probe']} {f['param']}: rc={f['rc']} {f['error']} (known: {f['known_error']})"
                                      for f in r["commands"]["failures"]] + [""]
    if r["replay_misses"]:
        L += ["## replay misses (analyzer wanted something not collected)"] + [f"- {m}" for m in r["replay_misses"]] + [""]
    sc = r.get("scenario")
    if sc:
        L += [f"## scenario (throwaway VM {sc.get('vm')})"]
        for h, d in sc["hypervisors"].items():
            L.append(f"- {h}: {d['steps']} steps, {d['steps_failed']} failed, states matched {d['matched']}, mismatched {d['mismatched']}"
                 + (f", cleanup {'ok' if d['cleanup']['ok'] else 'FAILED: ' + str(d['cleanup']['error'])}" if d.get("cleanup") else ""))
            for e in d["phases"]:
                flag = "ok" if e["match"] else ("MISMATCH" if e["match"] is False else "-")
                L.append(f"  - {e['phase']} [{e['step']}] rc={e['step_rc']} expected={e['expected']} observed={e['observed']} {flag}"
                         + (f" ERROR: {e['step_error']}" if e["step_error"] else ""))
        L.append("")
    cov = r.get("coverage") or {}
    if cov:
        L += ["## coverage (what to collect next)"]
        if cov["hypervisors_missing"]:
            L.append(f"- hypervisors not seen: {', '.join(cov['hypervisors_missing'])}")
        for h, c in cov["per_hypervisor"].items():
            L.append(f"- {h}: states seen {c['states_seen']} · missing {c['states_missing'] or 'none'}"
                     + (f" · known limit {c['states_known_limit']}" if c.get("states_known_limit") else "")
                     + (f" · only if met naturally {c['states_opportunistic']}" if c.get("states_opportunistic") else ""))
        L.append("")
    return "\n".join(L) + "\n"


# ---- import par lot : une tournee entiere en une commande -------------------------------------------------------------
MARKER = ".vmloom-imported"


def find_bundles(root: Path) -> list[Path]:
    """Un dossier de collecte, ou un dossier qui en contient plusieurs (collectes/), ou le dossier du kit (qui contient collectes/)."""
    root = Path(root)
    if (root / "manifest.ini").exists():
        return [root]
    for base in (root, root / "collectes"):
        found = sorted(p for p in base.iterdir() if p.is_dir() and (p / "manifest.ini").exists()) if base.is_dir() else []
        if found:
            return found
    return []


def _already_imported(folder: Path) -> bool:
    try:
        return (folder / MARKER).read_text(encoding="utf-8").strip() == str(__build__)
    except OSError:
        return False


def import_many(root: Path, out_root: Path, again: bool = False, keep_dirs: bool = False) -> dict:
    """Importe toutes les collectes d'un dossier et ne laisse que l'essentiel dans imports/ :
       - envoi-<date>.zip   : LE fichier a envoyer (anonymise ; jamais de donnees privees dedans)
       - prive-<date>/      : les tables de correspondance (alias -> vrais noms), a ne jamais envoyer
       Les dossiers intermediaires import-* sont supprimes (keep_dirs=True : on garde aussi envoi-<date>/ deplie)."""
    bundles = find_bundles(root)
    if not bundles:
        raise VmloomError("import_no_bundle", folder=str(root))
    todo = [f for f in bundles if again or not _already_imported(f)]
    skipped = [f.name for f in bundles if f not in todo]
    out_root = Path(out_root)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    n = 1
    while True:                                                    # nom libre : ni dossier, ni zip, ni dossier prive deja la
        env = out_root / (f"envoi-{stamp}" if n == 1 else f"envoi-{stamp}-{n}")
        priv = out_root / env.name.replace("envoi-", "prive-")
        if not (env.exists() or Path(str(env) + ".zip").exists() or priv.exists()):
            break
        n += 1
    work = out_root / f".travail-{env.name}"
    items, reports = [], []
    try:
        for i, f in enumerate(todo, 1):
            res = import_bundle(f, work)
            rep = res["report"]
            hyps = "+".join(rep.get("hypervisors_found") or sorted((rep.get("scenario") or {}).get("hypervisors", {}))) or "none"
            name = f"{i:02d}-{rep.get('mode') or 'collect'}-{hyps}"
            shutil.copytree(Path(res["out"]) / "a-envoyer", env / name)
            if (Path(res["out"]) / "prive").is_dir():
                shutil.copytree(Path(res["out"]) / "prive", priv / name)
            try:
                (f / MARKER).write_text(str(__build__), encoding="utf-8")
            except OSError:
                pass                                               # cle en lecture seule : sans importance
            reports.append(rep)
            items.append({"name": name, "mode": rep.get("mode"), "hypervisors": hyps, "source": f.name,
                          "commands": rep["commands"]["total"], "failed": rep["commands"]["failed"],
                          "scenario": {h: {"matched": d["matched"], "mismatched": d["mismatched"], "steps_failed": d["steps_failed"]}
                                       for h, d in ((rep.get("scenario") or {}).get("hypervisors", {})).items()}})
    finally:
        shutil.rmtree(work, ignore_errors=True)                    # plus de dossiers import-* en vrac
    cov = merge_coverage(reports)
    zip_path = None
    if items:
        (env / "couverture.json").write_text(json.dumps({"collectes": items, "coverage": cov}, ensure_ascii=False, indent=2), encoding="utf-8")
        zip_path = shutil.make_archive(str(env), "zip", root_dir=str(env.parent), base_dir=env.name)
        if not keep_dirs:
            shutil.rmtree(env, ignore_errors=True)
    return {"envoi": str(env) if items and keep_dirs else None, "zip": zip_path, "prive": str(priv) if items and priv.exists() else None,
            "items": items, "skipped": skipped, "coverage": cov, "reports": reports}
