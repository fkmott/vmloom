import asyncio
from conftest import VBOX_ONLY, make_service
from test_validate import StatefulVBox


def run(c):
    return asyncio.run(c)


def svc(fake, mode="exec"):
    return make_service(fake, mode)


def test_start_is_verified_with_before_and_after():
    r = run(svc(StatefulVBox()).vm_start("ubuntu-a"))
    assert r["status"] == "verified" and r["changed"] is True
    assert r["before"] == {"state": "poweroff"} and r["after"] == {"state": "running"}
    assert r["verification"] == {"checked": True, "expected": ["running"], "observed": "running"}


def test_accepted_but_state_not_reached_is_never_reported_as_success(fake):
    r = run(svc(fake).vm_start("ubuntu-a"))                 # le faux VBoxManage ne change jamais l'état
    assert r["status"] == "completed_unverified" and r["changed"] is None
    assert r["warnings"] and r["after"]["state"] == "poweroff"


def test_graceful_shutdown_is_honest_about_what_it_knows():
    f = StatefulVBox()
    r = run(svc(f).vm_shutdown("debian-a"))
    assert r["status"] == "completed_unverified" and "guest" in r["warnings"][0]


def test_poweroff_and_pause_resume_cycle_verified():
    f = StatefulVBox()
    s = svc(f)
    assert run(s.vm_pause("debian-a"))["status"] == "verified"
    assert run(s.vm_resume("debian-a"))["after"]["state"] == "running"
    r = run(s.vm_poweroff("debian-a", force=True))
    assert r["status"] == "verified" and r["after"] == {"state": "poweroff"}


def test_snapshot_is_verified_by_listing_it():
    f = StatefulVBox()
    r = run(svc(f).snapshot_take("ubuntu-a", "avant-maj"))
    assert r["status"] == "verified" and r["verification"]["observed"] is True


def test_dry_run_is_planned_and_changes_nothing():
    f = StatefulVBox()
    r = run(svc(f).vm_start("ubuntu-a", dry_run=True))
    assert r["status"] == "planned" and r["changed"] is False and f.mutating == []


def test_vmware_pause_cannot_be_verified(tmp_path):
    from test_vmware import make_vm
    from conftest import FakeExecutor
    root = tmp_path / "VMs"
    web = make_vm(root, "web", "web")
    fake = FakeExecutor(vmware_running=[str(web)])
    provs = {"virtualbox": {"enabled": False}, "libvirt": {"enabled": False},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]}}
    r = run(make_service(fake, "exec", providers=provs).vm_pause("web"))
    assert r["status"] == "completed_unverified" and "not verifiable" in r["warnings"][0]


def test_polling_waits_until_the_state_arrives():
    class Slow(StatefulVBox):
        polls = 0
        async def run(self, cmd):
            if cmd.args and cmd.args[0] == "showvminfo" and cmd.args[1] == "ubuntu-a" and self.vms["ubuntu-a"][0] == "starting":
                Slow.polls += 1
                if Slow.polls >= 3:
                    self.vms["ubuntu-a"][0] = "running"
            res = await super().run(cmd)
            if cmd.args[0] == "startvm":
                self.vms["ubuntu-a"][0] = "starting"
            return res
    sleeps = []
    async def fake_sleep(s):
        sleeps.append(s)
    from vmloom.config import Config
    from vmloom.service import Service
    s = Service(Config(mode="exec", providers=VBOX_ONLY, audit_log=None, verify_timeout_s=30), Slow(), sleep=fake_sleep)
    r = run(s.vm_start("ubuntu-a"))
    assert r["status"] == "verified" and len(sleeps) >= 1
