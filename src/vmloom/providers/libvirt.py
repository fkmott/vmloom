"""libvirt / QEMU / KVM provider (through the `virsh` CLI).

The URI is fixed in config, never by AI: qemu:///system (default), qemu:///session, qemu+ssh://user@host/system,
or test:///default (libvirt's fake test hypervisor).
Validated against real `virsh` output using libvirt's test driver, but not yet on real QEMU/KVM (`validated = False`).
`virsh` is not natively available on Windows; use a remote host (qemu+ssh://) or WSL.
"""
from __future__ import annotations
import asyncio, os, re, shutil
import xml.etree.ElementTree as ET

from ..errors import ExecError, NotFoundError, StateError, VmloomError
from ..executor import Command, Executor
from ..models import VM

_URI = re.compile(r"^(qemu|test)(\+(ssh|tcp|tls|unix))?://[A-Za-z0-9_.@:\-/\[\]]*(\?[A-Za-z0-9_=&.%:/\-]*)?$")
_ENV = (("LC_ALL", "C"), ("LANG", "C"))        # sorties en anglais, analysables


def valid_uri(uri: str) -> bool:
    return bool(_URI.match(uri or "")) and not uri.startswith("-")


def parse_dominfo(text: str) -> dict[str, str]:
    out = {}
    for line in text.replace("\r\n", "\n").splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            out[k.strip()] = v.strip()
    return out


STATE_MAP = {"running": "running", "idle": "running", "blocked": "running", "paused": "paused",
             "shut off": "poweroff", "crashed": "aborted", "pmsuspended": "paused", "in shutdown": "stopping"}


def map_state(raw: str, managed_save: bool = False) -> str:
    state = STATE_MAP.get((raw or "").strip().lower(), (raw or "unknown").strip().lower())
    return "saved" if state == "poweroff" and managed_save else state


def _mib(text: str | None, unit: str | None) -> int | None:
    if not text or not text.isdigit():
        return None
    factor = {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "k": 1 / 1024, "M": 1, "G": 1024}.get(unit or "KiB", 1 / 1024)
    return int(int(text) * factor)


class LibvirtProvider:
    name = "libvirt"
    validated = False
    capabilities = frozenset({"list", "info", "power", "pause", "save_state", "snapshot.list", "snapshot.take", "snapshot.restore", "snapshot.delete", "guest.ip"})

    def __init__(self, executor: Executor, options: dict | None = None):
        o = options or {}
        self.ex = executor
        self.bin = o.get("virsh") or shutil.which("virsh") or "virsh"
        self.uri = o.get("uri") or "qemu:///system"
        if not valid_uri(self.uri):
            raise VmloomError("libvirt_bad_uri", uri=self.uri)
        self.local = "://" in self.uri and self.uri.split("://", 1)[1].startswith("/")  # qemu:///... means a local host.

    def available(self) -> bool:
        return bool(shutil.which(self.bin)) or os.path.exists(self.bin)

    def _cmd(self, *args: str, timeout: float = 30, mutating: bool = False) -> Command:
        return Command(self.bin, ("-c", self.uri, *args), timeout, mutating, _ENV)

    async def _out(self, *args: str, timeout: float = 30, mutating: bool = False) -> str:
        return (await self.ex.run(self._cmd(*args, timeout=timeout, mutating=mutating))).stdout

    # ---- lecture -----------------------------------------------------------------------
    async def _names(self) -> list[str]:
        return [n.strip() for n in (await self._out("list", "--all", "--name")).splitlines() if n.strip()]

    async def exists(self, vm: str) -> bool:
        if vm.startswith("-"):
            return False
        try:
            await self._out("domstate", vm)
            return True
        except ExecError as e:
            if "failed to get domain" in str(e).lower() or "domain not found" in str(e).lower():
                return False
            raise

    async def _dominfo(self, vm: str) -> dict[str, str]:
        if not await self.exists(vm):
            raise NotFoundError("vm_unknown", vm=vm)
        return parse_dominfo(await self._out("dominfo", vm))

    async def list_vms(self) -> list[VM]:
        async def one(name: str) -> VM:
            d = parse_dominfo(await self._out("dominfo", name))
            return VM(id=d.get("UUID", name), name=name, provider=self.name,
                      state=map_state(d.get("State", ""), d.get("Managed save", "no") == "yes"), local=self.local)
        return list(await asyncio.gather(*(one(n) for n in await self._names())))

    async def info(self, vm: str) -> VM:
        d = await self._dominfo(vm)
        xml = ET.fromstring(await self._out("dumpxml", vm))
        mem = xml.find("memory")
        adapters = [{"adapter": i, "type": (i_.findtext("model") or i_.find("model").get("type") if i_.find("model") is not None else None),
                     "network": (i_.find("source").get("network") or i_.find("source").get("bridge")) if i_.find("source") is not None else None}
                    for i, i_ in enumerate(xml.findall("./devices/interface"), 1)]
        disks, files = [], []
        for dk in xml.findall("./devices/disk"):
            src = dk.find("source")
            path = (src.get("file") or src.get("dev")) if src is not None else None
            if path and dk.get("device") == "disk":
                disks.append(path)
                if src.get("file"):
                    files.append(path)
        name = d.get("Name", vm)
        return VM(id=d.get("UUID", vm), name=name, provider=self.name,
                  state=map_state(d.get("State", ""), d.get("Managed save", "no") == "yes"),
                  os=(xml.findtext("./os/type") or d.get("OS Type")),
                  ram_mb=_mib(mem.text if mem is not None else None, mem.get("unit") if mem is not None else None),
                  cpus=int(xml.findtext("vcpu") or d.get("CPU(s)", "0") or 0) or None,
                  adapters=adapters, disks=disks, files=files if self.local else [],
                  log_file=(f"/var/log/libvirt/qemu/{name}.log" if self.local and self.uri.startswith("qemu:///system") else None),
                  local=self.local)

    async def guest_ips(self, vm: str) -> list[str]:
        await self._dominfo(vm)
        ips: list[str] = []
        for extra in ((), ("--source", "agent")):          # Try the DHCP lease first, then the QEMU guest agent.
            try:
                out = await self._out("domifaddr", vm, *extra)
            except ExecError:
                continue
            ips += re.findall(r"ipv4\s+(\d{1,3}(?:\.\d{1,3}){3})/", out)
            if ips:
                break
        return ips

    async def snapshot_list(self, vm: str) -> list[str]:
        await self._dominfo(vm)
        return [n for n in (await self._out("snapshot-list", vm, "--name")).splitlines() if n.strip()][:40]

    # ---- actions -------------------------------------------------------------------------
    async def _need(self, vm: str, states: list[str], action: str, required: str) -> str:
        v = await self.info(vm)
        if v.state not in states:
            raise StateError("state_required", vm=v.name, required=required, action=action, state=v.state or "unknown")
        return v.name

    async def start(self, vm: str, headless: bool = True) -> str:
        name = await self._need(vm, ["poweroff", "saved", "aborted"], "start", "powered off or saved")
        await self._out("start", name, timeout=90, mutating=True)
        return f'Start requested for "{name}".'

    async def shutdown(self, vm: str) -> str:
        name = await self._need(vm, ["running"], "shutdown", "running")
        await self._out("shutdown", name, mutating=True)
        return f'Graceful shutdown requested for "{name}" (needs ACPI / the QEMU guest agent in the guest).'

    async def poweroff(self, vm: str) -> str:
        name = await self._need(vm, ["running", "paused"], "poweroff", "running or paused")
        await self._out("destroy", name, timeout=60, mutating=True)
        return f'Power off done for "{name}".'

    async def pause(self, vm: str) -> str:
        name = await self._need(vm, ["running"], "pause", "running")
        await self._out("suspend", name, mutating=True)
        return f'"{name}" paused.'

    async def resume(self, vm: str) -> str:
        name = await self._need(vm, ["paused"], "resume", "paused")
        await self._out("resume", name, mutating=True)
        return f'"{name}" resumed.'

    async def save_state(self, vm: str) -> str:
        name = await self._need(vm, ["running", "paused"], "save_state", "running or paused")
        await self._out("managedsave", name, timeout=90, mutating=True)
        return f'State saved for "{name}".'

    async def snapshot_take(self, vm: str, name: str) -> str:
        vm_name = (await self._dominfo(vm)).get("Name", vm)
        await self._out("snapshot-create-as", vm_name, name, timeout=90, mutating=True)
        return f'Snapshot "{name}" taken for "{vm_name}".'

    async def snapshot_restore(self, vm: str, name: str) -> str:
        vm_name = await self._need(vm, ["poweroff", "aborted"], "snapshot restore", "powered off")
        await self._out("snapshot-revert", vm_name, name, timeout=120, mutating=True)
        return f'Snapshot "{name}" restored for "{vm_name}" (changes made since are lost).'

    async def snapshot_delete(self, vm: str, name: str) -> str:
        vm_name = await self._need(vm, ["poweroff", "aborted"], "snapshot delete", "powered off")
        await self._out("snapshot-delete", vm_name, name, timeout=300, mutating=True)
        return f'Snapshot "{name}" deleted for "{vm_name}".'

    async def current_snapshot(self, vm: str) -> str | None:
        try:
            out = await self._out("snapshot-current", vm, "--name")
        except ExecError:
            return None                       # virsh reports "no current snapshot".
        return out.strip() or None
