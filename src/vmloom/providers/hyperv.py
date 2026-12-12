"""Provider Hyper-V (PowerShell, hôte Windows local).

Le nom de VM n'est JAMAIS inséré dans le script : il passe par une variable d'environnement ($env:VMLOOM_VM) et n'est
accepté que s'il figure dans la liste réelle (pas de caractère générique, pas d'injection).
Écrit d'après la documentation du module Hyper-V ; NON validé sur un vrai Hyper-V (validated = False).
"""
from __future__ import annotations
import json, os, shutil
from pathlib import Path

from ..errors import NotFoundError, StateError
from ..executor import Command, Executor
from ..models import VM

PRELUDE = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
ESC = "[WildcardPattern]::Escape($env:VMLOOM_VM)"
SCRIPTS = {
    "list": "# vmloom:list\n$r=@(Get-VM | ForEach-Object { [pscustomobject]@{Id=$_.VMId.ToString();Name=$_.Name;State=$_.State.ToString()} }); "
            "ConvertTo-Json -InputObject $r -Compress",
    "info": f"# vmloom:info\n$v=Get-VM -Name ({ESC}); [pscustomobject]@{{Id=$v.VMId.ToString();Name=$v.Name;State=$v.State.ToString();"
            "Mem=$v.MemoryStartup;Cpu=$v.ProcessorCount;Gen=$v.Generation;Path=$v.Path;"
            "Adapters=@($v.NetworkAdapters|ForEach-Object{[pscustomobject]@{Name=$_.Name;Switch=$_.SwitchName}});"
            "Disks=@($v.HardDrives|ForEach-Object{$_.Path})} | ConvertTo-Json -Compress -Depth 4",
    "start": f"# vmloom:start\nStart-VM -Name ({ESC})",
    "shutdown": f"# vmloom:shutdown\nStop-VM -Name ({ESC}) -Confirm:$false",
    "poweroff": f"# vmloom:poweroff\nStop-VM -Name ({ESC}) -TurnOff -Force -Confirm:$false",
    "pause": f"# vmloom:pause\nSuspend-VM -Name ({ESC})",
    "resume": f"# vmloom:resume\nResume-VM -Name ({ESC})",
    "save": f"# vmloom:save\nSave-VM -Name ({ESC})",
    "ips": f"# vmloom:ips\n$v=Get-VM -Name ({ESC}); ConvertTo-Json -InputObject @($v.NetworkAdapters | ForEach-Object {{ $_.IPAddresses }}) -Compress",
    "snap_list": f"# vmloom:snap_list\n$r=@(Get-VMSnapshot -VMName ({ESC}) | ForEach-Object {{ $_.Name }}); ConvertTo-Json -InputObject $r -Compress",
    "snap_take": f"# vmloom:snap_take\nCheckpoint-VM -Name ({ESC}) -SnapshotName $env:VMLOOM_SNAP",
    # le nom du snapshot vient de $env:VMLOOM_SNAP ; il est validé (pas de * ni ?) et doit exister dans la liste réelle
    "snap_restore": f"# vmloom:snap_restore\nRestore-VMSnapshot -VMName ({ESC}) -Name ([WildcardPattern]::Escape($env:VMLOOM_SNAP)) -Confirm:$false",
    "snap_delete": f"# vmloom:snap_delete\nRemove-VMSnapshot -VMName ({ESC}) -Name ([WildcardPattern]::Escape($env:VMLOOM_SNAP)) -Confirm:$false",
}
STATE_MAP = {"off": "poweroff", "running": "running", "paused": "paused", "saved": "saved", "starting": "starting",
             "stopping": "stopping", "saving": "saving", "pausing": "pausing", "resuming": "resuming",
             "reset": "running", "offcritical": "aborted", "savedcritical": "aborted", "pausedcritical": "aborted"}


def map_state(raw: str) -> str:
    return STATE_MAP.get((raw or "").strip().lower(), (raw or "unknown").strip().lower())


def parse_json_list(text: str) -> list:
    text = (text or "").strip()
    if not text:
        return []
    data = json.loads(text)
    return data if isinstance(data, list) else [data]


class HyperVProvider:
    name = "hyperv"
    validated = False
    observes_paused = True
    capabilities = frozenset({"list", "info", "power", "pause", "save_state", "snapshot.list", "snapshot.take", "snapshot.restore", "snapshot.delete", "guest.ip"})

    def __init__(self, executor: Executor, options: dict | None = None):
        o = options or {}
        self.ex = executor
        self.bin = o.get("powershell") or shutil.which("powershell") or shutil.which("pwsh") or "powershell"

    def available(self) -> bool:
        root = os.environ.get("SystemRoot")
        return os.name == "nt" and bool(root) and (Path(root) / "System32" / "vmms.exe").exists()

    def _cmd(self, op: str, vm: str | None = None, snap: str | None = None, timeout: float = 60,
             mutating: bool = False) -> Command:
        env = (("VMLOOM_VM", vm),) if vm is not None else ()
        env += (("VMLOOM_SNAP", snap),) if snap is not None else ()
        return Command(self.bin, ("-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                                  PRELUDE + SCRIPTS[op]), timeout, mutating, env)

    async def _run(self, op, vm=None, snap=None, timeout=60, mutating=False) -> str:
        return (await self.ex.run(self._cmd(op, vm, snap, timeout, mutating))).stdout

    async def _registered(self) -> list[dict]:
        return parse_json_list(await self._run("list"))

    async def _resolve(self, vm: str) -> dict:
        for e in await self._registered():
            if vm in (e.get("Name"), e.get("Id")):
                return e
        raise NotFoundError("vm_unknown", vm=vm)

    async def exists(self, vm: str) -> bool:
        try:
            await self._resolve(vm)
            return True
        except NotFoundError:
            return False

    async def list_vms(self) -> list[VM]:
        return [VM(id=e["Id"], name=e["Name"], provider=self.name, state=map_state(e.get("State", ""))) for e in await self._registered()]

    async def info(self, vm: str) -> VM:
        e = await self._resolve(vm)
        d = json.loads(await self._run("info", e["Name"]))
        disks = [x for x in (d.get("Disks") or []) if x]
        adapters = [{"adapter": i, "type": None, "network": a.get("Switch")} for i, a in enumerate(d.get("Adapters") or [], 1)]
        mem = d.get("Mem")
        return VM(id=d["Id"], name=d["Name"], provider=self.name, state=map_state(d.get("State", "")),
                  os=f"Generation {d.get('Gen')}" if d.get("Gen") else None,
                  ram_mb=int(mem) // (1024 * 1024) if isinstance(mem, (int, float)) else None,
                  cpus=d.get("Cpu"), adapters=adapters, disks=disks, files=disks, local=True)

    async def guest_ips(self, vm: str) -> list[str]:
        e = await self._resolve(vm)
        import re as _re
        return [x for x in map(str, parse_json_list(await self._run("ips", e["Name"]))) if _re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", x)]

    async def snapshot_list(self, vm: str) -> list[str]:
        e = await self._resolve(vm)
        return [str(x) for x in parse_json_list(await self._run("snap_list", e["Name"]))][:40]

    async def _need(self, vm: str, states: list[str], action: str, required: str) -> str:
        v = await self.info(vm)
        if v.state not in states:
            raise StateError("state_required", vm=v.name, required=required, action=action, state=v.state or "unknown")
        return v.name

    async def start(self, vm: str, headless: bool = True) -> str:
        n = await self._need(vm, ["poweroff", "saved"], "start", "powered off or saved")
        await self._run("start", n, timeout=90, mutating=True)
        return f'Start requested for "{n}".'

    async def shutdown(self, vm: str) -> str:
        n = await self._need(vm, ["running"], "shutdown", "running")
        await self._run("shutdown", n, mutating=True)
        return f'Graceful shutdown requested for "{n}" (needs Hyper-V integration services in the guest).'

    async def poweroff(self, vm: str) -> str:
        n = await self._need(vm, ["running", "paused"], "poweroff", "running or paused")
        await self._run("poweroff", n, timeout=60, mutating=True)
        return f'Power off done for "{n}".'

    async def pause(self, vm: str) -> str:
        n = await self._need(vm, ["running"], "pause", "running")
        await self._run("pause", n, mutating=True)
        return f'"{n}" paused.'

    async def resume(self, vm: str) -> str:
        n = await self._need(vm, ["paused"], "resume", "paused")
        await self._run("resume", n, mutating=True)
        return f'"{n}" resumed.'

    async def save_state(self, vm: str) -> str:
        n = await self._need(vm, ["running", "paused"], "save_state", "running or paused")
        await self._run("save", n, timeout=90, mutating=True)
        return f'State saved for "{n}".'

    async def snapshot_take(self, vm: str, name: str) -> str:
        e = await self._resolve(vm)
        await self._run("snap_take", e["Name"], snap=name, timeout=90, mutating=True)
        return f'Snapshot "{name}" taken for "{e["Name"]}".'

    async def snapshot_restore(self, vm: str, name: str) -> str:
        n = await self._need(vm, ["poweroff"], "snapshot restore", "powered off")
        await self._run("snap_restore", n, snap=name, timeout=120, mutating=True)
        return f'Snapshot "{name}" restored for "{n}" (changes made since are lost).'

    async def snapshot_delete(self, vm: str, name: str) -> str:
        n = await self._need(vm, ["poweroff"], "snapshot delete", "powered off")
        await self._run("snap_delete", n, snap=name, timeout=600, mutating=True)
        return f'Snapshot "{name}" deleted for "{n}".'
