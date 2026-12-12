"""Construit les kits USB de vérification (Windows x64 et Linux x86_64) : Python portable + vmloom + lanceurs.

Pour le créateur, sur sa clé ou un PC prêté. Rien n'est installé sur le PC cible. Réseau nécessaire UNIQUEMENT pour construire.
Usage : python tools/build_kit.py [--out DIR] [--cache DIR] [--only windows|linux] [--no-slim]

Ce que fait ce constructeur (leçons du kit a3) :
- fermeture des dépendances SELON LA CIBLE : pip évalue les marqueurs (colorama, pywin32...) sur la machine de build ;
  on les évalue pour Windows/Linux et on installe ce qui manque (sinon : « No module named 'colorama' »).
- allègement : retire tests/docs/outils inutiles de Python, essaie de retirer des dépendances non utilisées
  (validé par un vrai test de fumée sur le kit Linux), précompile les .pyc en mode « hash » (insensible aux dates).
- manifeste d'intégrité (kit-manifest.json) : le lanceur détecte une copie incomplète.
"""
from __future__ import annotations
import argparse, glob, json, os, re, shutil, subprocess, sys, tarfile, tempfile, urllib.parse, urllib.request, zipfile
from email.parser import Parser
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from vmloom.kit import MANIFEST, build_manifest  # noqa: E402

PBS_TAG, PBS_PY = "20261124", "3.12.16"
PBS = "https://github.com/astral-sh/python-build-standalone/releases/download"
TARGETS = {
    "linux": {"triple": "x86_64-unknown-linux-gnu",
              "pip": ["--platform", "manylinux2014_x86_64", "--platform", "manylinux_2_28_x86_64", "--platform", "manylinux_2_17_x86_64"],
              "marker": {"sys_platform": "linux", "platform_system": "Linux", "os_name": "posix", "platform_machine": "x86_64"}},
    "windows": {"triple": "x86_64-pc-windows-msvc", "pip": ["--platform", "win_amd64"],
                "marker": {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt", "platform_machine": "AMD64"}},
}
COMMON_MARKER = {"python_version": "3.12", "python_full_version": "3.12.16", "implementation_name": "cpython",
                 "platform_python_implementation": "CPython", "implementation_version": "3.12.16", "platform_release": "", "extra": ""}

# sous-dossiers de Python jamais utiles à vmloom
PY_REMOVE = ["Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/lib2to3", "Lib/ensurepip", "Lib/venv",
             "Lib/pydoc_data", "Lib/site-packages", "include", "libs", "Scripts", "tcl", "share", "lib/tcl8.6", "lib/tk8.6",
             "lib/itcl4.2.4", "lib/tdbc1.1.5", "lib/thread2.8.8", "lib/python3.12/test", "lib/python3.12/idlelib",
             "lib/python3.12/tkinter", "lib/python3.12/turtledemo", "lib/python3.12/lib2to3", "lib/python3.12/ensurepip",
             "lib/python3.12/venv", "lib/python3.12/pydoc_data", "lib/python3.12/site-packages", "lib/python3.12/config-3.12-x86_64-linux-gnu"]
PY_REMOVE_GLOBS = ["DLLs/_tkinter.pyd", "DLLs/tcl*.dll", "DLLs/tk*.dll", "DLLs/*.lib", "*.pdb", "DLLs/*.pdb",
                   "lib/libtcl*", "lib/libtk*", "lib/python3.12/lib-dynload/_tkinter*", "bin/idle*", "bin/pydoc*", "bin/2to3*", "bin/pip*", "bin/python3-config"]
# dépendances candidates à l'allègement : retirées seulement si le test de fumée passe encore
SLIM_CANDIDATES = ["pydantic_monty", "cryptography", "cffi", "pycparser", "authlib", "beartype", "dns", "email_validator", "watchfiles",
                   "websockets", "uvicorn", "sse_starlette", "pyperclip", "dotenv", "openapi_pydantic", "docket"]

README_WIN = """\
KIT DE VERIFICATION VMLOOM - Windows (version {version})
========================================================

POUR QUI : le createur de vmloom. A quoi ca sert : verifier que vmloom fonctionne avec les VRAIES machines virtuelles
de ce PC (VirtualBox, VMware, Hyper-V...). Rapports enregistres SUR LA CLE, dans "rapports". Rien n'est installe sur le PC.

COPIER LE KIT SANS PROBLEME
  1. Copiez le dossier ENTIER sur la cle (ou dezippez-le directement sur la cle) et attendez la fin.
  2. EJECTEZ la cle (clic droit > Ejecter) avant de la retirer. Si Windows propose "Analyser et reparer", acceptez.
  3. Le lanceur verifie l'integrite du kit a chaque demarrage et vous previent s'il manque des fichiers.

LANCER : double-cliquez sur  LANCER.bat

LES CHOIX DU MENU
  1) Lecture seule : inventaire, infos, sante, simulations. Ne modifie RIEN. Commencez par la.
  2) Essai guide sur MA VM : vous choisissez UNE de vos VM (eteinte). Le kit prend d'abord un snapshot de securite,
     puis teste demarrage / pause / reprise / arret, et la laisse eteinte. Vous tapez le nom de la VM pour confirmer.
     Rien n'est supprime. (Plus besoin d'une VM speciale.)
  3) Sante de mes VM : fichiers manquants, VM disparues, disque plein, verrous...
  4) Guide : les commandes utiles, dans l'ordre.
  5) Diagnostic : ce que vmloom detecte sur ce PC.
  6) Terminal vmloom : tapez par exemple  vmloom lister   vmloom sante   vmloom guide
  7) Configuration (Bloc-notes) : par ex. providers > vmware > vm_dirs si vos VM VMware sont ailleurs.

CE QU'IL FAUT ENVOYER / GARDER
  - Rapports : dossier  rapports\\valider-AAAAMMJJ-HHMMSS\\a-envoyer  (noms, chemins, identifiants masques).
  - Le dossier  prive  relie les alias a vos vrais noms : ne l'envoyez pas.

SI QUELQUE CHOSE NE MARCHE PAS
  - "Une strategie de controle d'application a bloque ce fichier" : le PC refuse des programmes lances depuis une cle.
    Copiez le dossier du kit sur le Bureau. Le Code Mode bascule seul sur son interpreteur integre.
  - Le menu signale un kit incomplet : recopiez-le en entier et ejectez la cle proprement.
  - VMware ne liste rien : les VM non demarrees sont cherchees dans Documents\\Virtual Machines (option 7 pour changer).

LIMITES : Hyper-V, Proxmox et libvirt sont experimentaux (ecrits d'apres leur documentation) ; VirtualBox est valide ;
VMware est valide en lecture, pas encore pour les actions.
"""
README_LIN = (README_WIN.replace("Windows (version", "Linux x86_64 (version").replace("double-cliquez sur  LANCER.bat", "lancez :  bash lancer.sh")
              .replace("rapports\\\\valider", "rapports/valider").replace("Documents\\\\Virtual Machines", "~/vmware ou ~/Virtual Machines")
              .replace("(Bloc-notes)", "(editeur)").replace("VirtualBox, VMware, Hyper-V...", "VirtualBox, VMware, libvirt/QEMU...")
              .replace('"Une strategie de controle d\'application a bloque ce fichier" : le PC refuse des programmes lances depuis une cle.\n    Copiez le dossier du kit sur le Bureau.',
                       '"Permission denied" : la cle est montee sans droit d\'execution. lancer.sh copie alors Python en dossier temporaire.')
              .replace("EJECTEZ la cle (clic droit > Ejecter)", "DEMONTEZ la cle (umount / ejecter)"))


def sh(cmd, **kw):
    print("  $", " ".join(str(c) for c in cmd)[:140])
    return subprocess.run(cmd, check=True, **kw)


def download(url: str, dest: Path):
    if dest.exists() and dest.stat().st_size > 1_000_000:
        return
    print("  telechargement", dest.name)
    urllib.request.urlretrieve(url, dest)


def version() -> str:
    return re.search(r'__version__ = "([^"]+)"', (ROOT / "src/vmloom/__init__.py").read_text()).group(1)


def count(p: Path) -> int:
    return sum(1 for x in p.rglob("*") if x.is_file())


def size_mb(p: Path) -> float:
    return sum(x.stat().st_size for x in p.rglob("*") if x.is_file()) / 1e6


# ---- fermeture des dépendances selon la cible -----------------------------------------------------------------
def missing_requirements(libs: Path, marker_env: dict) -> dict[str, list[str]]:
    metas = {}
    for d in libs.glob("*.dist-info"):
        md = Parser().parsestr((d / "METADATA").read_text(encoding="utf-8", errors="replace"))
        metas[canonicalize_name(md["Name"])] = md
    missing: dict[str, list[str]] = {}
    for name, md in metas.items():
        for r in md.get_all("Requires-Dist") or []:
            req = Requirement(r)
            if req.marker is not None and not req.marker.evaluate({**COMMON_MARKER, **marker_env}):
                continue
            if canonicalize_name(req.name) not in metas:
                missing.setdefault(str(req.name), []).append(name)
    return missing


SITECUSTOMIZE = (
    "# vmloom kit : PYTHONPATH ne traite pas les fichiers .pth ; pywin32 (Windows) en a besoin pour ses DLL et ses dossiers.\n"
    "import os, site\n"
    "site.addsitedir(os.path.dirname(os.path.abspath(__file__)))\n")


def install_libs(kit: Path, spec: dict, wheel: Path):
    base = ["--quiet", "--target", str(kit / "libs"), "--only-binary=:all:", "--python-version", "3.12",
            "--implementation", "cp", "--abi", "cp312", "--no-compile", *spec["pip"]]
    sh([sys.executable, "-m", "pip", "install", *base, str(wheel)])
    for _ in range(6):
        miss = missing_requirements(kit / "libs", spec["marker"])
        if not miss:
            return
        print("  dependances propres a la cible, absentes :", ", ".join(sorted(miss)))
        sh([sys.executable, "-m", "pip", "install", *base, *sorted(miss)])
    raise SystemExit("fermeture des dependances impossible : " + str(missing_requirements(kit / "libs", spec["marker"])))


# ---- allègement ------------------------------------------------------------------------------------------------------
def prune_python(py: Path):
    for rel in PY_REMOVE:
        shutil.rmtree(py / rel, ignore_errors=True)
    for g in PY_REMOVE_GLOBS:
        for f in glob.glob(str(py / g)):
            (shutil.rmtree if os.path.isdir(f) else os.remove)(f)
    for d in py.rglob("tests"):
        if d.is_dir() and "site-packages" not in d.parts:
            shutil.rmtree(d, ignore_errors=True)
    for d in list(py.rglob("__pycache__")):
        shutil.rmtree(d, ignore_errors=True)


def prune_libs(libs: Path, keep_monty: bool = False):
    for d in list(libs.rglob("*")):
        if d.is_dir() and d.name in ("tests", "test", "__pycache__", "docs", "examples") and d.parent != libs.parent:
            shutil.rmtree(d, ignore_errors=True)
    for f in list(libs.rglob("*.pyi")) + list(libs.rglob("py.typed")):
        f.unlink(missing_ok=True)
    for di in libs.glob("*.dist-info"):
        for junk in ("RECORD", "INSTALLER", "direct_url.json", "REQUESTED"):
            (di / junk).unlink(missing_ok=True)
        for lic in list(di.glob("LICENSE*")) + list(di.glob("licenses")) + list(di.glob("AUTHORS*")):
            (shutil.rmtree if lic.is_dir() else os.remove)(lic)
    if not keep_monty:
        for d in libs.glob("pydantic_monty*.dist-info"):
            shutil.rmtree(d, ignore_errors=True)
    b = libs / "bin"
    if b.is_dir():
        for f in b.iterdir():
            if not (keep_monty and f.name.lower().startswith("monty")):
                f.unlink()
        if not any(b.iterdir()):
            b.rmdir()


def precompile(kit: Path):
    """.pyc en mode « hash » : valables quelle que soit la date des fichiers (zip, clé USB), même sans droit d'écriture."""
    for target in (kit / "libs", kit / "python"):
        sh([sys.executable, "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash", str(target)],
           stdout=subprocess.DEVNULL)


def make_sourceless(kit: Path, py: Path) -> bool:
    """Bibliothèques en .pyc seuls (moitié moins de fichiers, démarrage rapide). Annulé si le test de fumée échoue."""
    libs = kit / "libs"
    backup = Path(tempfile.mkdtemp()) / "libs"
    shutil.copytree(libs, backup)
    sh([sys.executable, "-m", "compileall", "-q", "-f", "-b", "-j", "0", "--invalidation-mode", "unchecked-hash", str(libs)],
       stdout=subprocess.DEVNULL)
    for f in libs.rglob("*.py"):
        f.unlink()
    for d in list(libs.rglob("__pycache__")):
        shutil.rmtree(d, ignore_errors=True)
    problems = smoke(kit, py)
    if problems:
        print("  .pyc seuls : le test echoue, on garde les sources :", problems[0][:120])
        shutil.rmtree(libs)
        shutil.move(str(backup), str(libs))
        return False
    shutil.rmtree(backup.parent, ignore_errors=True)
    return True


def smoke(kit: Path, py: Path) -> list[str]:
    (kit / MANIFEST).write_text(json.dumps(build_manifest(kit)), encoding="utf-8")   # le test vérifie aussi l'intégrité
    r = subprocess.run([str(py), str(ROOT / "tools" / "kit_smoke.py"), str(kit)], capture_output=True, text=True, timeout=600)
    return [l for l in r.stdout.splitlines()[1:]] if r.returncode else []


def slim(kit: Path, py: Path, tried_ok: list[str]) -> list[str]:
    """Retire une à une les dépendances candidates ; garde le retrait seulement si le test de fumée passe encore."""
    removed, stash = [], Path(tempfile.mkdtemp())
    for name in SLIM_CANDIDATES:
        targets = [p for p in (kit / "libs").iterdir() if p.name == name or p.name.startswith(name + ".") or p.name.startswith("_" + name)
                   or (p.name.endswith(".dist-info") and canonicalize_name(p.name.split("-")[0]) == canonicalize_name(name))]
        if not targets:
            continue
        for p in targets:
            shutil.move(str(p), str(stash / p.name))
        problems = smoke(kit, py)
        if problems:
            for p in targets:
                shutil.move(str(stash / p.name), str(kit / "libs" / p.name))
            print(f"  garde {name} (le test echoue sans lui)")
        else:
            removed.append(name)
            print(f"  retire {name}")
    shutil.rmtree(stash, ignore_errors=True)
    return removed


def apply_removed(kit: Path, removed: list[str]):
    for name in removed:
        for p in list((kit / "libs").iterdir()):
            if p.name == name or p.name.startswith(name + ".") or p.name.startswith("_" + name) or \
               (p.name.endswith(".dist-info") and canonicalize_name(p.name.split("-")[0]) == canonicalize_name(name)):
                (shutil.rmtree if p.is_dir() else os.remove)(p)


# ---- lanceurs ---------------------------------------------------------------------------------------------------------------
def crlf(t: str) -> bytes:
    return t.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii", "replace")


ENV_CMD = """@echo off
set "KIT=%~dp0"
set "PY=%KIT%python\\python.exe"
set "PYTHONPATH=%KIT%libs"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "VMLOOM_CONFIG=%KIT%data\\config.yaml"
set "VMLOOM_KIT_DIR=%KIT%"
if not defined VMLOOM_LANG set "VMLOOM_LANG=fr"
if exist "%KIT%libs\\bin\\monty.exe" (set "MONTY_BIN=%KIT%libs\\bin\\monty.exe") else (set "VMLOOM_SANDBOX=builtin")
set "PATH=%KIT%;%PATH%"
chcp 65001 >nul
if not exist "%KIT%data\\config.yaml" "%PY%" -m vmloom init --yes --plain --no-test >nul 2>&1
"""
VMLOOM_CMD = '@echo off\ncall "%~dp0env.cmd"\n"%PY%" -m vmloom %*\n'
LANCER_BAT = """@echo off
setlocal
call "%~dp0env.cmd"
if not exist "%PY%" goto nopython
if not exist "%KIT%libs\\vmloom\\" goto nolibs
"%PY%" -m vmloom kit verify
if errorlevel 1 goto incomplet
:menu
cls
echo ==============================================================
echo   vmloom - kit de verification (a5)
echo   Rapports enregistres sur la cle : %KIT%rapports
echo ==============================================================
echo.
echo   1) Verification en LECTURE SEULE (recommande, ne modifie rien)
echo   2) Essai guide sur MA VM (snapshot de securite, rien n'est supprime)
echo   3) Sante de mes VM (problemes, VM disparues)
echo   4) Guide : quelles commandes lancer
echo   5) Diagnostic de ce PC
echo   6) Ouvrir un terminal vmloom
echo   7) Modifier la configuration (Bloc-notes)
echo   8) Quitter
echo.
set /p CHOIX=Votre choix : 
if "%CHOIX%"=="1" goto lecture
if "%CHOIX%"=="2" goto essai
if "%CHOIX%"=="3" goto sante
if "%CHOIX%"=="4" goto guide
if "%CHOIX%"=="5" goto diag
if "%CHOIX%"=="6" goto terminal
if "%CHOIX%"=="7" goto config
if "%CHOIX%"=="8" goto fin
goto menu
:lecture
"%PY%" -m vmloom valider --out "%KIT%rapports"
pause
goto menu
:essai
"%PY%" -m vmloom essai
pause
goto menu
:sante
"%PY%" -m vmloom sante
pause
goto menu
:guide
"%PY%" -m vmloom guide
pause
goto menu
:diag
"%PY%" -m vmloom diagnostic
pause
goto menu
:terminal
echo Tapez par exemple :  vmloom lister   vmloom sante   vmloom guide   (exit pour revenir)
cmd /k
goto menu
:config
notepad "%KIT%data\\config.yaml"
goto menu
:incomplet
echo.
echo ATTENTION : le kit semble incomplet ou abime (voir ci-dessus).
echo Recopiez-le en entier sur la cle, puis EJECTEZ la cle avant de la retirer.
pause
goto menu
:nopython
echo Python portable introuvable dans "%KIT%python". Le kit est incomplet : recopiez-le en entier, puis EJECTEZ la cle.
pause
exit /b 1
:nolibs
echo Les bibliotheques vmloom sont introuvables dans "%KIT%libs". Le kit est incomplet : recopiez-le en entier, puis EJECTEZ la cle.
pause
exit /b 1
:fin
echo.
echo Pensez a EJECTER la cle (clic droit > Ejecter) avant de la retirer.
endlocal
"""
ENV_SH = """#!/usr/bin/env bash
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export KIT
chmod +x "$KIT"/python/bin/* "$KIT"/libs/bin/* 2>/dev/null || true
PY="$KIT/python/bin/python3"
if ! "$PY" -c "pass" 2>/dev/null; then
  echo "Cle montee sans droit d'execution : copie de Python en dossier temporaire..."
  TMPPY="$(mktemp -d)"; cp -r "$KIT/python" "$TMPPY/python"; chmod +x "$TMPPY"/python/bin/* 2>/dev/null || true
  PY="$TMPPY/python/bin/python3"; trap 'rm -rf "$TMPPY"' EXIT
fi
export PY PYTHONPATH="$KIT/libs" PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export VMLOOM_CONFIG="$KIT/data/config.yaml" VMLOOM_KIT_DIR="$KIT" VMLOOM_LANG="${VMLOOM_LANG:-fr}"
if [ -x "$KIT/libs/bin/monty" ]; then export MONTY_BIN="$KIT/libs/bin/monty"; else export VMLOOM_SANDBOX=builtin; fi
[ -f "$KIT/data/config.yaml" ] || "$PY" -m vmloom init --yes --plain --no-test >/dev/null 2>&1
"""
VMLOOM_SH = '#!/usr/bin/env bash\n. "$(dirname "$0")/env.sh"\nexec "$PY" -m vmloom "$@"\n'
LANCER_SH = """#!/usr/bin/env bash
. "$(dirname "$0")/env.sh"
"$PY" -m vmloom kit verify || { echo; echo "ATTENTION : le kit semble incomplet. Recopiez-le en entier, puis demontez la cle proprement."; read -rp "Entree pour continuer" _; }
while true; do
  clear 2>/dev/null
  echo "=============================================================="
  echo "  vmloom - kit de verification (a5)"
  echo "  Rapports enregistres sur la cle : $KIT/rapports"
  echo "=============================================================="
  echo
  echo "  1) Verification en LECTURE SEULE (recommande, ne modifie rien)"
  echo "  2) Essai guide sur MA VM (snapshot de securite, rien n'est supprime)"
  echo "  3) Sante de mes VM (problemes, VM disparues)"
  echo "  4) Guide : quelles commandes lancer"
  echo "  5) Diagnostic de cette machine"
  echo "  6) Ouvrir un terminal vmloom"
  echo "  7) Modifier la configuration"
  echo "  8) Quitter"
  echo
  read -rp "Votre choix : " CHOIX
  case "$CHOIX" in
    1) "$PY" -m vmloom valider --out "$KIT/rapports"; read -rp "Entree pour continuer" _ ;;
    2) "$PY" -m vmloom essai; read -rp "Entree pour continuer" _ ;;
    3) "$PY" -m vmloom sante; read -rp "Entree pour continuer" _ ;;
    4) "$PY" -m vmloom guide; read -rp "Entree pour continuer" _ ;;
    5) "$PY" -m vmloom diagnostic; read -rp "Entree pour continuer" _ ;;
    6) echo "Tapez par exemple : ./vmloom.sh lister   ./vmloom.sh sante   ./vmloom.sh guide"; bash --rcfile <(echo "PS1='vmloom> '; export PATH=\\"$KIT:\\$PATH\\"") -i ;;
    7) ${EDITOR:-nano} "$KIT/data/config.yaml" ;;
    8) echo "Pensez a demonter la cle proprement avant de la retirer."; exit 0 ;;
  esac
done
"""


def build_one(name: str, spec: dict, wheel: Path, out: Path, cache: Path, ver: str, do_slim: bool, removed_hint: list[str],
              with_monty: bool = False, sourceless: bool = True) -> tuple[Path, list[str]]:
    print(f"== kit {name}")
    fname = f"cpython-{PBS_PY}+{PBS_TAG}-{spec['triple']}-install_only_stripped.tar.gz"
    arc = cache / fname
    download(f"{PBS}/{PBS_TAG}/{urllib.parse.quote(fname)}", arc)
    kit = out / f"vmloom-kit-{name}-a5"
    shutil.rmtree(kit, ignore_errors=True)
    kit.mkdir(parents=True)
    with tarfile.open(arc) as t:
        t.extractall(kit)
    prune_python(kit / "python")
    install_libs(kit, spec, wheel)
    prune_libs(kit / "libs", keep_monty=with_monty)
    (kit / "libs" / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
    for d in ("data", "rapports"):
        (kit / d).mkdir()
        (kit / d / "LISEZ-MOI.txt").write_text("Dossier utilise par vmloom. Ne rien y mettre a la main.\n")
    if name == "windows":
        for fn, body in (("env.cmd", ENV_CMD), ("vmloom.cmd", VMLOOM_CMD), ("LANCER.bat", LANCER_BAT)):
            (kit / fn).write_bytes(crlf(body))
        (kit / "LISEZMOI.txt").write_bytes(crlf(README_WIN.format(version=ver)))
    else:
        for fn, body in (("env.sh", ENV_SH), ("vmloom.sh", VMLOOM_SH), ("lancer.sh", LANCER_SH)):
            p = kit / fn
            p.write_text(body, encoding="utf-8", newline="\n")
            p.chmod(0o755)
        (kit / "LISEZMOI.txt").write_text(README_LIN.format(version=ver), encoding="ascii", errors="replace")
    removed: list[str] = []
    if do_slim:
        if name == "linux":                                   # seule cible exécutable ici : c'est elle qui valide l'allègement
            precompile(kit)
            pre = smoke(kit, kit / "python" / "bin" / "python3")
            if pre:
                raise SystemExit("le kit Linux echoue AVANT allegement : " + "; ".join(pre))
            if not with_monty:
                (kit / "libs" / "bin").exists() and shutil.rmtree(kit / "libs" / "bin", ignore_errors=True)
            removed = slim(kit, kit / "python" / "bin" / "python3", [])
            if sourceless:
                print("  .pyc seuls :", "oui" if make_sourceless(kit, kit / "python" / "bin" / "python3") else "non")
        else:
            apply_removed(kit, removed_hint)
            removed = removed_hint
    if name == "windows" and sourceless and do_slim:
        sh([sys.executable, "-m", "compileall", "-q", "-f", "-b", "-j", "0", "--invalidation-mode", "unchecked-hash", str(kit / "libs")],
           stdout=subprocess.DEVNULL)
        for f in (kit / "libs").rglob("*.py"):
            f.unlink()
        for d in list((kit / "libs").rglob("__pycache__")):
            shutil.rmtree(d, ignore_errors=True)
    verify_static(kit, spec, removed)
    precompile(kit) if name == "windows" else sh([sys.executable, "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash", str(kit / "python")], stdout=subprocess.DEVNULL)
    (kit / MANIFEST).write_text(json.dumps(build_manifest(kit)), encoding="utf-8")
    print(f"  -> {count(kit)} fichiers, {size_mb(kit):.0f} Mo (python {count(kit / 'python')} / libs {count(kit / 'libs')})")
    return kit, removed


def verify_static(kit: Path, spec: dict, removed: list[str]) -> None:
    """Contrôles qui ne demandent pas d'exécuter la cible : fermeture des dépendances (hors retraits validés) et fichiers clés."""
    gone = {canonicalize_name(r) for r in removed} | {"pydantic-monty", "pydantic-monty-client", "pydantic-monty-runtime"}
    miss = {k: v for k, v in missing_requirements(kit / "libs", spec["marker"]).items() if canonicalize_name(k) not in gone}
    errors = [f"dependance absente : {k} (requise par {v[:2]})" for k, v in miss.items()]
    libs = kit / "libs"
    must = ["sitecustomize", "vmloom", "fastmcp", "typer", "rich", "yaml", "pydantic_core"]
    if spec["marker"]["sys_platform"] == "win32":
        must += ["colorama", "win32", "pywin32_system32"]
        if not list(libs.glob("pydantic_core/*.pyd")):
            errors.append("pydantic_core : aucun .pyd Windows")
        if list(libs.glob("pydantic_core/*.so")):
            errors.append("pydantic_core : .so Linux dans le kit Windows")
    for m in must:
        if not (libs / m).exists() and not list(libs.glob(m + ".*")):
            errors.append(f"fichier/dossier clef manquant : libs/{m}")
    if errors:
        raise SystemExit("verification statique du kit " + spec["triple"] + " : " + " ; ".join(errors))
    sys.path.insert(0, str(ROOT / "tools"))
    import check_launchers
    problems = check_launchers.check(kit)
    if problems:
        raise SystemExit("lanceurs : " + " ; ".join(problems))
    print("  verification statique + lanceurs : OK")


def pack(kit: Path, name: str) -> Path:
    if name == "windows":
        archive = kit.with_suffix(".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for p in sorted(kit.rglob("*")):
                z.write(p, p.relative_to(kit.parent))
    else:
        archive = kit.parent / (kit.name + ".tar.gz")
        with tarfile.open(archive, "w:gz", compresslevel=9) as t:
            t.add(kit, arcname=kit.name)
    return archive


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "dist-kit")
    ap.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "vmloom-kit-cache")
    ap.add_argument("--only", choices=list(TARGETS))
    ap.add_argument("--no-slim", action="store_true")
    ap.add_argument("--with-monty", action="store_true", help="embarquer le bac a sable Monty (+45 Mo) ; par defaut interpreteur integre")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    a.cache.mkdir(parents=True, exist_ok=True)
    ver = version()
    with tempfile.TemporaryDirectory() as tmp:
        dist = Path(tmp) / "dist"
        sh([sys.executable, "-m", "build", "--wheel", "--outdir", str(dist), str(ROOT)], stdout=subprocess.DEVNULL)
        wheel = next(dist.glob("vmloom-*.whl"))
        removed: list[str] = []
        for name in ("linux", "windows"):                     # Linux d'abord : il valide l'allègement appliqué ensuite à Windows
            if a.only and name != a.only and not (name == "linux" and not a.no_slim and a.only == "windows"):
                continue
            kit, removed = build_one(name, TARGETS[name], wheel, a.out, a.cache, ver, not a.no_slim, removed, a.with_monty)
            if not a.only or a.only == name:
                arc = pack(kit, name)
                print(f"-> {arc}  ({arc.stat().st_size / 1e6:.0f} Mo)")
        print("dependances retirees (validees par le test de fumee Linux) :", ", ".join(removed) or "aucune")


if __name__ == "__main__":
    main()
