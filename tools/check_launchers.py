"""Contrôle statique des lanceurs d'un kit : chaque chemin cité existe, chaque commande vmloom lancée existe.
(Les .bat ne peuvent pas être exécutés sur la machine de build : ce contrôle remplace l'essai.)"""
from __future__ import annotations
import re
from pathlib import Path

RUNTIME_OK = {"data/config.yaml", "libs/bin/monty.exe", "libs/bin/monty", "rapports"}   # créés à l'usage / optionnels


def referenced_paths(kit: Path) -> list[tuple[str, str]]:
    out = []
    for name in ("LANCER.bat", "env.cmd", "vmloom.cmd"):
        f = kit / name
        if f.exists():
            for m in re.finditer(r'%KIT%([^"%\r\n ]+)', f.read_text(encoding="ascii", errors="replace")):
                out.append((name, m.group(1).replace("\\", "/").rstrip("/")))
    for name in ("lancer.sh", "env.sh", "vmloom.sh"):
        f = kit / name
        if f.exists():
            for m in re.finditer(r'\$KIT/([^"\s$;)]+)', f.read_text(encoding="utf-8", errors="replace")):
                out.append((name, m.group(1).rstrip("/")))
    return out


def vmloom_commands(kit: Path) -> list[list[str]]:
    cmds = []
    for name in ("LANCER.bat", "lancer.sh", "env.cmd", "env.sh"):
        f = kit / name
        if not f.exists():
            continue
        for m in re.finditer(r'-m vmloom ([^\r\n]*)', f.read_text(encoding="utf-8", errors="replace")):
            toks = []
            for tok in m.group(1).split():
                stop = tok.endswith(";")
                tok = tok.rstrip(";")
                if tok.startswith(("-", '"', ">", "|", ";", "2>")) or tok in ("||", "&&"):
                    break
                toks.append(tok)
                if stop:
                    break
            if toks:
                cmds.append(toks)
    return cmds


def check(kit: Path) -> list[str]:
    errors = []
    for src, rel in referenced_paths(kit):
        if rel in RUNTIME_OK or any(rel.startswith(x) for x in ("data/", "rapports")):
            continue
        if not re.match(r"[A-Za-z0-9_]", rel):
            continue                                  # ex. « %KIT%;%PATH% » : ce n'est pas un chemin
        if not (kit / rel).exists():                  # exact : « if exist x.py » échoue même si x.pyc existe
            errors.append(f"{src} cite '{rel}' mais ce chemin n'existe pas dans le kit")
    f = kit / "LANCER.bat"
    if f.exists():                                    # étiquettes du .bat : chaque « goto » doit avoir son « :étiquette »
        txt = f.read_text(encoding="ascii", errors="replace")
        labels = {m.group(1).lower() for m in re.finditer(r"^:([A-Za-z0-9_]+)\s*$", txt, re.M)}
        for m in re.finditer(r"goto\s+([A-Za-z0-9_:]+)", txt, re.I):
            tgt = m.group(1).lstrip(":").lower()
            if tgt != "eof" and tgt not in labels:
                errors.append(f"LANCER.bat : goto {tgt} sans etiquette")
        if b"\n" in f.read_bytes() and b"\r\n" not in f.read_bytes():
            errors.append("LANCER.bat : fins de ligne LF au lieu de CRLF")
        if re.search(r"[^\x00-\x7f]", txt):
            errors.append("LANCER.bat : caracteres non ASCII")
    from typer.testing import CliRunner
    from vmloom.cli import app
    seen = set()
    for toks in vmloom_commands(kit):
        key = tuple(toks)
        if key in seen:
            continue
        seen.add(key)
        r = CliRunner().invoke(app, [*toks, "--help"])
        if r.exit_code != 0:
            errors.append(f"commande lancée par un lanceur introuvable : vmloom {' '.join(toks)}")
    return errors


if __name__ == "__main__":
    import sys
    errs = check(Path(sys.argv[1]))
    print("LANCEURS", "FAIL" if errs else "OK")
    for e in errs:
        print("  -", e)
    sys.exit(1 if errs else 0)
