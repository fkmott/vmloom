"""`vmloom validate --live` : validation de vmloom LUI-MÊME sur une VM jetable créée pour l'occasion.

Différence avec `collect/scenario.*` : le scénario lance les commandes brutes de l'éditeur pour observer ; ici, la VM
jetable (`vmloom-live-<hex>`, sans disque, quelques Mo) est créée avec les outils de l'éditeur, puis PILOTÉE par les vraies
fonctions de vmloom (Service) : list, info, health, logs, start, pause/resume, snapshot, save, poweroff, restore, delete, ip,
plus les refus de sécurité (mode lecture, confirmation typée).

Sécurité : une seule VM est visée, par son nom exact ; elle est supprimée à la fin quoi qu'il arrive (finally) ; l'état « aborted »
(VirtualBox seulement) n'est provoqué qu'en arrêtant de force le processus dont la ligne de commande contient le nom jetable.
Ce qui est enregistré (commandes brutes + sorties) est anonymisé comme pour `validate`.
"""
from __future__ import annotations
import asyncio, glob, secrets, shutil, sys, tempfile, time
from pathlib import Path

from rich.markup import escape

from .config import Config
from .errors import PolicyError, VmloomError
from .executor import Command, Result
from .providers import PROVIDERS
from .service import Service

LIVE_PREFIX = "vmloom-live-"
IS_WIN = sys.platform.startswith("win")


class _Throwaway:
    """Une VM jetable : création et suppression avec les outils de l'éditeur (vmloom ne crée ni ne détruit de VM)."""
    provider = ""

    def __init__(self, rec, prov, name: str):
        self.rec, self.prov, self.name = rec, prov, name
        self.cfg: dict = {}                    # options de provider à imposer (ex. vm_dirs de VMware)

    async def raw(self, bin_: str, *args: str, timeout: float = 60.0):
        """Commande de l'éditeur ; ne lève jamais (un échec = returncode 1), pour que le nettoyage aille toujours au bout."""
        try:
            return await self.rec.run(Command(bin_, tuple(args), timeout=timeout, mutating=True))
        except Exception as e:                        # noqa: BLE001
            return Result("", f"{type(e).__name__}: {e}", 1)

    async def create(self) -> str | None:     # None = ok, sinon message d'erreur
        raise NotImplementedError

    async def delete(self) -> None:
        raise NotImplementedError

    def induce_abort(self) -> bool:
        return False


class _VBox(_Throwaway):
    provider = "virtualbox"

    async def create(self):
        r = await self.raw(self.prov.bin, "createvm", "--name", self.name, "--ostype", "Other", "--register")
        if r.returncode != 0:
            return (r.stderr or r.stdout or "createvm failed")[:200]
        r = await self.raw(self.prov.bin, "modifyvm", self.name, "--memory", "32", "--vram", "4",
                           "--boot1", "none", "--boot2", "none", "--boot3", "none", "--boot4", "none")
        return None if r.returncode == 0 else (r.stderr or "modifyvm failed")[:200]

    async def delete(self):
        await self.raw(self.prov.bin, "controlvm", self.name, "poweroff")
        await asyncio.sleep(2)
        await self.raw(self.prov.bin, "unregistervm", self.name, "--delete")

    async def induce_abort(self) -> bool:
        """Arrête de force UNIQUEMENT le processus de la VM jetable (sa ligne de commande contient son nom unique)."""
        if IS_WIN:
            # VirtualBox 7 : le processus de la VM s'appelle VirtualBoxVM.exe (ou VBoxHeadless.exe) ; on ne vise que celui dont la
            # ligne de commande contient le nom unique de la VM jetable, et on COMPTE les processus arrêtés (0 = rien trouvé).
            ps = (f"$n = 0; Get-CimInstance Win32_Process | Where-Object {{ ($_.Name -like 'VBox*' -or $_.Name -like 'VirtualBox*') "
                  f"-and $_.CommandLine -like '*{self.name}*' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force; $n++ }}; "
                  f"Write-Output \"killed=$n\"; if ($n -eq 0) {{ exit 1 }}")
            r = await self.raw("powershell", "-NoProfile", "-NonInteractive", "-Command", ps)
        else:
            r = await self.raw("pkill", "-9", "-f", self.name)
        return r.returncode == 0


class _VMware(_Throwaway):
    provider = "vmware"

    def __init__(self, rec, prov, name):
        super().__init__(rec, prov, name)
        self.dir = Path(tempfile.mkdtemp(prefix="vmloom-live-"))
        self.vmx = self.dir / f"{name}.vmx"
        self.cfg = {"vm_dirs": [str(self.dir)]}

    async def create(self):
        lines = ['.encoding = "UTF-8"', 'config.version = "8"', 'virtualHW.version = "10"', f'displayName = "{self.name}"',
                 'guestOS = "other"', 'memsize = "32"', 'numvcpus = "1"', 'firmware = "bios"']
        self.vmx.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return None

    async def delete(self):
        await self.raw(self.prov.bin, "-T", "ws", "stop", str(self.vmx), "hard")
        await asyncio.sleep(2)
        await self.raw(self.prov.bin, "-T", "ws", "deleteVM", str(self.vmx))
        shutil.rmtree(self.dir, ignore_errors=True)


class _Libvirt(_Throwaway):
    provider = "libvirt"

    def __init__(self, rec, prov, name):
        super().__init__(rec, prov, name)
        self.dir: Path | None = None

    def _v(self, *a):
        return self.raw(self.prov.bin, "-c", self.prov.uri, *a)

    async def create(self):
        if not sys.platform.startswith("linux"):
            return "libvirt live test needs a Linux host"
        self.dir = Path(tempfile.mkdtemp(prefix="vmloom-live-", dir="/var/tmp"))
        self.dir.chmod(0o755)
        disk = ""
        qimg = shutil.which("qemu-img")
        if qimg:
            r = await self.raw(qimg, "create", "-f", "qcow2", str(self.dir / "disk.qcow2"), "1M")
            if r.returncode == 0:
                disk = (f"<disk type='file' device='disk'><driver name='qemu' type='qcow2'/>"
                        f"<source file='{self.dir}/disk.qcow2'/><target dev='vda' bus='virtio'/></disk>")
        dt = "kvm" if Path("/dev/kvm").exists() else "qemu"
        xml = (f"<domain type='{dt}'><name>{self.name}</name><memory unit='MiB'>64</memory><vcpu>1</vcpu>"
               f"<os><type arch='x86_64' machine='pc'>hvm</type><boot dev='hd'/></os><devices>{disk}</devices></domain>")
        (self.dir / "dom.xml").write_text(xml, encoding="utf-8")
        r = await self._v("define", str(self.dir / "dom.xml"))
        return None if r.returncode == 0 else (r.stderr or r.stdout or "define failed")[:200]

    async def delete(self):
        await self._v("destroy", self.name)
        await asyncio.sleep(2)
        await self._v("undefine", self.name, "--managed-save", "--snapshots-metadata")
        if self.dir:
            shutil.rmtree(self.dir, ignore_errors=True)


class _HyperV(_Throwaway):
    provider = "hyperv"

    def _ps(self, script: str):
        return self.raw(self.prov.bin, "-NoProfile", "-NonInteractive", "-Command", script, timeout=90)

    async def create(self):
        r = await self._ps(f"New-VM -Name '{self.name}' -MemoryStartupBytes 32MB -Generation 1 -NoVHD | Out-Null")
        return None if r.returncode == 0 else (r.stderr or r.stdout or "New-VM failed")[:200]

    async def delete(self):
        await self._ps(f"Stop-VM -Name '{self.name}' -TurnOff -Force -ErrorAction SilentlyContinue")
        await asyncio.sleep(2)
        await self._ps(f"Get-VMSnapshot -VMName '{self.name}' -ErrorAction SilentlyContinue | Remove-VMSnapshot -ErrorAction SilentlyContinue; "
                       f"Remove-VM -Name '{self.name}' -Force")


KINDS = {"virtualbox": _VBox, "vmware": _VMware, "libvirt": _Libvirt, "hyperv": _HyperV}
CONFIRM_WORD = "ESSAI"


def available_kinds(svc_provs: dict, only: str | None) -> list[str]:
    return [k for k in KINDS if k in svc_provs and (not only or only == k)]


async def live_phase(v, rec, root: Path, yes: bool, only: str | None, interactive: bool) -> None:
    """`v` : le Validator (affichage, enregistrement, anonymisation, attente)."""
    c = v.c
    c.print(f"\n[bold]{v.tr('val_phase_live')}[/bold]")
    probe = v._svc(rec, "read", ["*"], root / "prive" / "audit.jsonl")
    provs = probe._active(rec)
    kinds = available_kinds(provs, only)
    if not kinds:
        v._add("all", "live", "skip", "no supported hypervisor found")
        return
    names = {k: f"{LIVE_PREFIX}{secrets.token_hex(3)}" for k in kinds}
    c.print(v.tr("val_live_plan", vms=", ".join(f"{k}: {n}" for k, n in names.items())))
    if not yes:
        ok = False
        if interactive:
            from rich.prompt import Prompt
            ok = Prompt.ask(v.tr("val_live_confirm", word=CONFIRM_WORD), console=c).strip() == CONFIRM_WORD
        if not ok:
            c.print(f"[yellow]{v.tr('val_active_skipped')}[/yellow]")
            v._add("all", "live", "skip", "not confirmed")
            return
    for k in kinds:
        await _live_one(v, rec, root, k, provs[k], names[k])


async def _live_one(v, rec, root: Path, kind: str, prov, name: str) -> None:
    tw = KINDS[kind](rec, prov, name)
    v.san.register(name)
    v.c.print(f"\n  [bold]{escape(kind)}[/bold] {escape(name)}")
    created = False
    try:
        t0 = time.monotonic()
        try:
            err = await tw.create()
        except Exception as e:                        # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
        if err:
            v._add(kind, "live_create", "ko", err, t0)
            return
        created = True
        v._add(kind, "live_create", "ok", "throwaway VM created with the vendor tool", t0)
        provcfg = {**v.providers_cfg, kind: {**v.providers_cfg.get(kind, {}), **tw.cfg}}
        saved_cfg = v.providers_cfg
        v.providers_cfg = provcfg
        try:
            act = v._svc(rec, "full", [glob.escape(name)], root / "prive" / "audit.jsonl")
            ro = v._svc(rec, "read", ["*"], root / "prive" / "audit.jsonl")
            await _drive(v, tw, act, ro, kind, prov, name)
        finally:
            v.providers_cfg = saved_cfg
    finally:
        if created:
            t0 = time.monotonic()
            try:
                await tw.delete()
                gone = await _is_gone(v, rec, tw, kind, name)
                v._add(kind, "live_cleanup", "ok" if gone else "warn",
                       "throwaway VM removed" if gone else f"could not confirm removal: delete {name} by hand", t0)
            except Exception as e:                    # noqa: BLE001
                v._add(kind, "live_cleanup", "warn", f"{type(e).__name__}: {e} : delete {name} by hand", t0)


async def _is_gone(v, rec, tw, kind: str, name: str) -> bool:
    try:
        svc = v._svc(rec, "read", ["*"], Path(tempfile.gettempdir()) / "vmloom-live-audit.jsonl")
        res = await svc.vm_list(provider=kind)
        return all(x["name"] != name for x in res["vms"])
    except Exception:                                 # noqa: BLE001
        return False


async def _drive(v, tw, act: Service, ro: Service, kind: str, prov, name: str) -> None:
    ref = f"{kind}:{name}"
    caps = PROVIDERS[kind].capabilities
    step, wait = v._step, v._wait

    async def state() -> str:
        return (await ro.vm_info(ref))["vm"]["state"]

    def verdict(r):
        st = r.get("status", "") if isinstance(r, dict) else ""
        warn = "; ".join(r.get("warnings", [])) if isinstance(r, dict) else ""
        return ("ok" if st == "verified" else "warn", f"{st}" + (f" ({warn})" if warn else ""))

    async def to(target: str, timeout: float = 60) -> str | None:
        return await step(kind, f"wait_{target}", lambda: wait(ro, ref, target, timeout), lambda s: ("ok", s))

    # -- lecture --
    await step(kind, "live_list", lambda: ro.vm_list(provider=kind),
               lambda r: ("ok", "listed") if any(x["name"] == name for x in r["vms"]) else ("ko", "throwaway VM not listed"))
    await step(kind, "live_info", lambda: ro.vm_info(ref),
               lambda r: ("ok", f"state={r['vm']['state']}") if r["vm"]["state"] == "poweroff"
               else ("warn", f"state={r['vm']['state']}, expected poweroff"))
    await step(kind, "live_health", lambda: ro.vm_health(ref, record=False),
               lambda r: ("ok" if not (r["summary"]["warn"] or r["summary"]["ko"]) else "warn", str(r["summary"])))
    # -- sécurité : refus --
    async def refused_read():
        try:
            await ro.vm_start(ref)
        except PolicyError:
            return "refused"
        except VmloomError as e:
            if e.key in ("mode_exceeds", "policy_denied", "not_allowed"):
                return "refused"
            raise
        raise AssertionError("start was ALLOWED in read mode")
    await step(kind, "refuse_read_mode", refused_read, lambda r: ("ok", "start refused in read mode"))
    # -- snapshot de base, VM éteinte (VirtualBox l'exige ; cohérent sur tous les hyperviseurs) --
    await step(kind, "snapshot_take_base", lambda: act.snapshot_take(ref, "vl-base"), verdict)
    # -- cycle de vie --
    if await step(kind, "start", lambda: act.vm_start(ref, headless=True), verdict) is None:
        return
    if await to("running", 90) is None:
        return
    async def logs():
        try:
            return await ro.vm_logs(ref, lines=20)
        except VmloomError as e:                      # pas de fichier journal local (ex. Hyper-V) : à noter, pas un échec
            return {"lines": [], "note": e.key}
    await step(kind, "live_logs", logs,
               lambda r: ("ok", f"{len(r['lines'])} line(s)") if r["lines"] else ("warn", f"no log line ({r.get('note', 'empty')})"))
    await step(kind, "ip_no_guest", lambda: act.guest_ip(ref),
               lambda r: ("ok", f"ips={len(r['ips'])} (no OS in the throwaway VM: none expected)"))
    if "pause" in caps:
        await step(kind, "pause", lambda: act.vm_pause(ref), verdict)
        if getattr(prov, "observes_paused", True):
            await to("paused", 30)
        else:
            v._add(kind, "wait_paused", "skip", "known limit: this hypervisor cannot report 'paused'")
        await step(kind, "resume", lambda: act.vm_resume(ref), verdict)
        await to("running", 30)
    await step(kind, "save_state", lambda: act.vm_save_state(ref), verdict)
    got = await to("saved", 60)
    if got is None:
        v._add(kind, "save_state_observed", "ko", f"state after save: {await _safe_state(state)} (expected saved)")
    if await step(kind, "start_from_saved", lambda: act.vm_start(ref, headless=True), verdict) is not None:
        await to("running", 90)
    # -- aborted (VirtualBox seulement : processus de la VM jetable arrêté de force) --
    if kind == "virtualbox":
        await _aborted(v, tw, act, ro, ref, state)
    else:
        v._add(kind, "aborted", "skip", "cannot be induced safely on this hypervisor (not tested)")
    # -- retour à l'arrêt, snapshots --
    cur = await _safe_state(state)
    if cur not in ("poweroff", "aborted"):
        await step(kind, "poweroff", lambda: act.vm_poweroff(ref, force=True), verdict)
        await to("poweroff", 60)
    await step(kind, "snapshot_take_off", lambda: act.snapshot_take(ref, "vl-off"), verdict)
    await step(kind, "snapshot_list", lambda: ro.snapshot_list(ref),
               lambda r: ("ok", f"{len(r['snapshots'])} line(s)") if len(r["snapshots"]) >= 2 else ("warn", f"{len(r['snapshots'])} line(s), expected 2"))

    async def refused_confirm():
        try:
            await act.snapshot_delete(ref, "vl-off")
        except VmloomError as e:
            if e.key == "confirm_required":
                return "refused"
            raise
        raise AssertionError("snapshot delete ran without typed confirmation")
    await step(kind, "refuse_no_confirm", refused_confirm, lambda r: ("ok", "delete refused without typing the VM name"))
    await step(kind, "snapshot_restore", lambda: act.snapshot_restore(ref, "vl-base", confirm=name), verdict)
    v._add(kind, "state_after_restore", "ok", f"observed: {await _safe_state(state)}")
    await step(kind, "snapshot_delete", lambda: act.snapshot_delete(ref, "vl-off", confirm=name), verdict)
    await step(kind, "snapshot_list_after", lambda: ro.snapshot_list(ref),
               lambda r: ("ok", f"{len(r['snapshots'])} line(s)") if not any("vl-off" in s for s in r["snapshots"]) else ("ko", "vl-off still listed"))
    # -- IP sur les VM déjà présentes (lecture seule) : voir _ip_on_running_vms, appelée par la phase passive --


async def _safe_state(fn) -> str:
    try:
        return await fn()
    except Exception as e:                            # noqa: BLE001
        return f"? ({type(e).__name__})"


async def _aborted(v, tw, act, ro, ref: str, state) -> None:
    kind = "virtualbox"
    cur = await _safe_state(state)
    if cur != "running":
        v._add(kind, "aborted", "skip", f"VM is {cur}, not running: cannot induce")
        return
    t0 = time.monotonic()
    killed = await tw.induce_abort()
    if not killed:
        v._add(kind, "aborted", "warn", "could not stop the throwaway VM process (no match)", t0)
        return
    end = time.monotonic() + 30 * v.wait_scale
    while True:
        seen = await _safe_state(state)
        if seen in ("aborted", "poweroff") or time.monotonic() >= end:
            break
        await v.sleep(2 * v.wait_scale)
    if seen == "aborted":
        v._add(kind, "aborted", "ok", "process killed -> vmloom reports 'aborted'", t0)
    else:
        v._add(kind, "aborted", "warn", f"process killed -> observed '{seen}' (expected 'aborted'; not reproduced)", t0)
    if seen in ("aborted", "poweroff"):
        await v._step(kind, "start_after_abort", lambda: act.vm_start(ref, headless=True),
                      lambda r: ("ok" if r.get("status") == "verified" else "warn", r.get("status", "")))
        try:
            await v._wait(ro, ref, "running", 90)
        except Exception as e:                        # noqa: BLE001
            v._add(kind, "wait_running_after_abort", "ko", str(e))


async def ip_on_running_vms(v, ro: Service, provider: str, vms: list[dict]) -> None:
    """Partie « VM déjà installées » : demande l'IP de chaque VM EN MARCHE (lecture seule) et note ce que l'hyperviseur répond."""
    running = [x for x in vms if x["state"] == "running"][:5]
    if not running:
        v._add(provider, "ip_running_vms", "skip", "no running VM: start one with guest tools / agent to test IPs")
        return
    for x in running:
        ref = f"{provider}:{x['name']}"
        await v._step(provider, "ip_running_vm", lambda r=ref: ro.guest_ip(r),
                      lambda r: ("ok", f"{len(r['ips'])} IP(s)") if r["ips"] else ("warn", r.get("hint") or "no IP"))
