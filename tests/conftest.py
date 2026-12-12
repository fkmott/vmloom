import pytest
from vmloom.config import Config
from vmloom.errors import ExecError
from vmloom.executor import Command, Result
from vmloom.service import Service

INFO = {
    "ubuntu-a": ('VMState="poweroff"\nostype="Ubuntu_64"\nmemory=2048\ncpus=2\nnic1="intnet"\n'
                 'intnet1="intnet"\nnic2="nat"\n"SATA-0-0"="C:\\vm\\a.vdi"\n"IDE-1-0"="none"\n'),
    "debian-a": 'VMState="running"\nostype="Debian_64"\nmemory=1024\ncpus=1\nnic1="nat"\n',
    "prod-db": 'VMState="poweroff"\nostype="Debian_64"\nmemory=4096\ncpus=4\n',
}
VM_LIST = '"ubuntu-a" {11111111-aaaa}\n"debian-a" {22222222-bbbb}\n"prod-db" {33333333-cccc}\n'


class FakeExecutor:
    """Faux VBoxManage + faux vmrun."""

    def __init__(self, vmware_running=(), fail_vmrun=False):
        self.calls = []
        self.vmware_running = list(vmware_running)
        self.fail_vmrun = fail_vmrun

    async def run(self, cmd: Command) -> Result:
        self.calls.append(cmd)
        a = cmd.args
        if cmd.bin == "vmrun":
            if self.fail_vmrun:
                raise ExecError("exec_failed", code=1, detail="vmrun boom")
            op = a[2]
            if op == "list":
                return Result("\n".join([f"Total running VMs: {len(self.vmware_running)}", *self.vmware_running]))
            if op == "listSnapshots":
                return Result("Total snapshots: 1\nbase")
            return Result("")
        if a == ("list", "vms"):
            return Result(VM_LIST)
        if a[0] == "showvminfo":
            return Result(INFO[a[1]])
        if a[0] == "snapshot" and a[2] == "list":
            return Result("   Name: base (UUID: x)")
        return Result("")

    @property
    def mutating(self):
        return [c.display() for c in self.calls if c.mutating]


VBOX_ONLY = {"virtualbox": {"enabled": True, "bin": "VBoxManage"}, "vmware": {"enabled": False},
             "libvirt": {"enabled": False}, "hyperv": {"enabled": False}}


@pytest.fixture
def fake():
    return FakeExecutor()


def make_service(fake, mode="read", providers=None, source="mcp", tty=False, clock=None, **kw):
    kw.setdefault("verify_timeout_s", 0)      # tests : une seule lecture, pas d'attente
    cfg = Config(mode=mode, providers=providers or VBOX_ONLY, audit_log=kw.pop("audit_log", None), **kw)
    extra = {"clock": clock} if clock else {}
    return Service(cfg, fake, source=source, tty=tty, **extra)
