import asyncio, json, os
import pytest
from conftest import make_service
from vmloom.errors import NotFoundError, StateError
from vmloom.executor import Result
from vmloom.providers.hyperv import HyperVProvider, map_state, parse_json_list

U = {"a": "11111111-2222-3333-4444-555555555555", "b": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}


class FakePS:
    """Stateful fake PowerShell Hyper-V; identify operations using the "# vmloom:<op>" marker."""

    def __init__(self):
        self.vms = {"web": ["Off", U["a"]], "db": ["Running", U["b"]]}
        self.snaps, self.calls = {}, []

    async def run(self, cmd):
        self.calls.append(cmd)
        script, env = cmd.args[-1], dict(cmd.env)
        op = script.split("# vmloom:")[1].split("\n")[0]
        vm = env.get("VMLOOM_VM")
        if op == "list":
            return Result(json.dumps([{"Id": i, "Name": n, "State": st} for n, (st, i) in self.vms.items()]))
        if op == "info":
            st, i = self.vms[vm]
            return Result(json.dumps({"Id": i, "Name": vm, "State": st, "Mem": 2147483648, "Cpu": 2, "Gen": 2,
                                      "Path": "C:\\HV\\" + vm, "Adapters": [{"Name": "nic", "Switch": "Default Switch"}],
                                      "Disks": [f"C:\\HV\\{vm}.vhdx"]}))
        new = {"start": "Running", "shutdown": "Off", "poweroff": "Off", "pause": "Paused", "resume": "Running", "save": "Saved"}.get(op)
        if new:
            self.vms[vm][0] = new
        if op == "snap_take":
            self.snaps.setdefault(vm, []).append(env["VMLOOM_SNAP"])
        if op == "snap_list":
            return Result(json.dumps(self.snaps.get(vm, [])))
        return Result("")

    @property
    def mutating(self):
        return [dict(c.env).get("VMLOOM_VM") + ":" + c.args[-1].split("# vmloom:")[1].split("\n")[0] for c in self.calls if c.mutating]


def svc(fake, mode="exec"):
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False}, "libvirt": {"enabled": False},
             "hyperv": {"enabled": True, "powershell": "powershell"}, "proxmox": {"enabled": False}}
    return make_service(fake, mode, providers=provs)


def run(c):
    return asyncio.run(c)


def test_state_mapping_and_json_shapes():
    assert [map_state(s) for s in ("Off", "Running", "Paused", "Saved", "OffCritical", "Starting")] == \
        ["poweroff", "running", "paused", "saved", "aborted", "starting"]
    assert parse_json_list("") == [] and parse_json_list('{"Name":"x"}') == [{"Name": "x"}]      # PowerShell 5.1 returns a scalar for one object.


def test_list_info_and_hyperv_availability():
    f = FakePS()
    assert {v["name"]: v["state"] for v in run(svc(f).vm_list())["vms"]} == {"web": "poweroff", "db": "running"}
    v = run(svc(f).vm_info("web"))["vm"]
    assert (v["ram_mb"], v["cpus"]) == (2048, 2) and v["adapters"][0]["network"] == "Default Switch"
    assert v["files"] == ["C:\\HV\\web.vhdx"]
    if os.name != "nt":
        assert HyperVProvider(f).available() is False


def test_vm_name_never_goes_into_the_script_and_wildcards_are_refused():
    f = FakePS()
    run(svc(f).vm_start("web"))
    for c in f.calls:
        assert "web" not in c.args[-1]                                # The name is passed through the environment.
    assert dict(f.calls[-1].env)["VMLOOM_VM"] == "web"
    with pytest.raises(NotFoundError):
        run(svc(f).vm_start("*"))                                     # Get-VM -Name * would target every VM.
    with pytest.raises(NotFoundError):
        run(svc(f).vm_start("w*"))


def test_actions_are_verified_through_state():
    f = FakePS()
    s = svc(f)
    assert run(s.vm_start("web"))["status"] == "verified"
    assert run(s.vm_pause("web"))["after"] == {"state": "paused"}
    assert run(s.vm_resume("web"))["status"] == "verified"
    assert run(s.vm_save_state("web"))["after"] == {"state": "saved"}
    assert run(s.vm_start("web"))["before"] == {"state": "saved"}
    r = run(s.vm_poweroff("web", force=True))
    assert r["status"] == "verified" and r["after"] == {"state": "poweroff"}
    assert run(s.snapshot_take("web", "avant-maj"))["status"] == "verified"
    assert f.mutating == ["web:start", "web:pause", "web:resume", "web:save", "web:start", "web:poweroff", "web:snap_take"]


def test_state_rules_and_dry_run():
    f = FakePS()
    s = svc(f)
    with pytest.raises(StateError):
        run(s.vm_shutdown("web"))
    res = run(s.vm_start("web", dry_run=True))
    assert res["status"] == "planned" and f.mutating == [] and "Start-VM" in res["would_run"][0]
