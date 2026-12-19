import asyncio
import pytest
from conftest import FakeExecutor, make_service
from vmloom.errors import AmbiguousError, NotFoundError, NotSupportedError, StateError
from vmloom.providers.vmware import VMwareProvider, parse_running, parse_vmx

VMX = '''.encoding = "windows-1252"
displayName = "{name}"
guestOS = "ubuntu-64"
memsize = "2048"
numvcpus = "2"
ethernet0.present = "TRUE"
ethernet0.connectionType = "nat"
ethernet0.virtualDev = "e1000"
scsi0:0.fileName = "disk.vmdk"
ide1:0.fileName = "auto detect"
'''


def make_vm(root, folder, name, suspended=False):
    d = root / folder
    d.mkdir(parents=True)
    vmx = d / f"{folder}.vmx"
    vmx.write_text(VMX.format(name=name), encoding="utf-8")
    if suspended:
        (d / f"{folder}.vmss").write_text("x")
    return vmx


@pytest.fixture
def world(tmp_path):
    root = tmp_path / "Virtual Machines"
    web = make_vm(root, "web-1", "web-1")
    make_vm(root, "db", "db", suspended=True)
    make_vm(root, "off", "off")
    fake = FakeExecutor(vmware_running=[str(web)])
    provs = {"virtualbox": {"enabled": False}, "libvirt": {"enabled": False},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]},
             "libvirt": {"enabled": False}}
    return fake, provs, root, web


def svc(world, mode="exec", **kw):
    fake, provs, _, _ = world
    return make_service(fake, mode, providers=provs, **kw)


def test_parsers():
    assert parse_vmx('displayName = "a b"\nmemsize = "512"\n')["displayName"] == "a b"
    assert len(parse_running("Total running VMs: 1\r\nC:\\VMs\\a\\a.vmx\r\n")) == 1


def test_validation_status_is_specific_to_vmware_variant():
    assert VMwareProvider.validated_for({"type": "ws"})
    assert not VMwareProvider.validated_for({"type": "player"})
    assert not VMwareProvider.validated_for({"type": "fusion"})


def test_provider_capabilities_reports_configured_vmware_variant(world):
    service = svc(world)
    assert service.provider_capabilities()["providers"]["vmware"]["validated"] is True
    service.cfg.providers["vmware"]["type"] = "player"
    assert service.provider_capabilities()["providers"]["vmware"]["validated"] is False


def test_list_states(world):
    states = {v["name"]: v["state"] for v in asyncio.run(svc(world).vm_list())["vms"]}
    assert states == {"web-1": "running", "db": "saved", "off": "poweroff"}


def test_info(world):
    v = asyncio.run(svc(world).vm_info("web-1"))["vm"]
    assert (v["ram_mb"], v["cpus"], v["os"]) == (2048, 2, "ubuntu-64")
    assert v["adapters"] == [{"adapter": 1, "type": "e1000", "network": "nat"}]
    assert v["disks"] == ["disk.vmdk"]


def test_commands_built_for_vmrun(world):
    fake, _, root, web = world
    s = svc(world)
    asyncio.run(s.vm_start("off"))
    asyncio.run(s.vm_shutdown("web-1"))
    asyncio.run(s.vm_poweroff("web-1", force=True))
    asyncio.run(s.vm_pause("web-1"))
    asyncio.run(s.vm_save_state("web-1"))
    asyncio.run(s.snapshot_take("web-1", "avant"))
    off = str(root / "off" / "off.vmx")
    assert fake.mutating == [
        f"vmrun -T ws start {_q(off)} nogui",
        f"vmrun -T ws stop {_q(str(web))} soft",
        f"vmrun -T ws stop {_q(str(web))} hard",
        f"vmrun -T ws pause {_q(str(web))}",
        f"vmrun -T ws suspend {_q(str(web))} hard",
        f"vmrun -T ws snapshot {_q(str(web))} avant",
    ]


def _q(s):
    import shlex
    return shlex.quote(s)


def test_state_rules(world):
    s = svc(world)
    with pytest.raises(StateError):
        asyncio.run(s.vm_shutdown("off"))          # Powered off.
    with pytest.raises(StateError):
        asyncio.run(s.vm_start("web-1"))           # Already running.


def test_dry_run_executes_nothing(world):
    fake = world[0]
    res = asyncio.run(svc(world).vm_start("off", dry_run=True))
    assert res["dry_run"] and fake.mutating == [] and len(res["would_run"]) == 1


def test_caller_cannot_inject_a_path(world):
    with pytest.raises(NotFoundError):
        asyncio.run(svc(world).vm_start("C:\\evil\\x.vmx"))
    assert world[0].mutating == []


def test_list_snapshots(world):
    res = asyncio.run(svc(world, "read").snapshot_list("web-1"))
    assert res["snapshots"][-1] == "base"


def test_capability_check(world, monkeypatch):
    monkeypatch.setattr(VMwareProvider, "capabilities", frozenset())
    with pytest.raises(NotSupportedError):
        asyncio.run(svc(world).vm_pause("web-1"))


def test_multi_provider_list_and_ambiguity(tmp_path):
    root = tmp_path / "VMs"
    make_vm(root, "ubuntu-a", "ubuntu-a")                   # Same name as in VirtualBox.
    make_vm(root, "solo", "solo")
    fake = FakeExecutor()
    provs = {"virtualbox": {"enabled": True, "bin": "VBoxManage"},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]},
             "libvirt": {"enabled": False}}
    s = make_service(fake, "exec", providers=provs)
    vms = asyncio.run(s.vm_list())["vms"]
    assert {(v["provider"], v["name"]) for v in vms} >= {("virtualbox", "ubuntu-a"), ("vmware", "solo")}
    with pytest.raises(AmbiguousError):
        asyncio.run(s.vm_start("ubuntu-a"))
    asyncio.run(s.vm_start("vmware:ubuntu-a"))              # The prefix resolves the ambiguity.
    assert fake.mutating[-1].startswith("vmrun -T ws start")
    asyncio.run(s.vm_start("virtualbox:ubuntu-a"))
    assert fake.mutating[-1].startswith("VBoxManage startvm")
    asyncio.run(s.vm_start("solo"))                         # A unique name needs no prefix.


def test_failing_provider_does_not_hide_others(tmp_path):
    root = tmp_path / "VMs"
    make_vm(root, "x", "x")
    fake = FakeExecutor(fail_vmrun=True)
    provs = {"virtualbox": {"enabled": True, "bin": "VBoxManage"},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]},
             "libvirt": {"enabled": False}}
    res = asyncio.run(make_service(fake, "read", providers=provs).vm_list())
    assert len(res["vms"]) == 3 and res["errors"][0]["provider"] == "vmware"


def test_guest_ip_without_vmware_tools_returns_empty(monkeypatch):
    from pathlib import Path
    from vmloom.errors import ExecError

    p = VMwareProvider.__new__(VMwareProvider)

    async def find(vm):
        return vm, Path("x.vmx"), set()

    async def out(*args, **kwargs):
        raise ExecError("exec_failed", code=-1, detail="VMware Tools are not running")

    monkeypatch.setattr(p, "_find", find, raising=False)
    monkeypatch.setattr(p, "_out", out, raising=False)
    assert asyncio.run(p.guest_ips("a")) == []
