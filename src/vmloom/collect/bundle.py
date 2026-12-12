"""Format de dossier v1 d'une collecte (écrit par tout collecteur, lu par `vmloom import`).

  vmloom-collect-AAAAMMJJ-HHMMSS/
    manifest.ini   lignes  clé=valeur   (schema=1, collector=sh|ps1|bat|python, dates, OS, outils trouvés, ...)
    index.tsv      une ligne par commande :  seq <TAB> probe <TAB> param <TAB> code_retour <TAB> durée_ms [<TAB> phase]
                   (la 6e colonne n'existe que pour un scénario : étape pendant laquelle la commande a été lancée)
    out/0001.out   sortie standard de la commande n°1      out/0001.err   sa sortie d'erreur

Volontairement SANS JSON : un script cmd/sh doit pouvoir l'écrire. Les noms de fichiers viennent du numéro de ligne,
jamais d'un texte lu dans le dossier (pas de traversée de chemin). Taille et nombre de fichiers sont bornés à la lecture.
"""
from __future__ import annotations
import codecs, re
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import VmloomError
from .catalog import BY_ID, SCHEMA

MAX_FILE = 4_000_000
MAX_RECORDS = 5000


@dataclass
class Record:
    seq: int
    probe: str
    param: str
    rc: int
    ms: int
    stdout: str
    stderr: str
    phase: str = ""            # scénario : étape pendant laquelle la commande a été lancée (vide = collecte normale)


@dataclass
class Bundle:
    manifest: dict[str, str]
    records: list[Record] = field(default_factory=list)

    def get(self, probe: str, param: str | None = None) -> Record | None:
        for r in self.records:
            if r.probe == probe and (param is None or r.param == param):
                return r
        return None

    def all(self, probe: str) -> list[Record]:
        return [r for r in self.records if r.probe == probe]

    def hypervisors(self) -> list[str]:
        """Hyperviseurs pour lesquels au moins une commande a été exécutée avec succès."""
        found = []
        for r in self.records:
            p = BY_ID.get(r.probe)
            if p and p.kind in ("cmd", "ps") and r.rc == 0 and not r.phase and p.hypervisor not in found:
                found.append(p.hypervisor)
        return found


def decode_bytes(raw: bytes) -> str:
    """UTF-8, UTF-8 avec BOM ou UTF-16 (PowerShell 5 écrit parfois en UTF-16) ; fins de ligne normalisées."""
    raw = raw[:MAX_FILE]
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        text = raw.decode("utf-16", "replace")
    else:
        text = raw.decode("utf-8-sig", "replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_manifest(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.replace("\r\n", "\n").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def read_folder(path: Path) -> Bundle:
    path = Path(path)
    mf, idx = path / "manifest.ini", path / "index.tsv"
    if not mf.is_file() or not idx.is_file():
        raise VmloomError("bundle_invalid", detail="manifest.ini or index.tsv missing")
    manifest = parse_manifest(decode_bytes(mf.read_bytes()))
    if manifest.get("schema") != str(SCHEMA):
        raise VmloomError("bundle_schema", found=manifest.get("schema", "?"), expected=SCHEMA)
    records: list[Record] = []
    for line in decode_bytes(idx.read_bytes()).splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 5 or not parts[0].isdigit():
            raise VmloomError("bundle_invalid", detail=f"bad index line: {line[:80]!r}")
        if len(records) >= MAX_RECORDS:
            raise VmloomError("bundle_invalid", detail="too many records")
        seq = int(parts[0])
        probe, param = parts[1], parts[2]
        if probe not in BY_ID:
            continue                                         # sonde inconnue (collecteur plus récent) : ignorée, pas fatale
        rc = int(parts[3]) if parts[3].lstrip("-").isdigit() else -1
        ms = int(parts[4]) if parts[4].isdigit() else 0

        def rd(ext: str) -> str:
            f = path / "out" / f"{seq:04d}.{ext}"
            return decode_bytes(f.read_bytes()).strip() if f.is_file() else ""
        phase = re.sub(r"[^A-Za-z0-9_.-]", "", parts[5])[:40] if len(parts) > 5 else ""
        records.append(Record(seq, probe, param, rc, ms, rd("out"), rd("err"), phase))
    return Bundle(manifest, records)


def write_folder(path: Path, manifest: dict[str, str], records: list[Record]) -> None:
    (path / "out").mkdir(parents=True, exist_ok=True)
    lines = []
    for r in records:
        (path / "out" / f"{r.seq:04d}.out").write_text(r.stdout, encoding="utf-8", newline="\n")
        (path / "out" / f"{r.seq:04d}.err").write_text(r.stderr, encoding="utf-8", newline="\n")
        lines.append(f"{r.seq:04d}\t{r.probe}\t{r.param}\t{r.rc}\t{r.ms}" + (f"\t{r.phase}" if r.phase else ""))
    (path / "index.tsv").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")
    (path / "manifest.ini").write_text("".join(f"{k}={v}\n" for k, v in manifest.items()), encoding="utf-8", newline="\n")
