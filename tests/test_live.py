"""`vmloom validate --live`: create a disposable VM and drive it through vmloom's real functions (stateful fake VBoxManage)."""
import io, json
from pathlib import Path
from rich.console import Console

from conftest import VBOX_ONLY
from vmloom.errors import ExecError
from vmloom.executor import Result
from vmloom.validate import run_validation


class LiveVBox:
    def __init__(self, abort_works=True):
        self.vms = {"existing-vm": ["poweroff", "11111111-2222-3333-4444-555555555555"]}
        self.snaps, self.calls, self.abort_works = {}, [], abort_works

    async def run(self, cmd):
        self.calls.append(cmd)
        a = cmd.args
        if Path(cmd.bin).stem.lower() in ("powershell", "pwsh"):
            script = a[-1]
            name = next((n for n in self.vms if n.startswith("vmloom-live-") and n in script), None)
            if name and self.abort_works and self.vms[name][0] == "running":
                self.vms[name][0] = "aborted"
                return Result("killed=1")
            return Result("killed=0", returncode=1)
        if cmd.bin == "pkill":
            name = a[-1]
            hit = [n for n in self.vms if n == name and self.vms[n][0] == "running"]
            if hit and self.abort_works:
                self.vms[name][0] = "aborted"
                return Result("")
            return Result("", returncode=1)
        if a == ("list", "vms"):
            return Result("\n".join(f'"{n}" {{{v[1]}}}' for n, v in self.vms.items()))
        if a == ("list", "runningvms"):
            return Result("\n".join(f'"{n}" {{{v[1]}}}' for n, v in self.vms.items() if v[0] == "running"))
        if a[0] == "createvm":
            self.vms[a[2]] = ["poweroff", "99999999-8888-7777-6666-%012d" % len(self.vms)]
        elif a[0] == "unregistervm":
            self.vms.pop(a[1], None)
        elif a[0] == "showvminfo":
            return Result(f'VMState="{self.vms[a[1]][0]}"\nostype="Other"\nmemory=32\ncpus=1\n')
        elif a[0] == "guestproperty":
            return Result("")
        elif a[0] == "startvm":
            self.vms[a[1]][0] = "running"
        elif a[0] == "controlvm":
            new = {"pause": "paused", "resume": "running", "poweroff": "poweroff", "savestate": "saved"}.get(a[2])
            if new:
                self.vms[a[1]][0] = new
        elif a[0] == "snapshot" and a[2] == "take":
            self.snaps.setdefault(a[1], []).append(a[3])
        elif a[0] == "snapshot" and a[2] == "delete":
            self.snaps[a[1]].remove(a[3])
        elif a[0] == "snapshot" and a[2] == "restore":
            self.vms[a[1]][0] = "poweroff"             # Snapshot taken while powered off; VM stays powered off.
        elif a[0] == "snapshot" and a[2] == "list":
            if not self.snaps.get(a[1]):
                raise ExecError("exec_failed", code=1, detail="This machine does not have any snapshots")
            return Result("\n".join(f"   Name: {s} (UUID: x)" for s in self.snaps[a[1]]))
        return Result("")


async def _nosleep(_):
    return None


def go(tmp_path, fake, **kw):
    buf = io.StringIO()
    code = run_validation(tmp_path, "en", console=Console(file=buf, width=160, highlight=False), executor=fake,
                          providers_cfg=VBOX_ONLY, interactive=False, sleep=_nosleep, wait_scale=0, live=True, yes=kw.pop("yes", True))
    root = next(tmp_path.glob("valider-*"))
    steps = {(s["provider"], s["name"]): s for s in json.loads((root / "reports" / "report.json").read_text())["steps"]}
    return code, root, steps, buf.getvalue()


def test_live_drives_vmloom_and_cleans_up(tmp_path):
    fake = LiveVBox()
    code, root, steps, out = go(tmp_path, fake)
    assert sorted(p.name for p in root.iterdir()) == ["report.zip", "reports"]
    st = {k[1]: v["status"] for k, v in steps.items() if k[0] == "virtualbox"}
    for name in ("live_create", "live_list", "start", "pause", "resume", "save_state", "start_from_saved", "aborted",
                 "snapshot_delete", "refuse_read_mode", "refuse_no_confirm", "live_cleanup"):
        assert st[name] == "ok", (name, st)
    assert st["snapshot_restore"] in ("ok", "warn")             # The fake does not report the current snapshot; unverifiable.
    assert st["wait_saved"] == "ok" and st["wait_paused"] == "ok"
    assert list(fake.vms) == ["existing-vm"]                       # The disposable VM was removed; the existing VM is unchanged.
    assert fake.vms["existing-vm"][0] == "poweroff"
    touched = {c.args[1] for c in fake.calls if c.mutating and len(c.args) > 1 and c.args[0] in ("startvm", "controlvm")}
    assert touched and all(n.startswith("vmloom-live-") for n in touched)
    assert code == 0 and (root / "reports" / "report.json").exists()
    assert "vmloom-live-" not in (root / "reports" / "report.json").read_text()


def test_live_abort_not_reproduced_is_a_warning_not_a_failure(tmp_path):
    fake = LiveVBox(abort_works=False)
    code, root, steps, out = go(tmp_path, fake)
    assert steps[("virtualbox", "aborted")]["status"] == "warn"
    assert code == 0 and list(fake.vms) == ["existing-vm"]


def test_live_needs_confirmation(tmp_path):
    fake = LiveVBox()
    code, root, steps, out = go(tmp_path, fake, yes=False)
    assert not any(c.args and c.args[0] == "createvm" for c in fake.calls)
    assert steps[("all", "live")]["status"] == "skip"
