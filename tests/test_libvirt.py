import asyncio, shutil
import pytest

from conftest import make_service
from vmloom.errors import ExecError, NotFoundError, StateError, VmloomError
from vmloom.executor import Result, SubprocessExecutor
from vmloom.providers.libvirt import LibvirtProvider, map_state, parse_dominfo, valid_uri

XML = """<domain type='kvm' id='1'>
  <name>web</name>
  <uuid>6695eb01-f6a4-8304-79aa-97f2502e193f</uuid>
  <memory unit='KiB'>8388608</memory>
  <vcpu placement='static'>2</vcpu>
  <os><type arch='x86_64'>hvm</type></os>
  <devices>
    <disk type='file' device='disk'><source file='/var/lib/libvirt/images/web.qcow2'/><target dev='vda'/></disk>
    <disk type='file' device='cdrom'><source file='/iso/debian.iso'/><target dev='sda'/></disk>
    <interface type='network'><mac address='aa:bb:cc:dd:ee:ff'/><source network='default'/><model type='virtio'/></interface>
  </devices>
</domain>"""


def dominfo(name, state="running", saved="no"):
    return (f"Id:             1\nName:           {name}\nUUID:           6695eb01-f6a4-8304-79aa-97f2502e193f\n"
            f"OS Type:        hvm\nState:          {state}\nCPU(s):         2\nMax memory:     8388608 KiB\n"
            f"Persistent:     yes\nManaged save:   {saved}\n")


class FakeVirsh:
    def __init__(self, vms=None, fail=None):
        self.vms = vms or {"web": ("running", "no"), "db": ("shut off", "no"), "old": ("shut off", "yes"),
                           "oops": ("crashed", "no"), "frozen": ("paused", "no")}
        self.calls, self.fail = [], fail

    async def run(self, cmd):
        self.calls.append(cmd)
        if self.fail:
            raise ExecError("exec_failed", code=1, detail=self.fail)
        a = cmd.args[2:]                               # After the -c URI arguments.
        if a[0] == "list":
            return Result("\n".join(self.vms) + "\n")
        name = a[1] if len(a) > 1 else None
        if a[0] in ("domstate", "dominfo", "dumpxml", "snapshot-list") and name not in self.vms:
            raise ExecError("exec_failed", code=1, detail=f"error: failed to get domain '{name}'")
        if a[0] == "domstate":
            return Result(self.vms[name][0])
        if a[0] == "dominfo":
            return Result(dominfo(name, *self.vms[name]))
        if a[0] == "dumpxml":
            return Result(XML.replace("<name>web</name>", f"<name>{name}</name>"))
        if a[0] == "snapshot-list":
            return Result("base\nafter-update\n")
        return Result("")

    @property
    def mutating(self):
        return [c.display() for c in self.calls if c.mutating]


def svc(fake, mode="exec", uri="qemu:///system"):
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False},
             "libvirt": {"enabled": True, "virsh": "virsh", "uri": uri},
             "hyperv": {"enabled": False}}
    return make_service(fake, mode, providers=provs)


def run(c):
    return asyncio.run(c)


def test_parsers_and_state_mapping():
    assert parse_dominfo(dominfo("x"))["UUID"].startswith("6695")
    assert [map_state(s) for s in ("running", "shut off", "paused", "crashed", "in shutdown", "idle")] == \
        ["running", "poweroff", "paused", "aborted", "stopping", "running"]
    assert map_state("shut off", managed_save=True) == "saved"


@pytest.mark.parametrize("uri,ok", [("qemu:///system", True), ("qemu:///session", True), ("test:///default", True),
                                     ("qemu+ssh://root@host.lan/system", True), ("--help", False),
                                     ("qemu:///system; rm -rf /", False), ("file:///etc/passwd", False),
                                     ("", False), ("qemu:///system extra", False)])
def test_uri_validation(uri, ok):
    assert valid_uri(uri) is ok


def test_bad_uri_is_refused_at_construction():
    with pytest.raises(VmloomError):
        LibvirtProvider(FakeVirsh(), {"uri": "--connect"})


def test_list_and_info(fake=None):
    f = FakeVirsh()
    states = {v["name"]: v["state"] for v in run(svc(f).vm_list())["vms"]}
    assert states == {"web": "running", "db": "poweroff", "old": "saved", "oops": "aborted", "frozen": "paused"}
    v = run(svc(f).vm_info("web"))["vm"]
    assert (v["ram_mb"], v["cpus"], v["os"]) == (8192, 2, "hvm")
    assert v["adapters"] == [{"adapter": 1, "type": "virtio", "network": "default"}]
    assert v["disks"] == ["/var/lib/libvirt/images/web.qcow2"] and v["files"] == v["disks"]
    assert v["log_file"] == "/var/log/libvirt/qemu/web.log"


def test_commands_are_built_with_uri_and_c_locale():
    f = FakeVirsh()
    s = svc(f)
    run(s.vm_start("db"))
    run(s.vm_shutdown("web"))
    run(s.vm_poweroff("web", force=True))
    run(s.vm_pause("web"))
    run(s.vm_resume("frozen"))
    run(s.vm_save_state("web"))
    run(s.snapshot_take("web", "avant-maj"))
    assert f.mutating == [
        "virsh -c qemu:///system start db", "virsh -c qemu:///system shutdown web",
        "virsh -c qemu:///system destroy web", "virsh -c qemu:///system suspend web",
        "virsh -c qemu:///system resume frozen", "virsh -c qemu:///system managedsave web",
        "virsh -c qemu:///system snapshot-create-as web avant-maj"]
    assert all(dict(c.env).get("LC_ALL") == "C" for c in f.calls)       # Output remains parseable.


def test_state_rules_and_unknown_vm():
    s = svc(FakeVirsh())
    with pytest.raises(StateError):
        run(s.vm_start("web"))                  # Already running.
    with pytest.raises(StateError):
        run(s.vm_shutdown("db"))                # Powered off.
    with pytest.raises(NotFoundError):
        run(s.vm_info("ghost"))


def test_connection_errors_are_not_hidden_as_unknown_vm():
    f = FakeVirsh(fail="error: failed to connect to the hypervisor\nerror: Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied")
    res = run(svc(f).vm_list())
    assert res["vms"] == [] and "Permission denied" in res["errors"][0]["error"]


def test_dry_run_and_remote_uri_hides_local_files():
    f = FakeVirsh()
    s = svc(f, uri="qemu+ssh://root@kvm.lan/system")
    res = run(s.vm_start("db", dry_run=True))
    assert res["dry_run"] and res["would_run"] == ["virsh -c 'qemu+ssh://root@kvm.lan/system' start db"] or \
        res["would_run"][0].endswith("start db")
    assert f.mutating == []
    v = run(s.vm_info("web"))["vm"]
    assert v["local"] is False and v["files"] == [] and v["log_file"] is None


# ---- Real virsh (libvirt test driver): validates the actual CLI contract -------------------------
real = pytest.mark.skipif(not shutil.which("virsh"), reason="virsh not installed")


@real
def test_real_virsh_test_driver_read_paths():
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False},
             "libvirt": {"enabled": True, "uri": "test:///default"}}
    from vmloom.config import Config
    from vmloom.service import Service
    s = Service(Config(mode="exec", providers=provs, audit_log=None), SubprocessExecutor())
    vms = run(s.vm_list())
    assert vms["errors"] == [] and vms["vms"][0]["name"] == "test" and vms["vms"][0]["state"] == "running"
    info = run(s.vm_info("test"))["vm"]
    assert info["cpus"] == 2 and info["ram_mb"] == 8192 and info["adapters"][0]["network"] == "default"
    assert run(s.snapshot_list("test"))["snapshots"] == []
    with pytest.raises(NotFoundError):
        run(s.vm_info("does-not-exist"))
    with pytest.raises(StateError):
        run(s.vm_start("test"))                                     # The test domain is already running.
    plan = run(s.vm_shutdown("test", dry_run=True))
    assert plan["would_run"][0].endswith("shutdown test")


@real
def test_real_virsh_accepts_our_mutating_commands():
    ex = SubprocessExecutor()
    p = LibvirtProvider(ex, {"uri": "test:///default"})
    assert "Graceful shutdown requested" in run(p.shutdown("test"))
    assert "paused" in run(p.pause("test"))
    assert "Power off done" in run(p.poweroff("test"))
    assert "Snapshot" in run(p.snapshot_take("test", "vmloom-check"))
