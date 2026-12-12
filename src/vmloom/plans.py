"""Plans de changement : l'IA PRÉPARE, un humain APPROUVE (terminal), vmloom APPLIQUE pas à pas avec vérification.

- Un plan = une liste d'étapes TYPÉES (snapshot, start, shutdown, wait_state...) : jamais de commande libre.
- Le plan est scellé par une empreinte SHA-256 : si une étape change après l'approbation, l'application est refusée.
- Une approbation = une seule exécution, valable un temps limité (ttl).
- Chaque étape passe par les vrais outils (permissions, limite de modifications, audit, vérification d'état).
- Une VM ne peut avoir qu'un seul plan en cours (pas de conflit de contrôle).
Limite connue : un agent qui peut écrire dans le dossier de données avec VOTRE compte pourrait falsifier un plan approuvé ;
la barrière réelle reste la politique système (voir SECURITY.md).
"""
from __future__ import annotations
import hashlib, json, re, time, uuid
from pathlib import Path

from .errors import VmloomError

PLAN_ID = re.compile(r"^p-[0-9a-f]{12}$")
JOB_ID = re.compile(r"^j-[0-9a-f]{12}$")
STATES = {"running", "poweroff", "paused", "saved", "aborted"}
SNAPSHOT_NAME = re.compile(r"^[A-Za-z0-9_(][A-Za-z0-9_ .:()\-]{0,63}$")
MAX_STEPS = 30

# op -> {argument: (type, obligatoire)}
SPEC: dict[str, dict] = {
    "snapshot": {"name": ("snapname", True)},
    "snapshot_restore": {"name": ("snapname", True)},      # destructif : exige le niveau full (l'approbation du plan vaut confirmation)
    "snapshot_delete": {"name": ("snapname", True)},
    "start": {}, "shutdown": {}, "pause": {}, "resume": {}, "save_state": {},
    "poweroff": {"force": ("true", True)},
    "wait_state": {"state": ("state", True), "timeout_s": ("int:1:900", False)},
    "verify_state": {"state": ("state", True)},
    "guest_check": {},
    "sleep": {"seconds": ("int:1:300", True)},
}
COMMON = {"allow_unverified"}


def _bad(detail: str):
    raise VmloomError("plan_invalid", detail=detail)


def validate_steps(steps) -> list[dict]:
    if not isinstance(steps, list) or not steps:
        _bad("steps must be a non-empty list")
    if len(steps) > MAX_STEPS:
        _bad(f"at most {MAX_STEPS} steps")
    out = []
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict) or st.get("op") not in SPEC:
            _bad(f"step {i}: op must be one of {sorted(SPEC)}")
        spec, op = SPEC[st["op"]], st["op"]
        extra = set(st) - {"op"} - set(spec) - COMMON
        if extra:
            _bad(f"step {i} ({op}): unknown field(s) {sorted(extra)}")
        norm: dict = {"op": op}
        for arg, (typ, required) in spec.items():
            if arg not in st:
                if required:
                    _bad(f"step {i} ({op}): '{arg}' is required")
                continue
            v = st[arg]
            if typ == "snapname" and not (isinstance(v, str) and SNAPSHOT_NAME.match(v)):
                _bad(f"step {i}: invalid snapshot name")
            elif typ == "state" and v not in STATES:
                _bad(f"step {i}: state must be one of {sorted(STATES)}")
            elif typ == "true" and v is not True:
                _bad(f"step {i} ({op}): '{arg}' must be true (explicit confirmation of an abrupt action)")
            elif typ.startswith("int"):
                _, lo, hi = typ.split(":")
                if not (isinstance(v, int) and not isinstance(v, bool) and int(lo) <= v <= int(hi)):
                    _bad(f"step {i}: '{arg}' must be an integer between {lo} and {hi}")
            norm[arg] = v
        if "allow_unverified" in st:
            norm["allow_unverified"] = bool(st["allow_unverified"])
        out.append(norm)
    return out


def plan_hash(vm: str, provider: str, title: str, steps: list[dict], on_failure: str) -> str:
    core = {"vm": vm, "provider": provider, "title": title, "steps": steps, "on_failure": on_failure}
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class Store:
    def __init__(self, base: Path | None):
        if base is None:
            raise VmloomError("plan_no_dir")
        self.plans, self.jobs = base / "plans", base / "jobs"

    @staticmethod
    def _safe(pattern, ident: str) -> str:
        if not pattern.match(ident or ""):
            raise VmloomError("plan_bad_id", ident=str(ident)[:40])
        return ident

    def save_plan(self, plan: dict) -> None:
        self.plans.mkdir(parents=True, exist_ok=True)
        (self.plans / f"{plan['id']}.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")

    def load_plan(self, pid: str) -> dict:
        p = self.plans / f"{self._safe(PLAN_ID, pid)}.json"
        if not p.exists():
            raise VmloomError("plan_unknown", ident=pid)
        return json.loads(p.read_text(encoding="utf-8"))

    def list_plans(self) -> list[dict]:
        if not self.plans.exists():
            return []
        out = []
        for f in sorted(self.plans.glob("p-*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:50]:
            try:
                p = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": p["id"], "title": p["title"], "vm": p["vm"], "provider": p["provider"],
                            "status": p["status"], "approved": bool(p.get("approved")), "steps": len(p["steps"])})
            except (OSError, ValueError, KeyError):
                continue
        return out

    def save_job(self, job: dict) -> None:
        self.jobs.mkdir(parents=True, exist_ok=True)
        (self.jobs / f"{job['id']}.json").write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding="utf-8")

    def load_job(self, jid: str) -> dict:
        p = self.jobs / f"{self._safe(JOB_ID, jid)}.json"
        if not p.exists():
            raise VmloomError("job_unknown", ident=jid)
        return json.loads(p.read_text(encoding="utf-8"))


def new_plan(vm: str, provider: str, title: str, steps: list[dict], ttl_s: int, on_failure: str) -> dict:
    if on_failure not in ("stop", "restore_power"):
        _bad("on_failure must be 'stop' or 'restore_power'")
    if not (isinstance(title, str) and 1 <= len(title.strip()) <= 120):
        _bad("title: 1 to 120 characters")
    if not (isinstance(ttl_s, int) and 60 <= ttl_s <= 86400):
        _bad("ttl_s must be between 60 and 86400")
    return {"id": "p-" + uuid.uuid4().hex[:12], "vm": vm, "provider": provider, "title": title.strip(), "steps": steps,
            "on_failure": on_failure, "ttl_s": ttl_s, "created": time.time(), "status": "pending", "approved": None,
            "hash": plan_hash(vm, provider, title.strip(), steps, on_failure), "runs": []}


def applicable(plan: dict, now: float | None = None) -> None:
    """Lève VmloomError si le plan ne peut pas être appliqué maintenant."""
    now = now or time.time()
    if plan.get("status") != "pending":
        raise VmloomError("plan_not_pending", status=plan.get("status"))
    appr = plan.get("approved")
    if not appr:
        raise VmloomError("plan_not_approved", ident=plan["id"])
    if plan_hash(plan["vm"], plan["provider"], plan["title"], plan["steps"], plan["on_failure"]) != appr.get("hash") \
            or plan["hash"] != appr.get("hash"):
        raise VmloomError("plan_tampered", ident=plan["id"])
    if now > appr["at"] + plan["ttl_s"]:
        raise VmloomError("plan_expired", ident=plan["id"])


def approve(store: Store, pid: str, by: str = "human-tty") -> dict:
    """Approbation (appelée UNIQUEMENT par la CLI interactive ; il n'existe aucun outil MCP pour approuver)."""
    plan = store.load_plan(pid)
    if plan.get("status") != "pending":
        raise VmloomError("plan_not_pending", status=plan.get("status"))
    if plan_hash(plan["vm"], plan["provider"], plan["title"], plan["steps"], plan["on_failure"]) != plan["hash"]:
        raise VmloomError("plan_tampered", ident=pid)
    plan["approved"] = {"at": time.time(), "hash": plan["hash"], "by": by}
    store.save_plan(plan)
    return plan
