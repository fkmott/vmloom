"""ReplayExecutor : rejoue les sorties ENREGISTRÉES dans les vrais providers (aucun hyperviseur nécessaire).

Il ne lance jamais rien : une commande qui modifie est refusée, une commande absente du dossier est comptée dans `misses`
(= le collecteur a oublié quelque chose, ou le provider a appris une nouvelle commande : le test de non-dérive le signale).
"""
from __future__ import annotations
import re, tempfile
from pathlib import Path

from ..errors import ExecError, VmloomError
from ..executor import Command, Result
from .bundle import Bundle
from .catalog import BY_ID, extract_refs, identify

_VBOX_NAME = re.compile(r'^"(.*)"\s+\{([^}]+)\}\s*$', re.M)


def _key(p: str) -> str:
    return p.replace("\\", "/").lower().rstrip("/")


class ReplayExecutor:
    def __init__(self, bundle: Bundle, workdir: Path | None = None):
        self.bundle = bundle
        self.misses: list[str] = []
        self.used: set[int] = set()
        self._index = {(r.probe, r.param): r for r in bundle.records}
        self._vbox: dict[str, str] = {}
        rec = bundle.get("vbox.list_vms")
        if rec and rec.rc == 0:
            for name, uuid in _VBOX_NAME.findall(rec.stdout):
                self._vbox[name] = uuid
                self._vbox[uuid] = uuid
        self._virsh: dict[str, str] = {}            # UUID libvirt -> nom (le provider rappelle parfois les VM par leur UUID)
        for r in bundle.all("libvirt.dominfo"):
            m = re.search(r"^UUID:\s*(\S+)", r.stdout, re.M)
            if m and r.rc == 0:
                self._virsh[m.group(1)] = r.param
        self.vmx_root: Path | None = None
        self._fwd: dict[str, str] = {}              # chemin d'origine (normalisé) -> chemin reconstitué
        self._rev: dict[str, str] = {}              # chemin reconstitué (normalisé) -> chemin d'origine
        self._orig: dict[str, str] = {}
        self._materialize_vmware(workdir)

    # ---- VMware : reconstituer des dossiers de VM (le provider lit les .vmx sur le disque) -------------------------
    def _materialize_vmware(self, workdir: Path | None) -> None:
        found = self.bundle.get("vmware.find_vmx")
        if not found:
            return
        # seuls les vrais .vmx : d'anciennes collectes PowerShell (-Filter *.vmx) listaient aussi des .vmxf / .vmx.lck
        paths = [p for p in extract_refs("lines", found.stdout) if p.lower().endswith(".vmx")]
        if not paths:
            return
        self.vmx_root = Path(workdir or tempfile.mkdtemp(prefix="vmloom-replay-")) / "vmware"
        for i, orig in enumerate(paths, 1):
            stem = re.sub(r"[^A-Za-z0-9_.-]", "_", orig.replace("\\", "/").rsplit("/", 1)[-1][:-4] or f"vm{i}")
            d = self.vmx_root / f"{i:02d}"
            d.mkdir(parents=True, exist_ok=True)
            text = self.bundle.get("vmware.vmx_text", orig)
            body = [l for l in (text.stdout.splitlines() if text else []) if not l.startswith("#vmloom:")]
            (d / f"{stem}.vmx").write_text("\n".join(body) + "\n", encoding="utf-8")
            if text and "#vmloom:vmss=yes" in text.stdout:
                (d / f"{stem}.vmss").write_text("", encoding="utf-8")
            new = str(d / f"{stem}.vmx")
            self._fwd[_key(orig)] = new
            self._rev[_key(new)] = orig
            self._orig[_key(orig)] = orig

    @property
    def vm_dirs(self) -> list[Path]:
        return [self.vmx_root] if self.vmx_root else []

    # ---- exécution ---------------------------------------------------------------------------------------------
    def _canon(self, probe, ref: str | None) -> str:
        if ref is None:
            return ""
        if probe.hypervisor == "virtualbox":
            return self._vbox.get(ref, ref)
        if probe.hypervisor == "vmware":
            return self._rev.get(_key(ref), ref)
        if probe.hypervisor == "libvirt":
            return self._virsh.get(ref, ref)
        return ref

    async def run(self, cmd: Command) -> Result:
        if cmd.mutating:
            raise ExecError("exec_failed", code=-1, detail="replay is read-only: refused " + cmd.display())
        ident = identify(cmd)
        if ident is None:
            self.misses.append(f"unknown command: {cmd.display()}")
            raise ExecError("exec_failed", code=127, detail="replay: command not in the collection catalog")
        probe, ref = ident
        rec = self._index.get((probe.id, self._canon(probe, ref)))
        if rec is None:
            self.misses.append(f"{probe.id} {ref or ''}".strip())
            raise ExecError("exec_failed", code=127, detail=f"replay: no recorded output for {probe.id}")
        self.used.add(rec.seq)
        if rec.rc != 0:
            raise ExecError("exec_failed", code=rec.rc, detail=rec.stderr or rec.stdout)
        out = rec.stdout
        if probe.id == "vmware.list" and self._fwd:            # `vmrun list` annonce les chemins d'origine : on donne les reconstitués
            out = "\n".join(self._fwd.get(_key(l.strip()), l) for l in out.splitlines())
        return Result(out, rec.stderr, 0)
