import io, json, zipfile
import pytest
from rich.console import Console

from conftest import VBOX_ONLY
from vmloom.errors import ExecError, VmloomError
from vmloom.executor import Result
from vmloom.validate import Sanitizer, run_validation

G1, G2, G3 = ("11111111-2222-3333-4444-555555555555", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
              "99999999-8888-7777-6666-555555555555")


class StatefulVBox:
    """Faux VBoxManage avec état : démarrer/pause/arrêt modifient vraiment l'état."""

    def __init__(self, graceful=True, with_test_vm=True, guest_ip=False):
        self.guest_ip = guest_ip
        self.vms = {"ubuntu-a": ["poweroff", G1], "debian-a": ["running", G2]}
        if with_test_vm:
            self.vms["vmloom-test-1"] = ["poweroff", G3]
        self.snaps = {}
        self.calls, self.graceful = [], graceful

    async def run(self, cmd):
        self.calls.append(cmd)
        a = cmd.args
        if a == ("list", "vms"):
            return Result("\n".join(f'"{n}" {{{v[1]}}}' for n, v in self.vms.items()))
        if a[0] == "showvminfo":
            return Result(f'VMState="{self.vms[a[1]][0]}"\nostype="Ubuntu_64"\nmemory=1024\ncpus=1\n'
                          f'macaddress1="080027AABBCC"\n')
        if a[0] == "guestproperty":
            running = self.vms[a[2]][0] == "running"
            return Result("Name: /VirtualBox/GuestInfo/Net/0/V4/IP, value: 192.168.56.10, timestamp: 1, flags:"
                          if (self.guest_ip and running) else "")
        if a[0] == "startvm":
            self.vms[a[1]][0] = "running"
        elif a[0] == "controlvm":
            new = {"pause": "paused", "resume": "running", "poweroff": "poweroff"}.get(a[2])
            if a[2] == "acpipowerbutton" and self.graceful:
                new = "poweroff"
            if new:
                self.vms[a[1]][0] = new
        elif a[0] == "snapshot" and a[2] == "take":
            self.snaps.setdefault(a[1], []).append(a[3])
        elif a[0] == "snapshot" and a[2] == "list":
            if not self.snaps.get(a[1]):
                raise ExecError("exec_failed", code=1, detail="This machine does not have any snapshots")
            return Result("\n".join(f"   Name: {s} (UUID: x)" for s in self.snaps[a[1]]))
        return Result("")

    @property
    def mutating(self):
        return [c.display() for c in self.calls if c.mutating]


def go(tmp_path, fake, **kw):
    buf = io.StringIO()
    code = run_validation(tmp_path, "en", console=Console(file=buf, width=140, highlight=False),
                          executor=fake, providers_cfg=VBOX_ONLY, interactive=kw.pop("interactive", False),
                          sleep=_nosleep, wait_scale=0, **kw)
    root = next(tmp_path.glob("valider-*"))
    return code, root, buf.getvalue()


async def _nosleep(_):
    return None


def test_passive_run_is_read_only_and_anonymized(tmp_path):
    fake = StatefulVBox()
    code, root, out = go(tmp_path, fake)
    assert code == 0 and fake.mutating == []
    sent = "".join((root / "reports" / f).read_text(encoding="utf-8")
                   for f in ("report.json", "report.md"))
    for secret in ("ubuntu-a", "debian-a", "vmloom-test-1", G1, G2, "080027AABBCC"):
        assert secret not in sent, secret
    assert "vm-1" in sent and "uuid-1" not in sent
    with zipfile.ZipFile(root / "report.zip") as archive:
        assert sorted(archive.namelist()) == ["report.json", "report.md"]
        assert "ubuntu-a" not in archive.read("report.json").decode()
    assert sorted(p.name for p in root.iterdir()) == ["report.zip", "reports"]
    steps = {(s["provider"], s["name"]): s["status"] for s in json.loads((root / "reports" / "report.json").read_text())["steps"]}
    assert steps[("virtualbox", "list")] == "ok" and steps[("vmware", "detect")] == "skip"
    assert steps[("virtualbox", "dry_run_start")] == "ok"


def test_active_phase_only_touches_test_vm(tmp_path):
    fake = StatefulVBox()
    code, root, out = go(tmp_path, fake, active=True, yes=True)
    assert code == 0
    assert sorted(p.name for p in root.iterdir()) == ["report.zip", "reports"]
    joined = " | ".join(fake.mutating)
    assert "ubuntu-a" not in joined and "debian-a" not in joined
    assert fake.vms["vmloom-test-1"][0] == "poweroff" and fake.snaps["vmloom-test-1"]
    names = [s["name"] for s in json.loads((root / "reports" / "report.json").read_text())["steps"]]
    for expected in ("start", "wait_running", "snapshot_take", "pause", "resume", "shutdown_graceful", "wait_poweroff"):
        assert expected in names


def test_active_forces_poweroff_when_graceful_stop_fails(tmp_path):
    fake = StatefulVBox(graceful=False)
    code, root, _ = go(tmp_path, fake, active=True, yes=True)
    steps = {s["name"]: s["status"] for s in json.loads((root / "reports" / "report.json").read_text())["steps"]}
    assert steps["wait_poweroff"] == "warn" and steps["poweroff_force"] == "ok"
    assert fake.vms["vmloom-test-1"][0] == "poweroff"


def test_active_needs_confirmation(tmp_path):
    fake = StatefulVBox()
    go(tmp_path, fake, active=True, yes=False, interactive=False)
    assert fake.mutating == []                                      # pas de confirmation => rien n'est fait


def test_active_without_test_vm_is_skipped(tmp_path):
    fake = StatefulVBox(with_test_vm=False)
    code, root, out = go(tmp_path, fake, active=True, yes=True)
    assert fake.mutating == [] and "vmloom-test-" in out


def test_pattern_must_be_a_test_pattern(tmp_path):
    with pytest.raises(VmloomError):
        run_validation(tmp_path, "en", active=True, yes=True, test_pattern="*", executor=StatefulVBox(),
                       providers_cfg=VBOX_ONLY, console=Console(file=io.StringIO()))


def test_sanitizer_unit():
    s = Sanitizer()
    s.register("VM personnelle")
    text = r'"VM personnelle" C:\Users\Bob\VirtualBox VMs\VM personnelle\VM personnelle.vdi 192.168.1.20 08:00:27:aa:bb:cc /home/alice/x'
    out = s.clean(text)
    assert "personnelle" not in out and "Bob" not in out and "192.168" not in out and "alice" not in out
    assert "vm-1" in out and "<user>" in out and "<ip>" in out


def _steps(root):
    return {s["name"]: s for s in json.loads((root / "reports" / "report.json").read_text())["steps"]}


def test_active_waits_for_guest_ip_before_graceful_stop(tmp_path):
    fake = StatefulVBox(guest_ip=True)
    code, root, _ = go(tmp_path, fake, active=True, yes=True)
    st = _steps(root)
    assert st["guest_ready"]["status"] == "ok" and st["wait_poweroff"]["status"] == "ok"
    order = [s["name"] for s in json.loads((root / "reports" / "report.json").read_text())["steps"]]
    assert order.index("guest_ready") < order.index("shutdown_graceful")


def test_active_notes_guest_not_ready_and_retries_acpi_once(tmp_path):
    fake = StatefulVBox(graceful=False, guest_ip=False)
    code, root, _ = go(tmp_path, fake, active=True, yes=True)
    st = _steps(root)
    assert st["guest_ready"]["status"] == "warn" and "not ready" in st["guest_ready"]["detail"]
    assert st["wait_poweroff"]["status"] == "warn" and "had not signalled" in st["wait_poweroff"]["detail"]
    assert sum(1 for c in fake.mutating if "acpipowerbutton" in c) == 2      # envoyé, puis renvoyé une seule fois
    assert st["poweroff_force"]["status"] == "ok"
