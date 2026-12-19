import asyncio, json, os, subprocess, sys, time
from pathlib import Path
import pytest
from fastmcp import Client

from conftest import VBOX_ONLY, make_service
from test_validate import StatefulVBox
from vmloom import plans as P
from vmloom.errors import PolicyError, VmloomError
from vmloom.server import create_server
from vmloom.plan_locks import FileLock

SAFE = [{"op": "snapshot", "name": "avant-test"}, {"op": "start"}, {"op": "wait_state", "state": "running", "timeout_s": 5},
        {"op": "shutdown"}, {"op": "wait_state", "state": "poweroff", "timeout_s": 5}]


async def nosleep(_):
    await asyncio.sleep(0)


def svc(tmp_path, fake=None, mode="exec", **kw):
    s = make_service(fake or StatefulVBox(), mode, audit_log=tmp_path / "audit.jsonl", max_mutations_per_minute=100, **kw)
    s.cfg.path = tmp_path / "config.yaml"
    s._sleep = nosleep
    return s


def run(c):
    return asyncio.run(c)


def create_and_approve(s, steps=SAFE, **kw):
    vm = kw.pop("vm", "ubuntu-a")
    pid = run(s.plan_create(vm, "maintenance", steps, **kw))["plan_id"]
    P.approve(s._store(), pid)
    return pid


# ---- validation: never accept arbitrary commands --------------------------------------------------
@pytest.mark.parametrize("steps", [
    [], "start", [{"op": "rm -rf /"}], [{"op": "start", "cmd": "id"}], [{"op": "poweroff"}], [{"op": "poweroff", "force": "yes"}],
    [{"op": "snapshot", "name": "--x"}], [{"op": "wait_state", "state": "exploded"}],
    [{"op": "wait_state", "state": "running", "timeout_s": 99999}], [{"op": "sleep", "seconds": 0}],
    [{"op": "start"}] * 31, [{"op": "guest_exec", "cmd": "id"}]])
def test_invalid_plans_are_refused(tmp_path, steps):
    with pytest.raises(VmloomError):
        run(svc(tmp_path).plan_create("ubuntu-a", "x", steps))


def test_create_changes_nothing_and_reports_how_to_approve(tmp_path):
    f = StatefulVBox()
    r = run(svc(tmp_path, f, mode="read").plan_create("ubuntu-a", "maintenance", SAFE))          # Read mode is sufficient to PREPARE.
    assert r["approved"] is False and r["plan_id"].startswith("p-") and "vmloom plan approve" in r["next"]
    assert f.mutating == []


def test_apply_requires_human_approval(tmp_path):
    s = svc(tmp_path)
    pid = run(s.plan_create("ubuntu-a", "m", SAFE))["plan_id"]
    with pytest.raises(VmloomError) as e:
        run(s.plan_apply(pid))
    assert "not approved" in str(e.value) and s.executor.mutating == []


def test_apply_runs_every_step_verified_and_leaves_an_audit_trail(tmp_path):
    f = StatefulVBox()
    s = svc(tmp_path, f)
    pid = create_and_approve(s)
    job = run(s.plan_apply(pid))
    assert job["status"] == "done" and [x["status"] for x in job["steps"]] == ["ok"] * 5
    assert f.vms["ubuntu-a"][0] == "poweroff" and f.snaps["ubuntu-a"] == ["avant-test"]
    audit = [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert {e["plan"] for e in audit if e.get("plan")} == {pid}                           # Every action records its plan.
    assert s.plan_show(pid)["status"] == "applied"


def test_one_approval_one_execution(tmp_path):
    s = svc(tmp_path)
    pid = create_and_approve(s)
    run(s.plan_apply(pid))
    with pytest.raises(VmloomError) as e:
        run(s.plan_apply(pid))
    assert "One approval = one execution" in str(e.value)


def test_tampering_after_approval_is_detected(tmp_path):
    s = svc(tmp_path)
    pid = create_and_approve(s, [{"op": "start"}])
    f = tmp_path / "plans" / f"{pid}.json"
    d = json.loads(f.read_text())
    d["steps"] = [{"op": "start"}, {"op": "poweroff", "force": True}]                   # Add a step after approval.
    f.write_text(json.dumps(d))
    with pytest.raises(VmloomError) as e:
        run(s.plan_apply(pid))
    assert "changed after its approval" in str(e.value) and s.executor.mutating == []


def test_multi_vm_plan_executes_ordered_steps_with_bound_targets(tmp_path):
    s = svc(tmp_path, StatefulVBox())
    result = run(s.plan_create(
        ["ubuntu-a", "debian-a"], "start and pause",
        [{"op": "start", "vm": "ubuntu-a"},
         {"op": "wait_state", "state": "running", "timeout_s": 5, "vm": "ubuntu-a"},
         {"op": "pause", "vm": "debian-a"},
         {"op": "verify_state", "state": "paused", "vm": "debian-a"}],
    ))
    pid = result["plan_id"]
    assert [target["ref"] for target in result["targets"]] == ["virtualbox:ubuntu-a", "virtualbox:debian-a"]
    assert result["steps"][0]["vm"] == "virtualbox:ubuntu-a"
    P.approve(s._store(), pid)

    job = run(s.plan_apply(pid))

    assert job["status"] == "done"
    assert [step["vm"] for step in job["steps"]] == [
        "virtualbox:ubuntu-a", "virtualbox:ubuntu-a", "virtualbox:debian-a", "virtualbox:debian-a"
    ]
    assert s.executor.vms["ubuntu-a"][0] == "running"
    assert s.executor.vms["debian-a"][0] == "paused"
    assert [target["ref"] for target in s.plan_show(pid)["targets"]] == [
        "virtualbox:ubuntu-a", "virtualbox:debian-a"
    ]


def test_multi_vm_plan_refuses_missing_or_unlisted_step_targets(tmp_path):
    s = svc(tmp_path)
    with pytest.raises(VmloomError, match="required in a multi-VM plan"):
        run(s.plan_create(["ubuntu-a", "debian-a"], "missing target", [{"op": "start"}]))
    with pytest.raises(VmloomError, match="not listed in the plan"):
        run(s.plan_create(["ubuntu-a", "debian-a"], "unknown target",
                          [{"op": "start", "vm": "prod-db"}]))
    with pytest.raises(VmloomError, match="duplicate VM target"):
        run(s.plan_create(["ubuntu-a", "ubuntu-a"], "duplicate target",
                          [{"op": "start", "vm": "ubuntu-a"}]))


def test_multi_vm_target_selector_must_be_unambiguous():
    targets = [
        {"vm": "shared", "provider": "virtualbox", "ref": "virtualbox:shared"},
        {"vm": "shared", "provider": "vmware", "ref": "vmware:shared"},
    ]
    with pytest.raises(VmloomError, match="ambiguous"):
        P.bind_step_targets(P.validate_steps([{"op": "start", "vm": "shared"}]), targets, True)
    assert P.bind_step_targets(P.validate_steps([{"op": "start", "vm": "vmware:shared"}]),
                               targets, True)[0]["vm"] == "vmware:shared"


def test_multi_vm_failure_stops_before_later_targets_are_changed(tmp_path):
    fake = StatefulVBox()
    s = svc(tmp_path, fake)
    pid = create_and_approve(s, [
        {"op": "start", "vm": "ubuntu-a"},
        {"op": "wait_state", "state": "paused", "timeout_s": 1, "vm": "debian-a"},
        {"op": "poweroff", "force": True, "vm": "debian-a"},
    ], vm=["ubuntu-a", "debian-a"])

    job = run(s.plan_apply(pid))

    assert job["status"] == "failed"
    assert [step["status"] for step in job["steps"]] == ["ok", "failed"]
    assert fake.vms["ubuntu-a"][0] == "running"
    assert fake.vms["debian-a"][0] == "running"


def test_multi_vm_apply_checks_policy_for_every_target_before_mutating(tmp_path):
    fake = StatefulVBox()
    broad = svc(tmp_path, fake)
    pid = create_and_approve(broad, [{"op": "start", "vm": "ubuntu-a"},
                                     {"op": "start", "vm": "debian-a"}], vm=["ubuntu-a", "debian-a"])
    restricted = svc(tmp_path, fake, allow=["ubuntu-a"])

    with pytest.raises(PolicyError):
        run(restricted.plan_apply(pid))
    assert fake.mutating == []


def test_multi_vm_plan_locks_all_targets_while_background_job_runs(tmp_path):
    s = svc(tmp_path, StatefulVBox())
    release = asyncio.Event()

    async def hold_until_released(_):
        await release.wait()
        await asyncio.sleep(1.1)

    s._sleep = hold_until_released
    first = create_and_approve(s, [{"op": "start", "vm": "ubuntu-a"}, {"op": "sleep", "seconds": 1}],
                               vm=["ubuntu-a", "debian-a"])
    second = create_and_approve(s, [{"op": "start"}], vm="debian-a")

    async def run_jobs():
        started = await s.plan_apply(first, background=True)
        await asyncio.sleep(0)
        with pytest.raises(VmloomError, match="already running"):
            await s.plan_apply(second, background=True)
        release.set()
        while s.job_status(started["job_id"])["status"] == "running":
            await asyncio.sleep(0.01)
        return s.job_status(started["job_id"])

    assert run(run_jobs())["status"] == "done"


def test_vm_plan_lock_blocks_a_separate_process(tmp_path):
    lock = FileLock(tmp_path / "plan-locks" / "vm.lock")
    lock.acquire()
    code = """
import sys
from pathlib import Path
from vmloom.plan_locks import FileLock
lock = FileLock(Path(sys.argv[1]))
try:
    lock.acquire()
except BlockingIOError:
    print("blocked")
else:
    lock.release()
    print("acquired")
"""
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    try:
        result = subprocess.run([sys.executable, "-c", code, str(lock.path)], capture_output=True,
                                text=True, timeout=10, env=env)
    finally:
        lock.release()
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "blocked"


def test_approval_expires(tmp_path):
    s = svc(tmp_path)
    pid = run(s.plan_create("ubuntu-a", "m", [{"op": "start"}], ttl_s=60))["plan_id"]
    P.approve(s._store(), pid)
    f = tmp_path / "plans" / f"{pid}.json"
    d = json.loads(f.read_text())
    d["approved"]["at"] -= 3600
    f.write_text(json.dumps(d))
    with pytest.raises(VmloomError) as e:
        run(s.plan_apply(pid))
    assert "expired" in str(e.value)


def test_apply_needs_exec_level_and_a_visible_vm(tmp_path):
    s = svc(tmp_path)
    pid = create_and_approve(s, [{"op": "start"}])
    with pytest.raises(PolicyError):
        run(svc(tmp_path, mode="read").plan_apply(pid))
    with pytest.raises(PolicyError):
        run(svc(tmp_path, allow=["other-*"]).plan_apply(pid))


def test_first_failed_step_stops_everything(tmp_path):
    f = StatefulVBox()
    s = svc(tmp_path, f)
    steps = [{"op": "start"}, {"op": "wait_state", "state": "paused", "timeout_s": 1}, {"op": "poweroff", "force": True}]
    pid = create_and_approve(s, steps)
    job = run(s.plan_apply(pid))
    assert job["status"] == "failed" and "step 2" in job["error"]
    assert [x["status"] for x in job["steps"]] == ["ok", "failed"]                       # The third step NEVER ran.
    assert f.vms["ubuntu-a"][0] == "running" and s.plan_show(pid)["status"] == "failed"


def test_restore_power_on_failure(tmp_path):
    f = StatefulVBox()
    s = svc(tmp_path, f)
    steps = [{"op": "start"}, {"op": "wait_state", "state": "paused", "timeout_s": 1}]
    pid = create_and_approve(s, steps, on_failure="restore_power")
    job = run(s.plan_apply(pid))
    assert job["status"] == "failed" and f.vms["ubuntu-a"][0] == "poweroff"              # VM returned to its original state.
    assert "restore: shutdown" in s.jobs[job["id"]]["restore"]


def test_unverified_action_fails_the_step_unless_explicitly_allowed(tmp_path):
    s = svc(tmp_path)                                                                   # Fake VBox: "start" does not change the state.
    from conftest import FakeExecutor
    s2 = svc(tmp_path, FakeExecutor())
    pid = create_and_approve(s2, [{"op": "start"}])
    assert run(s2.plan_apply(pid))["status"] == "failed"
    pid = create_and_approve(s2, [{"op": "start", "allow_unverified": True}])
    assert run(s2.plan_apply(pid))["status"] == "done"


def test_background_job_and_one_plan_per_vm(tmp_path):
    f = StatefulVBox()
    s = svc(tmp_path, f)
    p1 = create_and_approve(s, [{"op": "start"}, {"op": "wait_state", "state": "running", "timeout_s": 5}, {"op": "sleep", "seconds": 1}])
    p2 = create_and_approve(s, [{"op": "start"}])

    async def main():
        started = await s.plan_apply(p1, background=True)
        with pytest.raises(VmloomError) as e:
            await s.plan_apply(p2, background=True)                                     # Same VM: rejected while p1 is running.
        assert "already running" in str(e.value)
        while s.job_status(started["job_id"])["status"] == "running":
            await asyncio.sleep(0.01)
        return s.job_status(started["job_id"])
    assert run(main())["status"] == "done"


def test_cancel_stops_between_steps(tmp_path):
    s = svc(tmp_path)
    pid = create_and_approve(s, [{"op": "start"}, {"op": "wait_state", "state": "paused", "timeout_s": 600}, {"op": "poweroff", "force": True}])
    ticks = {"n": 0, "jid": None}

    async def sleeper(_):
        ticks["n"] += 1
        if ticks["n"] == 3:
            s.job_cancel(ticks["jid"])
        await asyncio.sleep(0)
    s._sleep = sleeper

    async def main():
        started = await s.plan_apply(pid, background=True)
        ticks["jid"] = started["job_id"]
        while s.job_status(ticks["jid"])["status"] == "running":
            await asyncio.sleep(0.01)
        return s.job_status(ticks["jid"])
    j = run(main())
    assert j["status"] == "failed" and "Cancelled" in j["error"] and [x["op"] for x in j["steps"]] == ["start", "wait_state"]


def test_ids_cannot_escape_the_plans_folder(tmp_path):
    s = svc(tmp_path)
    for bad in ("../../etc/passwd", "p-../x", "p-zzzzzzzzzzzz", "", "p-0123456789ab/../x"):
        with pytest.raises(VmloomError):
            s.plan_show(bad)


def test_ai_in_code_mode_can_prepare_but_never_approve_or_apply_unapproved(tmp_path):
    s = svc(tmp_path)
    s.cfg.sandbox = "builtin"
    code = '''
r = await call_tool("plan_create", {"vm": ["ubuntu-a", "debian-a"], "title": "t",
    "steps": [{"op": "start", "vm": "ubuntu-a"}, {"op": "start", "vm": "debian-a"}]})
out = {"id": r["plan_id"], "approved": r["approved"], "targets": r["targets"]}
try:
    await call_tool("plan_apply", {"plan_id": r["plan_id"]})
    out["applied"] = True
except Exception as e:
    out["applied"] = False
out
'''
    async def go():
        async with Client(create_server(s)) as c:
            names = [t.name for t in await c.list_tools()]
            r = await c.call_tool("execute", {"code": code})
            return r.data if r.data is not None else json.loads(r.content[0].text)
    res = run(go())
    assert res["approved"] is False and res["applied"] is False and len(res["targets"]) == 2
    assert s.executor.mutating == []
    import vmloom.server as srv, inspect
    assert "plan_approve" not in inspect.getsource(srv)                                     # No approval tool exists.
