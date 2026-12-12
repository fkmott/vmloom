"""Collecteur Python (`vmloom collect`) : même catalogue, même dossier v1 que les scripts générés. LECTURE SEULE."""
from __future__ import annotations
import datetime as dt, os, platform, re, shutil, subprocess, sys, time
from pathlib import Path

from .. import __version__
from .bundle import Record, write_folder
from .catalog import (DEFAULT_LIBVIRT_URI, HYPERVISORS, MAX_VMS, TOOLS, VMWARE_DIRS, VMX_KEEP_ERE, current_os,
                      expand, extract_refs, probes_for, BY_ID)

_KEEP = re.compile(VMX_KEEP_ERE.replace("[[:space:]]", r"\s").replace("[0-9]", r"\d"), re.I)


def find_tool(name: str, osname: str | None = None) -> str | None:
    spec = TOOLS[name]
    env = os.environ.get(spec["env"])
    if env and (shutil.which(env) or os.path.exists(env)):
        return env
    for n in spec["names"]:
        found = shutil.which(n)
        if found:
            return found
    for cand in spec.get(osname or current_os(), ()):
        path = os.path.expandvars(cand)
        if os.path.exists(path):
            return path
    return None


def vmware_dirs(osname: str | None = None) -> list[Path]:
    dirs = [Path(os.path.expandvars(os.path.expanduser(d))) for d in VMWARE_DIRS.get(osname or current_os(), ())]
    extra = os.environ.get("VMLOOM_VM_DIRS")
    if extra:
        dirs += [Path(p) for p in extra.split(os.pathsep) if p]
    return dirs


def host_info() -> str:
    lines = [f"os={platform.system()}", f"os_release={platform.release()}", f"os_version={platform.version()}",
             f"arch={platform.machine()}"]
    if os.path.exists("/etc/os-release"):
        for l in Path("/etc/os-release").read_text(errors="replace").splitlines():
            if l.startswith("PRETTY_NAME="):
                lines.append("distro=" + l.split("=", 1)[1].strip('"'))
    if os.path.exists("/proc/cpuinfo"):
        flags = Path("/proc/cpuinfo").read_text(errors="replace")
        lines.append("cpu_virt_flag=" + ("yes" if re.search(r"\b(vmx|svm)\b", flags) else "no"))
    if os.path.exists("/proc/meminfo"):
        m = re.search(r"MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text(errors="replace"))
        if m:
            lines.append(f"ram_kb={m.group(1)}")
    if os.name == "posix":
        lines.append("kvm_device=" + ("yes" if os.path.exists("/dev/kvm") else "no"))
    try:
        lines.append(f"home_free_kb={shutil.disk_usage(Path.home()).free // 1024}")
    except OSError:
        pass
    return "\n".join(lines)


def _vmx_text(path: Path) -> str:
    out = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if _KEEP.match(line):
                out.append(line.rstrip())
    except OSError as e:
        return f"#vmloom:error={e}"
    from ..providers.vmware import _has_suspend_state
    if _has_suspend_state(path):
        out.append("#vmloom:vmss=yes")
    try:
        out.append("#vmloom:files=" + ",".join(sorted({p.suffix.lstrip(".").lower() for p in path.parent.iterdir() if p.is_file() and p.suffix})))
    except OSError:
        pass
    if Path(str(path) + ".lck").exists():
        out.append("#vmloom:lck=yes")
    return "\n".join(out)


def _find_vmx(dirs: list[Path]) -> str:
    found = []
    for d in dirs:
        if d.is_dir():
            for p in d.rglob("*.vmx"):
                if len(p.relative_to(d).parts) <= 4:
                    found.append(str(p))
    return "\n".join(sorted(set(found))[:MAX_VMS * 2])


class Collector:
    def __init__(self, out: Path, hypervisors=HYPERVISORS, libvirt_uri: str = DEFAULT_LIBVIRT_URI, timeout: float = 60.0,
                 say=print):
        self.out, self.hyp, self.uri, self.timeout, self.say = Path(out), tuple(hypervisors), libvirt_uri, timeout, say
        self.records: list[Record] = []
        self.tools: dict[str, str] = {}

    def _rec(self, probe: str, param: str, rc: int, ms: int, out: str, err: str) -> Record:
        r = Record(len(self.records) + 1, probe, param, rc, ms, out.strip(), err.strip())
        self.records.append(r)
        return r

    def _exec(self, probe, param: str, vm: str | None) -> Record:
        tool = self.tools[probe.tool]
        argv = list(expand(probe, vm))
        if probe.tool == "vmrun":
            argv = ["-T", "ws", *argv]
        elif probe.tool == "virsh":
            argv = ["-c", self.uri, *argv]
        env = {**os.environ, "LC_ALL": "C", "LANG": "C"}
        t0 = time.monotonic()
        try:
            p = subprocess.run([tool, *argv], capture_output=True, timeout=self.timeout, env=env, stdin=subprocess.DEVNULL)
            rc, out, err = p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            rc, out, err = -1, "", f"timeout after {self.timeout}s"
        except OSError as e:
            rc, out, err = -2, "", str(e)
        return self._rec(probe.id, param, rc, int((time.monotonic() - t0) * 1000), out.replace("\r\n", "\n"), err.replace("\r\n", "\n"))

    def run(self) -> Path:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        root = self.out / f"vmloom-collect-{stamp}"
        started = dt.datetime.now().isoformat(timespec="seconds")
        done: dict[str, Record] = {}
        for p in probes_for(self.hyp):
            if p.kind in ("ps", "scn"):
                continue                                           # PowerShell / scénario : seulement dans les scripts générés
            if p.kind == "host":
                done[p.id] = self._rec(p.id, "", 0, 0, host_info(), "")
                continue
            if p.kind == "find_vmx":
                done[p.id] = self._rec(p.id, "", 0, 0, _find_vmx(vmware_dirs()), "")
                continue
            if p.kind == "cmd" and p.tool not in self.tools:
                path = find_tool(p.tool)
                if not path:
                    continue
                self.tools[p.tool] = path
                self.say(f"  {p.tool}: {path}")
            if p.kind == "cmd" and p.tool not in self.tools:
                continue
            if p.per is None:
                done[p.id] = self._exec(p, "", None)
                continue
            src = done.get(p.per)
            if src is None or (src.rc != 0 and p.kind == "cmd"):
                continue
            for ref in extract_refs(p.refs or "lines", src.stdout):
                if p.kind == "vmx_text":
                    self._rec(p.id, ref, 0, 0, _vmx_text(Path(ref)), "")
                else:
                    self._exec(p, ref, ref)
        manifest = {"schema": "1", "collector": "python", "collector_version": __version__, "started": started,
                    "finished": dt.datetime.now().isoformat(timespec="seconds"), "host_os": current_os(),
                    "mode": "read-only", "libvirt_uri": self.uri,
                    **{f"tool.{k}": v for k, v in self.tools.items()}}
        write_folder(root, manifest, self.records)
        return root


def describe_plan(hypervisors=HYPERVISORS, libvirt_uri: str = DEFAULT_LIBVIRT_URI) -> list[str]:
    """Texte du consentement : ce qui sera lu, ce qui ne l'est jamais."""
    lines = []
    for p in probes_for(hypervisors):
        lines.append(f"  - {p.id}: {p.desc or ' '.join(p.args)}")
    return lines
