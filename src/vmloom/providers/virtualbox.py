"""Provider VirtualBox (VBoxManage). Portage Python des règles du MCP Node d'origine."""
from __future__ import annotations
import asyncio, json, os, re, shutil

from ..errors import ExecError, NotFoundError, StateError, VmloomError
from ..executor import Command, Executor
from ..models import VM

WINDOWS_DEFAULT = r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
_VM_LINE = re.compile(r'^"(.+)"\s+\{([^}]+)\}\s*$', re.M)
_DISK = re.compile(r'^"?((?:IDE|SATA|SCSI|SAS|NVMe|VirtioSCSI)-\d+-\d+)"?="([^"]+)"\s*$', re.M)


def find_vboxmanage(configured: str | None = None) -> str:
    if configured:
        return configured
    env = os.environ.get("VBOXMANAGE")
    if env:
        return env
    found = shutil.which("VBoxManage") or shutil.which("VBoxManage.exe")
    if found:
        return found
    return WINDOWS_DEFAULT if os.name == "nt" else "VBoxManage"


def parse_vm_list(output: str) -> list[tuple[str, str]]:
    output = output.replace("\r\n", "\n").replace("\r", "\n")
    return [(m.group(1), m.group(2)) for m in _VM_LINE.finditer(output)]


def read_info_value(info: str, key: str) -> str | None:
    info = info.replace("\r\n", "\n").replace("\r", "\n")
    m = re.search(rf"^{re.escape(key)}=(.*)$", info, re.M)
    if not m:
        return None
    value = m.group(1).rstrip("\r")
    if value.startswith('"'):
        try:
            return json.loads(value)
        except Exception:
            return value[1:-1]
    return value


def summarize(name: str, uuid: str, info: str) -> VM:
    info = info.replace("\r\n", "\n").replace("\r", "\n")
    adapters = []
    for i in range(1, 9):
        nic = read_info_value(info, f"nic{i}")
        if not nic or nic == "none":
            continue
        net = (read_info_value(info, f"intnet{i}") or read_info_value(info, f"hostonlyadapter{i}")
               or read_info_value(info, f"bridgeadapter{i}") or read_info_value(info, f"natnet{i}"))
        adapters.append({"adapter": i, "type": nic, "network": net})
    disks = [m.group(2).replace("\\\\", "\\") for m in _DISK.finditer(info) if m.group(2) != "none"]

    def num(key):
        v = read_info_value(info, key)
        return int(v) if v and v.isdigit() else None

    cfg_file = read_info_value(info, "CfgFile")
    log_dir = read_info_value(info, "LogFldr")
    files = ([cfg_file] if cfg_file else []) + [d for d in disks if not d.lower().endswith(".iso")]
    return VM(id=uuid, name=name, provider="virtualbox", state=read_info_value(info, "VMState"),
              os=read_info_value(info, "ostype"), ram_mb=num("memory"), cpus=num("cpus"),
              adapters=adapters, disks=disks, files=files,
              log_file=(os.path.join(log_dir, "VBox.log") if log_dir else None))


_IPV4 = r"(\d{1,3}(?:\.\d{1,3}){3})"


def parse_guest_ips(out: str) -> list[str]:
    """Deux formats de `guestproperty enumerate` : ancien « Name: ..., value: 1.2.3.4, ... » et VirtualBox 7.2 « /…/V4/IP = '1.2.3.4' @ date flags »."""
    return re.findall(rf"value:\s*{_IPV4}", out) + re.findall(rf"/V4/IP\s*=\s*'{_IPV4}'", out)


class VirtualBoxProvider:
    name = "virtualbox"
    validated = True
    capabilities = frozenset({"list", "info", "power", "pause", "save_state",
                              "snapshot.list", "snapshot.take", "snapshot.restore", "snapshot.delete", "guest.ip"})

    def __init__(self, executor: Executor, options: dict | None = None):
        self.ex = executor
        self.bin = find_vboxmanage((options or {}).get("bin"))

    def available(self) -> bool:
        return bool(shutil.which(self.bin)) or os.path.exists(self.bin)

    async def exists(self, vm: str) -> bool:
        try:
            await self._resolve(vm)
            return True
        except NotFoundError:
            return False

    def _cmd(self, *args: str, timeout: float = 30, mutating: bool = False) -> Command:
        return Command(self.bin, tuple(args), timeout, mutating)

    async def _out(self, *args: str, timeout: float = 30, mutating: bool = False) -> str:
        return (await self.ex.run(self._cmd(*args, timeout=timeout, mutating=mutating))).stdout

    async def _registered(self) -> list[tuple[str, str]]:
        return parse_vm_list(await self._out("list", "vms"))

    async def _resolve(self, vm: str) -> tuple[str, str]:
        for name, uuid in await self._registered():
            if vm in (name, uuid):
                return name, uuid
        raise NotFoundError("vm_unknown", vm=vm)

    async def list_vms(self) -> list[VM]:
        async def one(name: str, uuid: str) -> VM:
            if name == "<inaccessible>":                 # VBoxManage ne donne ni nom ni détails : on la signale quand même
                return VM(id=uuid, name=f"<inaccessible:{uuid[:8]}>", provider=self.name, state="inaccessible")
            info = await self._out("showvminfo", name, "--machinereadable")
            return VM(id=uuid, name=name, provider=self.name, state=read_info_value(info, "VMState"))
        return list(await asyncio.gather(*(one(n, u) for n, u in await self._registered())))

    async def info(self, vm: str) -> VM:
        name, uuid = await self._resolve(vm)
        if name == "<inaccessible>":                     # VBoxManage ne sait pas décrire une VM inaccessible
            return VM(id=uuid, name=f"<inaccessible:{uuid[:8]}>", provider=self.name, state="inaccessible")
        return summarize(name, uuid, await self._out("showvminfo", name, "--machinereadable"))

    async def _state(self, vm: str) -> tuple[str, str | None]:
        v = await self.info(vm)
        return v.name, v.state

    async def _need(self, vm: str, states: list[str], action: str, required: str) -> str:
        name, state = await self._state(vm)
        if state not in states:
            raise StateError("state_required", vm=name, required=required, action=action,
                             state=state or "unknown")
        return name

    async def start(self, vm: str, headless: bool = True) -> str:
        name = await self._need(vm, ["poweroff", "aborted", "saved"], "start", "powered off or saved")
        await self._out("startvm", name, "--type", "headless" if headless else "gui",
                        timeout=60, mutating=True)
        return f'Start requested for "{name}".'

    async def shutdown(self, vm: str) -> str:
        name = await self._need(vm, ["running"], "shutdown", "running")
        await self._out("controlvm", name, "acpipowerbutton", mutating=True)
        return f'Graceful shutdown requested for "{name}".'

    async def poweroff(self, vm: str) -> str:
        name = await self._need(vm, ["running", "paused"], "poweroff", "running or paused")
        await self._out("controlvm", name, "poweroff", timeout=60, mutating=True)
        return f'Power off done for "{name}".'

    async def pause(self, vm: str) -> str:
        name = await self._need(vm, ["running"], "pause", "running")
        await self._out("controlvm", name, "pause", mutating=True)
        return f'"{name}" paused.'

    async def resume(self, vm: str) -> str:
        name = await self._need(vm, ["paused"], "resume", "paused")
        await self._out("controlvm", name, "resume", mutating=True)
        return f'"{name}" resumed.'

    async def save_state(self, vm: str) -> str:
        name = await self._need(vm, ["running", "paused"], "save_state", "running or paused")
        await self._out("controlvm", name, "savestate", timeout=60, mutating=True)
        return f'State saved for "{name}".'

    async def guest_ips(self, vm: str) -> list[str]:
        name, _ = await self._resolve(vm)
        out = await self._out("guestproperty", "enumerate", name, "--patterns", "/VirtualBox/GuestInfo/Net/*/V4/IP")
        return parse_guest_ips(out)

    async def snapshot_list(self, vm: str) -> list[str]:
        name, _ = await self._resolve(vm)
        try:
            out = await self._out("snapshot", name, "list")
        except ExecError as e:
            if "does not have any snapshots" in str(e):
                return []
            raise
        return out.splitlines()[:40]

    async def snapshot_take(self, vm: str, name: str) -> str:
        vm_name = await self._need(vm, ["poweroff"], "snapshot", "powered off")
        await self._out("snapshot", vm_name, "take", name, timeout=60, mutating=True)
        return f'Snapshot "{name}" taken for "{vm_name}".'

    async def snapshot_restore(self, vm: str, name: str) -> str:
        vm_name = await self._need(vm, ["poweroff", "aborted"], "snapshot restore", "powered off")
        await self._out("snapshot", vm_name, "restore", name, timeout=120, mutating=True)
        return f'Snapshot "{name}" restored for "{vm_name}" (changes made since are lost).'

    async def snapshot_delete(self, vm: str, name: str) -> str:
        vm_name = await self._need(vm, ["poweroff", "aborted"], "snapshot delete", "powered off")
        await self._out("snapshot", vm_name, "delete", name, timeout=600, mutating=True)
        return f'Snapshot "{name}" deleted for "{vm_name}".'

    async def current_snapshot(self, vm: str) -> str | None:
        """Le snapshot « courant » est marqué d'une * dans la liste de VBoxManage."""
        from ..snapshots import current
        return current(await self.snapshot_list(vm))
