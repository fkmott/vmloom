import asyncio, json, shutil
from pathlib import Path
import pytest
from conftest import make_service
from vmloom.errors import NotSupportedError, VmloomError
from vmloom.executor import Result
from vmloom import health as H

G = {"a": "11111111-2222-3333-4444-555555555555", "b": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
     "c": "99999999-8888-7777-6666-555555555555"}


class World:
    """Faux VBoxManage dont l'inventaire change d'un test à l'autre."""

    def __init__(self, root: Path):
        self.root, self.vms, self.snaps, self.calls = root, {}, {}, []

    def add(self, name, uid, state="poweroff", files=True, log=True):
        d = self.root / name
        d.mkdir(exist_ok=True)
        cfg, disk = d / f"{name}.vbox", d / f"{name}.vdi"
        if files:
            cfg.write_text("x"), disk.write_text("x")
        if log:
            (d / "Logs").mkdir(exist_ok=True)
            (d / "Logs" / "VBox.log").write_text("\n".join(["00:00 info boot", "00:01 ERROR VERR_FILE_NOT_FOUND disk",
                                                           "00:02 info ok", "00:03 WARN slow disk"]) + "\n")
        self.vms[name] = {"uid": uid, "state": state, "cfg": str(cfg), "disk": str(disk), "logs": str(d / "Logs")}

    async def run(self, cmd):
        self.calls.append(cmd)
        a = cmd.args
        if a == ("list", "vms"):
            return Result("\n".join(f'"{n}" {{{v["uid"]}}}' for n, v in self.vms.items()))
        if a[0] == "showvminfo":
            v = self.vms[a[1]]
            def esc(p): return p.replace("\\", "\\\\")
            return Result(f'VMState="{v["state"]}"\nostype="Linux_64"\nmemory=512\ncpus=1\nCfgFile="{esc(v["cfg"])}"\n'
                          f'LogFldr="{esc(v["logs"])}"\n"SATA-0-0"="{esc(v["disk"])}"\n')
        if a[0] == "snapshot" and a[2] == "list":
            n = self.snaps.get(a[1], 0)
            if not n:
                from vmloom.errors import ExecError
                raise ExecError("exec_failed", code=1, detail="This machine does not have any snapshots")
            return Result("\n".join(f"   Name: s{i} (UUID: x)" for i in range(n)))
        return Result("")


def svc(world, tmp_path, mode="read", **kw):
    return make_service(world, mode, audit_log=tmp_path / "audit.jsonl", **kw)


def run(c):
    return asyncio.run(c)


def rules(res, vm):
    r = next(x for x in res["vms"] if x["vm"] == vm)
    return {f["rule"]: f for f in r["findings"]}


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def test_healthy_vm_is_reported_ok_and_quiet(w, tmp_path):
    w.add("good", G["a"])
    res = run(svc(w, tmp_path).vm_health())
    assert res["summary"] == {"ok": 1, "warn": 0, "ko": 0, "unknown": 0} and res["vms"] == []
    full = run(svc(w, tmp_path).vm_health(only_problems=False, record=False))
    assert full["vms"][0]["health"] == "ok" and {f["rule"] for f in full["vms"][0]["findings"]} >= {"state_abnormal", "files_present"}


def test_missing_disk_and_crashed_state_are_found_with_evidence(w, tmp_path):
    w.add("broken", G["a"], state="aborted", files=False)
    res = run(svc(w, tmp_path).vm_health())
    f = rules(res, "broken")
    assert f["state_abnormal"]["status"] == "ko" and f["state_abnormal"]["confidence"] == "high"
    assert f["files_present"]["status"] == "ko" and "broken.vdi" in f["files_present"]["evidence"]
    assert "explain_error VML-E006" in f["files_present"]["next"]
    assert res["summary"]["ko"] == 1


def test_inaccessible_vm_is_listed_instead_of_crashing_the_listing(tmp_path):
    class W(World):
        async def run(self, cmd):
            if cmd.args == ("list", "vms"):
                return Result('"<inaccessible>" {99999999-8888-7777-6666-555555555555}\n"ok" {11111111-2222-3333-4444-555555555555}')
            return await super().run(cmd)
    w = W(tmp_path)
    w.add("ok", G["a"])
    names = {v["name"]: v["state"] for v in run(svc(w, tmp_path).vm_list())["vms"]}
    assert names["<inaccessible:99999999>"] == "inaccessible" and names["ok"] == "poweroff"
    res = run(svc(w, tmp_path).vm_health())
    assert any(r["vm"].startswith("<inaccessible") and r["health"] == "ko" for r in res["vms"])


def test_vanished_vm_detected_with_file_evidence_and_audit_check(w, tmp_path):
    w.add("keep", G["a"])
    w.add("gone", G["b"])
    s = svc(w, tmp_path)
    run(s.vm_health())                                    # relevé de référence
    del w.vms["gone"]                                     # la VM est désenregistrée, ses fichiers existent encore
    res = run(svc(w, tmp_path).vm_health())
    d = res["disappeared"][0]
    assert d["rule"] == "vm_disappeared" and d["status"] == "ko" and "'gone'" in d["evidence"]
    assert "2/2 of its files still exist" in d["evidence"] and "no vmloom action recorded" in d["evidence"]
    assert any("re-register" in n for n in d["next"])
    assert res["summary"]["ko"] == 1
    # le journal a été mis à jour : le même constat n'est pas répété indéfiniment
    assert run(svc(w, tmp_path).vm_health())["disappeared"] == []


def test_new_vm_is_reported_as_appeared(w, tmp_path):
    w.add("first", G["a"])
    run(svc(w, tmp_path).vm_health())
    w.add("second", G["b"])
    assert [a["vm"] for a in run(svc(w, tmp_path).vm_health())["appeared"]] == ["second"]


def test_stopped_outside_vmloom_vs_through_vmloom(w, tmp_path):
    w.add("srv", G["a"], state="running")
    run(svc(w, tmp_path).vm_health())
    w.vms["srv"]["state"] = "poweroff"                    # arrêtée par quelqu'un d'autre
    f = rules(run(svc(w, tmp_path).vm_health()), "srv")
    assert f["state_changed"]["status"] == "warn" and "no vmloom stop action" in f["state_changed"]["evidence"]
    # même séquence de test, mais l'arrêt a été fait via vmloom (audit)
    w.vms["srv"]["state"] = "running"
    s = svc(w, tmp_path, mode="exec")
    run(s.vm_health())
    run(s.vm_shutdown("srv"))
    w.vms["srv"]["state"] = "poweroff"
    res = run(svc(w, tmp_path).vm_health(only_problems=False))
    f = {x["rule"]: x for x in res["vms"][0]["findings"]}
    assert f["state_changed"]["status"] == "ok" and "through vmloom" in f["state_changed"]["evidence"]


def test_crash_since_last_check_is_a_problem(w, tmp_path):
    w.add("srv", G["a"], state="running")
    run(svc(w, tmp_path).vm_health())
    w.vms["srv"]["state"] = "aborted"
    f = rules(run(svc(w, tmp_path).vm_health()), "srv")
    assert f["state_changed"]["status"] == "ko"


def test_low_disk_and_long_snapshot_chain(w, tmp_path, monkeypatch):
    w.add("big", G["a"])
    w.snaps["big"] = 14
    monkeypatch.setattr(H.shutil, "disk_usage", lambda p: type("U", (), {"free": 3_000_000_000})())
    f = rules(run(svc(w, tmp_path).vm_health()), "big")
    assert f["host_disk_free"]["status"] == "warn" and "3.0 GB free" in f["host_disk_free"]["evidence"]
    assert f["snapshot_chain"]["status"] == "warn" and "14 snapshots" in f["snapshot_chain"]["evidence"]
    monkeypatch.setattr(H.shutil, "disk_usage", lambda p: type("U", (), {"free": 200_000_000})())
    assert rules(run(svc(w, tmp_path).vm_health()), "big")["host_disk_free"]["status"] == "ko"


def test_vmware_stale_lock_found(tmp_path):
    from conftest import FakeExecutor
    from test_vmware import make_vm
    root = tmp_path / "VMs"
    vmx = make_vm(root, "web", "web")
    (vmx.parent / "web.vmdk.lck").mkdir()
    provs = {"virtualbox": {"enabled": False}, "libvirt": {"enabled": False},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]}}
    res = run(make_service(FakeExecutor(), "read", providers=provs, audit_log=tmp_path / "a.jsonl").vm_health())
    f = rules(res, "web")
    assert f["stale_lock"]["status"] == "warn" and "web.vmdk.lck" in f["stale_lock"]["evidence"]


def test_provider_failure_is_reported_and_keeps_old_journal(w, tmp_path):
    w.add("a", G["a"])
    run(svc(w, tmp_path).vm_health())

    class Down:
        async def run(self, cmd):
            from vmloom.errors import ExecError
            raise ExecError("exec_failed", code=1, detail="Kernel driver not installed (rc=-1908)")
    res = run(svc(Down(), tmp_path).vm_health())
    assert res["errors"][0]["issues"] == ["VML-E003"] and res["disappeared"] == []     # panne ≠ disparition
    assert "virtualbox:" + G["a"] in json.loads((tmp_path / "inventory.json").read_text())["vms"]


def test_policy_hides_vms_from_health_and_logs(w, tmp_path):
    w.add("visible", G["a"], state="aborted", files=False)
    w.add("secret", G["b"], state="aborted", files=False)
    s = svc(w, tmp_path, allow=["visible"])
    assert [r["vm"] for r in run(s.vm_health())["vms"]] == ["visible"]
    from vmloom.errors import PolicyError
    with pytest.raises(PolicyError):
        run(s.vm_logs("secret"))


# ---- journaux de VM -----------------------------------------------------------------------------------
def test_vm_logs_tail_and_errors_only(w, tmp_path):
    w.add("srv", G["a"])
    s = svc(w, tmp_path)
    allr = run(s.vm_logs("srv", lines=2))
    assert allr["lines"] == ["00:02 info ok", "00:03 WARN slow disk"] and allr["path"].endswith("VBox.log")
    errs = run(s.vm_logs("srv", errors_only=True))
    assert errs["lines"] == ["00:01 ERROR VERR_FILE_NOT_FOUND disk", "00:03 WARN slow disk"]


def test_vm_logs_bounds_and_missing_file(w, tmp_path):
    w.add("srv", G["a"], log=False)
    with pytest.raises(VmloomError):
        run(svc(w, tmp_path).vm_logs("srv"))
    big = tmp_path / "big.log"
    big.write_text("\n".join(f"line {i} error" for i in range(20000)))
    lines, truncated = H.tail_file(big, lines=10_000, errors_only=False)
    assert truncated and len(lines) <= 300 and lines[-1] == "line 19999 error"


def test_vm_logs_not_available_for_remote_libvirt(tmp_path):
    from test_libvirt import FakeVirsh
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False},
             "libvirt": {"enabled": True, "virsh": "virsh", "uri": "qemu+ssh://root@h/system"}}
    with pytest.raises(NotSupportedError):
        run(make_service(FakeVirsh(), "read", providers=provs).vm_logs("web"))


def test_health_and_explain_work_from_code_mode_scripts(w, tmp_path):
    from fastmcp import Client
    from vmloom.server import create_server
    w.add("broken", G["a"], state="aborted", files=False)
    s = svc(w, tmp_path)
    s.cfg.sandbox = "builtin"
    code = '''
h = await call_tool("vm_health", {})
bad = [r["vm"] for r in h["vms"] if r["health"] == "ko"]
why = await call_tool("explain_error", {"query": "VERR_VMX_NO_VMX"})
{"bad": bad, "code": why["matches"][0]["code"]}
'''
    async def go():
        async with Client(create_server(s)) as c:
            r = await c.call_tool("execute", {"code": code})
            return r.data if r.data is not None else json.loads(r.content[0].text)
    assert run(go()) == {"bad": ["broken"], "code": "VML-E001"}
