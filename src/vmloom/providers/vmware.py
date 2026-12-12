"""Provider VMware (vmrun) : Workstation, Player, Fusion.

Écrit d'après la documentation de vmrun, NON VALIDÉ sur du matériel réel (validated = False).
Limites connues, déclarées honnêtement :
- `vmrun list` ne montre que les VM en marche : les autres sont découvertes en cherchant des
  fichiers .vmx dans `vm_dirs` (configurable).
- L'état « en pause » n'est pas détectable ; « sauvegardée » = présence d'un fichier .vmss.
- Seuls les chemins .vmx DÉCOUVERTS sont passés à vmrun (jamais un chemin fourni par l'appelant).
"""
from __future__ import annotations
import os, re, shutil, sys, time
from pathlib import Path

from ..errors import AmbiguousError, ExecError, NotFoundError, StateError
from ..executor import Command, Executor
from ..models import VM

_KV = re.compile(r'^\s*([\w.:\-]+)\s*=\s*"(.*)"\s*$')


def find_vmrun(configured: str | None = None) -> str:
    if configured:
        return configured
    env = os.environ.get("VMRUN")
    if env:
        return env
    found = shutil.which("vmrun") or shutil.which("vmrun.exe")
    if found:
        return found
    known = [
        r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe",
        r"C:\Program Files\VMware\VMware Workstation\vmrun.exe",
        r"C:\Program Files (x86)\VMware\VMware Player\vmrun.exe",
        "/usr/bin/vmrun",
        "/Applications/VMware Fusion.app/Contents/Public/vmrun",
    ]
    for k in known:
        if os.path.exists(k):
            return k
    return "vmrun"


def default_vm_dirs() -> list[Path]:
    home = Path.home()
    if os.name == "nt":
        return [home / "Documents" / "Virtual Machines"]
    if sys.platform == "darwin":
        return [home / "Virtual Machines.localized", home / "Documents" / "Virtual Machines.localized"]
    return [home / "vmware", home / "Virtual Machines"]


def _has_suspend_state(path: Path) -> bool:
    """VM suspendue = un fichier .vmss existe (nom exact, ou tout .vmss du dossier qui commence par le nom du .vmx)."""
    try:
        if path.with_suffix(".vmss").exists():
            return True
        return any(p.name.lower().startswith(path.stem.lower()) for p in path.parent.glob("*.vmss"))
    except OSError:
        return False


def parse_vmx(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _KV.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def parse_running(output: str) -> set[str]:
    paths = set()
    for line in output.replace("\r\n", "\n").splitlines():
        line = line.strip()
        if line and not line.lower().startswith("total running vms"):
            paths.add(norm(line))
    return paths


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def _get(d: dict[str, str], key: str) -> str | None:
    if key in d:
        return d[key]
    low = key.lower()
    for k, v in d.items():
        if k.lower() == low:
            return v
    return None


class VMwareProvider:
    name = "vmware"
    validated = False
    observes_paused = False      # vmrun ne dit pas si une VM est en pause
    capabilities = frozenset({"list", "info", "power", "pause", "save_state",
                              "snapshot.list", "snapshot.take", "snapshot.restore", "snapshot.delete", "guest.ip"})

    def __init__(self, executor: Executor, options: dict | None = None):
        o = options or {}
        self.ex = executor
        self.type = o.get("type", "ws")  # ws | player | fusion
        self.bin = find_vmrun(o.get("vmrun"))
        dirs = o.get("vm_dirs") or default_vm_dirs()
        self.vm_dirs = [Path(d).expanduser() for d in dirs]
        self._cache: tuple[float, dict, set] | None = None      # catalogue : évite de relancer vmrun list à chaque lecture

    # ---- infrastructure -------------------------------------------------
    def available(self) -> bool:
        return bool(shutil.which(self.bin)) or os.path.exists(self.bin)

    def _cmd(self, *args: str, timeout: float = 30, mutating: bool = False) -> Command:
        return Command(self.bin, ("-T", self.type, *args), timeout, mutating)

    async def _out(self, *args: str, timeout: float = 30, mutating: bool = False) -> str:
        out = (await self.ex.run(self._cmd(*args, timeout=timeout, mutating=mutating))).stdout
        if mutating:
            self._cache = None                       # l'état a pu changer : on relira
        return out

    async def _running(self) -> set[str]:
        return parse_running(await self._out("list"))

    def _scan(self) -> list[Path]:
        found: dict[str, Path] = {}
        for d in self.vm_dirs:
            if not d.is_dir():
                continue
            for p in d.rglob("*.vmx"):
                if len(p.relative_to(d).parts) <= 3:
                    found[norm(p)] = p
        return list(found.values())

    @staticmethod
    def _display_name(path: Path) -> str:
        try:
            cfg = parse_vmx(path.read_text(encoding="utf-8", errors="replace"))
            return _get(cfg, "displayName") or path.stem
        except OSError:
            return path.stem

    async def _catalog(self) -> tuple[dict[str, list[Path]], set[str]]:
        if self._cache and time.monotonic() - self._cache[0] < 5:
            return self._cache[1], self._cache[2]
        running = await self._running()
        paths = {norm(p): p for p in self._scan()}
        for r in running:                       # une VM en marche peut être hors des dossiers scannés
            paths.setdefault(r, Path(r))
        names: dict[str, list[Path]] = {}
        for p in paths.values():
            names.setdefault(self._display_name(p), []).append(p)
        self._cache = (time.monotonic(), names, running)
        return names, running

    async def _find(self, vm: str) -> tuple[str, Path, set[str]]:
        names, running = await self._catalog()
        if vm in names:
            if len(names[vm]) > 1:
                raise AmbiguousError("vm_ambiguous", vm=vm, where=", ".join(str(p) for p in names[vm]))
            return vm, names[vm][0], running
        for name, lst in names.items():          # recherche par chemin (id)
            for p in lst:
                if norm(p) == norm(vm):
                    return name, p, running
        raise NotFoundError("vm_unknown", vm=vm)

    @staticmethod
    def _state(path: Path, running: set[str]) -> str:
        if norm(path) in running:
            return "running"
        if _has_suspend_state(path):
            return "saved"
        return "poweroff"

    _KEEP = re.compile(r"^(guestos|memsize|numvcpus|virtualhw\.version|firmware|displayname|"
                       r"ethernet\d+\.(present|connectiontype|virtualdev|addresstype)|"
                       r"(scsi|sata|ide|nvme)\d+(:\d+)?\.(present|devicetype|virtualdev|filename)|"
                       r"tools\.\w+|vhv\.enable|mks\.enable3d)$", re.I)

    def vmx_sample(self, vm_id: str) -> str | None:
        """Extrait du .vmx : uniquement des clés techniques ; noms, UUID, MAC et chemins exclus."""
        try:
            cfg = parse_vmx(Path(vm_id).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return None
        lines = []
        for k, v in sorted(cfg.items()):
            if not self._KEEP.match(k):
                continue
            if k.lower() == "displayname":
                v = "<name>"
            elif k.lower().endswith("filename"):
                v = "<file>" + os.path.splitext(v)[1]
            lines.append(f'{k} = "{v}"')
        return "\n".join(lines)

    # ---- lecture --------------------------------------------------------
    async def exists(self, vm: str) -> bool:
        try:
            await self._find(vm)
            return True
        except NotFoundError:
            return False

    async def list_vms(self) -> list[VM]:
        names, running = await self._catalog()
        return [VM(id=str(p), name=name, provider=self.name, state=self._state(p, running))
                for name, lst in names.items() for p in lst]

    async def info(self, vm: str) -> VM:
        name, path, running = await self._find(vm)
        try:
            cfg = parse_vmx(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            cfg = {}

        def num(key):
            v = _get(cfg, key)
            return int(v) if v and v.isdigit() else None

        adapters = []
        for i in range(0, 10):
            if (_get(cfg, f"ethernet{i}.present") or "").upper() == "TRUE":
                adapters.append({"adapter": i + 1, "type": _get(cfg, f"ethernet{i}.virtualDev"),
                                 "network": _get(cfg, f"ethernet{i}.connectionType")})
        disks = [v for k, v in cfg.items()
                 if re.match(r"^(scsi|sata|ide|nvme)\d+:\d+\.filename$", k, re.I) and v.lower().endswith(".vmdk")]
        files = [str(path)] + [str(path.parent / d) if not os.path.isabs(d) else d for d in disks]
        return VM(id=str(path), name=name, provider=self.name, state=self._state(path, running),
                  os=_get(cfg, "guestOS"), ram_mb=num("memsize"), cpus=num("numvcpus") or 1,
                  adapters=adapters, disks=disks, files=files, log_file=str(path.parent / "vmware.log"))

    async def guest_ips(self, vm: str) -> list[str]:
        _, path, _ = await self._find(vm)
        try:
            out = await self._out("getGuestIPAddress", str(path))      # demande VMware Tools dans l'invité
        except ExecError as e:
            # VMware Tools absents/arrêtés (VM sans OS, par ex.) : pas d'IP, ce n'est pas une panne (vu sur un vrai PC)
            if re.search(r"tools (are|is)(n't| not) running|tools not running", str(e), re.I):
                return []
            raise
        return re.findall(r"\d{1,3}(?:\.\d{1,3}){3}", out)

    async def snapshot_list(self, vm: str) -> list[str]:
        _, path, _ = await self._find(vm)
        out = await self._out("listSnapshots", str(path))
        # vmrun écrit d'abord « Total snapshots: N » : ce n'est pas un snapshot (constaté sur Windows réel)
        return [l for l in out.splitlines() if l.strip() and not l.lower().startswith("total snapshots")][:40]

    # ---- actions --------------------------------------------------------
    async def _need(self, vm: str, states: list[str], action: str, required: str) -> tuple[str, Path]:
        name, path, running = await self._find(vm)
        state = self._state(path, running)
        if state not in states:
            raise StateError("state_required", vm=name, required=required, action=action, state=state)
        return name, path

    async def start(self, vm: str, headless: bool = True) -> str:
        name, path = await self._need(vm, ["poweroff", "saved"], "start", "powered off or saved")
        await self._out("start", str(path), "nogui" if headless else "gui", timeout=90, mutating=True)
        return f'Start requested for "{name}".'

    async def shutdown(self, vm: str) -> str:
        name, path = await self._need(vm, ["running"], "shutdown", "running")
        await self._out("stop", str(path), "soft", timeout=60, mutating=True)
        return f'Graceful shutdown requested for "{name}" (needs VMware Tools in the guest).'

    async def poweroff(self, vm: str) -> str:
        name, path = await self._need(vm, ["running"], "poweroff", "running")
        await self._out("stop", str(path), "hard", timeout=60, mutating=True)
        return f'Power off done for "{name}".'

    async def pause(self, vm: str) -> str:
        name, path = await self._need(vm, ["running"], "pause", "running")
        await self._out("pause", str(path), mutating=True)
        return f'"{name}" paused.'

    async def resume(self, vm: str) -> str:
        # VMware ne permet pas de savoir si la VM est en pause : on accepte « running ».
        name, path = await self._need(vm, ["running"], "resume", "running (paused)")
        await self._out("unpause", str(path), mutating=True)
        return f'"{name}" resumed.'

    async def save_state(self, vm: str) -> str:
        name, path = await self._need(vm, ["running"], "save_state", "running")
        await self._out("suspend", str(path), "hard", timeout=90, mutating=True)
        return f'State saved (suspended) for "{name}".'

    async def snapshot_take(self, vm: str, name: str) -> str:
        vm_name, path, _ = await self._find(vm)
        await self._out("snapshot", str(path), name, timeout=90, mutating=True)
        return f'Snapshot "{name}" taken for "{vm_name}".'

    async def snapshot_restore(self, vm: str, name: str) -> str:
        vm_name, path = await self._need(vm, ["poweroff", "saved"], "snapshot restore", "powered off")
        await self._out("revertToSnapshot", str(path), name, timeout=120, mutating=True)
        return f'Snapshot "{name}" restored for "{vm_name}" (changes made since are lost).'

    async def snapshot_delete(self, vm: str, name: str) -> str:
        vm_name, path = await self._need(vm, ["poweroff", "saved"], "snapshot delete", "powered off")
        await self._out("deleteSnapshot", str(path), name, timeout=600, mutating=True)
        return f'Snapshot "{name}" deleted for "{vm_name}".'
