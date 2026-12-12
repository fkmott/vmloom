"""Snapshots destructifs (niveau full) : restaurer / supprimer, confirmation par nom exact, vérification honnête."""
import asyncio, pytest
from conftest import VBOX_ONLY, make_service
from vmloom.errors import NotFoundError, NotSupportedError, PolicyError, StateError, VmloomError
from vmloom.executor import Result
from vmloom import snapshots as SN


def run(c):
    return asyncio.run(c)


class SnapVBox:
    """Faux VBoxManage avec snapshots : restaurer déplace le snapshot courant (*), supprimer le retire."""

    def __init__(self, state="poweroff", restore_works=True):
        self.state, self.snaps, self.cur, self.calls = state, ["base", "before-upgrade"], "before-upgrade", []
        self.restore_works = restore_works

    async def run(self, cmd):
        self.calls.append(cmd)
        a = cmd.args
        if a == ("list", "vms"):
            return Result('"web" {11111111-aaaa}')
        if a[0] == "showvminfo":
            return Result(f'VMState="{self.state}"\nostype="Debian_64"\nmemory=1024\ncpus=1\n')
        if a[0] == "snapshot" and a[2] == "list":
            return Result("\n".join(f"   Name: {n} (UUID: u-{n})" + (" *" if n == self.cur else "") for n in self.snaps))
        if a[0] == "snapshot" and a[2] == "restore" and self.restore_works:
            self.cur = a[3]
        if a[0] == "snapshot" and a[2] == "delete":
            self.snaps.remove(a[3])
        return Result("")

    @property
    def mutating(self):
        return [c.display() for c in self.calls if c.mutating]


def svc(fake, mode="full", **kw):
    return make_service(fake, mode=mode, **kw)


def test_parse_virtualbox_snapshot_list():
    lines = ["   Name: base (UUID: u1)", "      Name: with space (UUID: u2) *", "plain-name"]
    assert SN.names(lines) == ["base", "with space", "plain-name"]
    assert SN.current(lines) == "with space"


def test_restore_needs_full_level():
    f = SnapVBox()
    with pytest.raises(PolicyError):
        run(svc(f, "exec").snapshot_restore("web", "base", confirm="web"))
    with pytest.raises(PolicyError):
        run(svc(f, "exec").snapshot_delete("web", "base", confirm="web"))
    assert f.mutating == []


def test_restore_requires_exact_vm_name_confirmation():
    f = SnapVBox()
    for bad in (None, "", "WEB", "we", "base"):
        with pytest.raises(VmloomError) as e:
            run(svc(f).snapshot_restore("web", "base", confirm=bad))
        assert e.value.key == "confirm_required"
    assert f.mutating == []


def test_restore_is_verified_through_the_current_snapshot_marker():
    f = SnapVBox()
    r = run(svc(f).snapshot_restore("web", "base", confirm="web"))
    assert r["status"] == "verified" and r["verification"]["observed"] == "base"
    assert f.mutating == ["VBoxManage snapshot web restore base"]


def test_restore_that_did_not_happen_is_not_reported_as_success():
    f = SnapVBox(restore_works=False)
    r = run(svc(f).snapshot_restore("web", "base", confirm="web"))
    assert r["status"] == "completed_unverified" and r["warnings"]


def test_delete_is_verified_by_absence_and_exact_name():
    f = SnapVBox()
    r = run(svc(f).snapshot_delete("web", "base", confirm="web"))
    assert r["status"] == "verified" and f.snaps == ["before-upgrade"]
    assert f.mutating == ["VBoxManage snapshot web delete base"]


def test_unknown_snapshot_is_refused_before_any_change():
    f = SnapVBox()
    with pytest.raises(NotFoundError):
        run(svc(f).snapshot_delete("web", "bas", confirm="web"))         # le nom doit être EXACT (pas « contient »)
    assert f.mutating == []


def test_running_vm_is_refused():
    f = SnapVBox(state="running")
    with pytest.raises(StateError):
        run(svc(f).snapshot_restore("web", "base", confirm="web"))
    assert f.mutating == []


def test_dry_run_previews_without_confirmation_and_changes_nothing():
    f = SnapVBox()
    r = run(svc(f).snapshot_delete("web", "base", dry_run=True))
    assert r["status"] == "planned" and r["would_run"] == ["VBoxManage snapshot web delete base"]
    assert f.mutating == [] and f.snaps == ["base", "before-upgrade"]


def test_hostile_names_never_reach_the_command_line():
    f = SnapVBox()
    for bad in ("--help", "-x", "a;b", "x" * 80, ""):
        with pytest.raises(VmloomError):
            run(svc(f).snapshot_delete("web", bad, confirm="web"))
    assert f.mutating == []


def test_audit_records_the_destructive_call(tmp_path):
    f = SnapVBox()
    s = svc(f, audit_log=tmp_path / "audit.jsonl")
    run(s.snapshot_delete("web", "base", confirm="web"))
    tools = [e.get("tool") for e in s.audit_tail(10)["entries"]]
    assert "snapshot_delete" in tools


def test_plan_steps_accept_restore_and_delete():
    from vmloom import plans as P
    steps = P.validate_steps([{"op": "snapshot", "name": "x"}, {"op": "snapshot_restore", "name": "x"},
                              {"op": "snapshot_delete", "name": "x"}])
    assert [s["op"] for s in steps] == ["snapshot", "snapshot_restore", "snapshot_delete"]
    with pytest.raises(VmloomError):
        P.validate_steps([{"op": "snapshot_delete"}])               # nom obligatoire


def test_capabilities_declared_for_every_provider():
    from vmloom.providers import PROVIDERS
    for name, cls in PROVIDERS.items():
        assert {"snapshot.restore", "snapshot.delete"} <= cls.capabilities, name
