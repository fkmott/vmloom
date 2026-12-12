"""Vérification d'intégrité du kit USB : détecte une copie incomplète ou abîmée (clé retirée trop tôt, fichiers manquants)."""
from __future__ import annotations
import hashlib, json
from pathlib import Path

MANIFEST = "kit-manifest.json"
SKIP_DIRS = ("data", "rapports")


def build_manifest(root: Path) -> dict:
    files = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if not p.is_file() or rel == MANIFEST or rel.split("/")[0] in SKIP_DIRS:
            continue
        files[rel] = [p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()]
    return {"files": files}


def verify(root: Path, deep: bool = False) -> dict:
    mf = root / MANIFEST
    if not mf.exists():
        return {"ok": False, "reason": "no_manifest", "checked": 0, "missing": [], "bad": []}
    files = json.loads(mf.read_text(encoding="utf-8"))["files"]
    missing, bad = [], []
    for rel, (size, digest) in files.items():
        p = root / rel
        if not p.is_file():
            missing.append(rel)
        elif p.stat().st_size != size:
            bad.append(rel)
        elif deep and hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            bad.append(rel)
    return {"ok": not missing and not bad, "reason": None, "checked": len(files), "missing": missing[:20],
            "bad": bad[:20], "n_missing": len(missing), "n_bad": len(bad)}
