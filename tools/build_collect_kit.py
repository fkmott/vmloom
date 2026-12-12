"""Construit le kit de collecte unifié (scripts seulement, aucun binaire) : Windows + Linux/macOS dans un seul dossier.

Usage : python tools/build_collect_kit.py [--out DIR] [--zip]
Contenu : collect.bat / collect-basic.bat / collect.ps1 (Windows), collect.sh (Linux/macOS),
LISEZMOI.txt / README.txt, SHA256SUMS. Rien à installer sur le PC cible.
"""
from __future__ import annotations
import argparse, hashlib, shutil, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from vmloom.collect.scripts import write_scripts  # noqa: E402

FR = """KIT DE COLLECTE vmloom
======================
LE PLUS SIMPLE (tout en une fois) : double-clic sur tout.bat (Windows, en administrateur si Hyper-V) ou `sudo sh tout.sh` (Linux).
Il fait la collecte en lecture seule PUIS le scénario (une seule confirmation : taper SCENARIO), sur tous les hyperviseurs trouvés.
Ensuite, sur le PC de vmloom, UNE commande pour tout importer et obtenir UN SEUL zip à m'envoyer :
    python -m vmloom import "<chemin>\\collectes"        (Linux : python -m vmloom import <chemin>/collectes)

Détail des scripts séparés. collect.* : lecture seule. Ce kit LIT l'état de vos machines virtuelles (VirtualBox, VMware, libvirt). Il ne modifie, ne démarre et n'arrête rien.
À n'utiliser que sur un PC dont le propriétaire est d'accord.

WINDOWS : double-clic sur collect.bat (ou clic droit > Exécuter avec PowerShell sur collect.ps1).
LINUX / macOS : dans un terminal, `sh collect.sh` (avec sudo si libvirt système : `sudo sh collect.sh`).

Résultat : un dossier « collecte-... » à côté du script. Il est PRIVÉ (noms réels). Rapportez-le sur la clé,
puis, sur le PC de vmloom : vmloom import <dossier>  ->  rapport anonymisé à partager.
Aucun programme non signé n'est lancé : seuls le shell du système et les outils des éditeurs sont utilisés.
Intégrité : comparer avec SHA256SUMS.

SCÉNARIO (optionnel, pour capturer TOUS les états de VM) : scenario.bat (Windows) ou `sh scenario.sh` (Linux/macOS).
Il crée UNE VM jetable « vmloom-scn-... » (sans disque, quelques Mo), la démarre, la met en pause, la sauvegarde,
prend des snapshots, puis la SUPPRIME. Il ne touche à aucune VM existante et demande de taper SCENARIO.
Windows : lancer en administrateur pour inclure Hyper-V. Durée : 2 à 5 minutes par hyperviseur.
"""
EN = """vmloom COLLECTION KIT
=====================
EASIEST (everything at once): double-click tout.bat (Windows, as administrator for Hyper-V) or `sudo sh tout.sh` (Linux).
It runs the read-only collection THEN the scenario (one confirmation: type SCENARIO) on every hypervisor found.
Then, on the vmloom PC, ONE command imports everything and gives ONE zip to send:
    python -m vmloom import "<path>\\collectes"        (Linux: python -m vmloom import <path>/collectes)

Separate scripts detail. collect.* is read-only. This kit READS the state of your virtual machines (VirtualBox, VMware, libvirt). It never changes, starts or stops anything.
Use it only on a PC whose owner agreed.

WINDOWS: double-click collect.bat (or right-click > Run with PowerShell on collect.ps1).
LINUX / macOS: in a terminal, `sh collect.sh` (`sudo sh collect.sh` for system libvirt).

Result: a "collecte-..." folder next to the script. It is PRIVATE (real names). Bring it back on the key, then on the
vmloom PC: vmloom import <folder>  ->  anonymised report you can share.
No unsigned program is run: only the OS shell and the vendors' own tools are used.
Integrity: compare with SHA256SUMS.

SCENARIO (optional, captures EVERY VM state): scenario.bat (Windows) or `sh scenario.sh` (Linux/macOS).
It creates ONE throwaway VM "vmloom-scn-..." (no disk, a few MB), starts it, pauses it, saves it, takes snapshots,
then DELETES it. It never touches an existing VM and asks you to type SCENARIO.
Windows: run as administrator to include Hyper-V. Duration: 2 to 5 minutes per hypervisor.
"""


def build(out: Path) -> list[Path]:
    if out.exists():
        shutil.rmtree(out)
    files = write_scripts(out)
    (out / "LISEZMOI.txt").write_text(FR.replace("\n", "\r\n"), encoding="utf-8")
    (out / "README.txt").write_text(EN.replace("\n", "\r\n"), encoding="utf-8")
    items = sorted(p for p in out.iterdir() if p.is_file())
    sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in items)
    (out / "SHA256SUMS").write_text(sums, encoding="ascii")
    return sorted(p for p in out.iterdir() if p.is_file())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="vmloom-collect-kit")
    ap.add_argument("--zip", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    files = build(out)
    if a.zip:
        z = out.with_suffix(".zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, f"{out.name}/{f.name}")
        print(z)
    for f in files:
        print(f)


if __name__ == "__main__":
    main()
