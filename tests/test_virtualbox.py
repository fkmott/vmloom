import asyncio
import pytest
from conftest import make_service, INFO
from vmloom.errors import NotFoundError, StateError, VmloomError
from vmloom.providers.virtualbox import parse_vm_list, read_info_value, summarize


def run(c):
    return asyncio.run(c)


def test_parsers():
    assert parse_vm_list('"a b" {uuid-1}\n') == [("a b", "uuid-1")]
    assert read_info_value('VMState="running"\n', "VMState") == "running"
    vm = summarize("ubuntu-a", "u", INFO["ubuntu-a"])
    assert (vm.state, vm.ram_mb, vm.cpus) == ("poweroff", 2048, 2)
    assert [a["type"] for a in vm.adapters] == ["intnet", "nat"]
    assert vm.disks == ["C:\\vm\\a.vdi"]


def test_list_and_info(fake):
    s = make_service(fake)
    names = {v["name"]: v["state"] for v in run(s.vm_list())["vms"]}
    assert names == {"ubuntu-a": "poweroff", "debian-a": "running", "prod-db": "poweroff"}
    assert run(s.vm_info("ubuntu-a"))["vm"]["ram_mb"] == 2048
    assert run(s.vm_info("22222222-bbbb"))["vm"]["name"] == "debian-a"  # par UUID


def test_unknown_vm(fake):
    with pytest.raises(NotFoundError):
        run(make_service(fake).vm_info("nope"))


def test_read_mode_blocks_start_and_runs_nothing(fake):
    from vmloom.errors import PolicyError
    with pytest.raises(PolicyError):
        run(make_service(fake, "read").vm_start("ubuntu-a"))
    assert fake.mutating == []


def test_start_exec_mode(fake):
    run(make_service(fake, "exec").vm_start("ubuntu-a"))
    assert fake.mutating == ["VBoxManage startvm ubuntu-a --type headless"]


def test_dry_run_runs_reads_but_not_mutations(fake):
    res = run(make_service(fake, "exec").vm_start("ubuntu-a", dry_run=True))
    assert res["dry_run"] and res["would_run"] == ["VBoxManage startvm ubuntu-a --type headless"]
    assert fake.mutating == []                     # Nothing was executed.
    assert any(c.args[0] == "showvminfo" for c in fake.calls)  # Reads are real.


def test_state_rules(fake):
    s = make_service(fake, "exec")
    with pytest.raises(StateError):
        run(s.vm_shutdown("ubuntu-a"))             # Powered off: graceful shutdown is not applicable.
    with pytest.raises(StateError):
        run(s.snapshot_take("debian-a", "x"))      # Snapshot requires a powered-off VM.


def test_poweroff_needs_force(fake):
    s = make_service(fake, "exec")
    with pytest.raises(VmloomError):
        run(s.vm_poweroff("debian-a"))
    run(s.vm_poweroff("debian-a", force=True))
    assert fake.mutating == ["VBoxManage controlvm debian-a poweroff"]


def test_vm_cap_protects_prod(fake):
    from vmloom.errors import PolicyError
    s = make_service(fake, "full", vm_caps={"prod-*": "read"})
    with pytest.raises(PolicyError):
        run(s.vm_start("prod-db"))


def test_allowlist_hides_vms_in_list(fake):
    s = make_service(fake, "read", allow=["ubuntu-*"])
    assert [v["name"] for v in run(s.vm_list())["vms"]] == ["ubuntu-a"]


def test_audit_written(fake, tmp_path):
    from vmloom.errors import PolicyError
    log = tmp_path / "audit.jsonl"
    s = make_service(fake, "read", audit_log=log)
    with pytest.raises(PolicyError):
        run(s.vm_start("ubuntu-a"))
    run(s.vm_list())
    entries = s.audit.tail(10)
    assert any(e.get("allowed") is False and e["tool"] == "vm_start" for e in entries)
    assert any(e.get("outcome") == "ok" for e in entries)
