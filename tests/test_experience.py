import asyncio, io, json
from pathlib import Path
import pytest
from rich.console import Console
from typer.testing import CliRunner

from conftest import VBOX_ONLY
from test_validate import StatefulVBox, _nosleep
from vmloom import cli, skills as S
from vmloom.validate import run_validation

runner = CliRunner()


def go(tmp_path, fake, **kw):
    code = run_validation(tmp_path, "en", console=Console(file=io.StringIO(), width=160), executor=fake,
                          providers_cfg=VBOX_ONLY, sleep=_nosleep, wait_scale=0, **kw)
    return code, next(tmp_path.glob("valider-*"))


# ---- trial on one selected VM (no vmloom-test-* required) -------------------------------------------------------
def test_trial_on_chosen_vm_snapshots_first_and_touches_nothing_else(tmp_path):
    f = StatefulVBox()
    code, root = go(tmp_path, f, vm=["virtualbox:ubuntu-a"], yes=True)
    assert code == 0 and f.vms["ubuntu-a"][0] == "poweroff"                                # Returned to powered off.
    muts = f.mutating
    assert "snapshot ubuntu-a take" in muts[0]                                             # Safety net comes first.
    assert not any(x for x in muts if "debian-a" in x or "vmloom-test-1" in x or "prod" in x)
    steps = [s["name"] for s in json.loads((root / "reports" / "report.json").read_text())["steps"]]
    assert steps.index("snapshot_take") < steps.index("start")


def test_trial_refuses_a_running_vm_and_an_unknown_vm(tmp_path):
    f = StatefulVBox()
    go(tmp_path, f, vm=["virtualbox:debian-a"], yes=True)                                   # debian-a tourne
    assert f.mutating == []
    f2 = StatefulVBox()
    code, _ = go(tmp_path / "b", f2, vm=["virtualbox:ghost"], yes=True)
    assert f2.mutating == [] and code == 1


def test_trial_needs_the_exact_vm_name_typed(tmp_path, monkeypatch):
    answers = iter(["ubuntu"])                                                              # nom incomplet
    monkeypatch.setattr("rich.prompt.Prompt.ask", classmethod(lambda cls, *a, **k: next(answers)))
    f = StatefulVBox()
    go(tmp_path, f, vm=["virtualbox:ubuntu-a"], interactive=True)
    assert f.mutating == []
    answers = iter(["ubuntu-a"])
    monkeypatch.setattr("rich.prompt.Prompt.ask", classmethod(lambda cls, *a, **k: next(answers)))
    f = StatefulVBox()
    go(tmp_path / "ok", f, vm=["virtualbox:ubuntu-a"], interactive=True)
    assert f.mutating


def test_trial_reports_the_safety_snapshot_left_behind(tmp_path):
    buf = io.StringIO()
    run_validation(tmp_path, "en", console=Console(file=buf, width=200), executor=StatefulVBox(), providers_cfg=VBOX_ONLY,
                   sleep=_nosleep, wait_scale=0, vm=["virtualbox:ubuntu-a"], yes=True)
    assert "safety snapshot" in buf.getvalue() and "never deletes" in buf.getvalue()


# ---- skills VS Code ---------------------------------------------------------------------------------------------
def test_skills_are_valid_for_vscode_and_in_both_languages(tmp_path):
    for lang in ("fr", "en"):
        base = tmp_path / lang / ".github" / "skills"
        res = S.install(base, lang)
        assert len(res["written"]) == len(S.SKILLS) == 8
        for sk in S.SKILLS:
            text = (base / sk["name"] / "SKILL.md").read_text(encoding="utf-8")
            head = text.split("---")[1]
            assert f"name: {sk['name']}" in head and "description:" in head and "argument-hint:" in head   # Name matches directory.
            low = text.lower()
            assert len(sk["name"]) <= 64 and "status=verified" in low and ("password" in low or "mot de passe" in low)


def test_skills_never_overwrite_unless_forced(tmp_path):
    base = tmp_path / "skills"
    S.install(base, "fr")
    (base / "vm-list" / "SKILL.md").write_text("MINE")
    res = S.install(base, "fr")
    assert "vm-list" in res["skipped"] and (base / "vm-list" / "SKILL.md").read_text() == "MINE"
    S.install(base, "fr", force=True)
    assert (base / "vm-list" / "SKILL.md").read_text() != "MINE"


def test_skills_tell_the_ai_it_cannot_approve_plans():
    plan = next(sk for sk in S.SKILLS if sk["name"] == "vm-change-plan")
    assert "CANNOT approve" in plan["body"]["en"] and "NE POUVEZ PAS" in plan["body"]["fr"]


def test_skills_cli_install(tmp_path):
    r = runner.invoke(cli.app, ["skills", "installer", "--dir", str(tmp_path)], env={"VMLOOM_CONFIG": str(tmp_path / "c.yaml")})
    assert r.exit_code == 0 and (tmp_path / ".github" / "skills" / "vm-diagnose" / "SKILL.md").exists()


# ---- guide + plans CLI ------------------------------------------------------------------------------------------------
def test_guide_prints_in_both_languages():
    from vmloom.guide import GUIDE
    assert "VOIR" in GUIDE["fr"] and "vmloom essai" in GUIDE["fr"] and "vmloom trial" in GUIDE["en"]
    r = runner.invoke(cli.app, ["guide"])
    assert r.exit_code == 0 and "vmloom" in r.output


def test_plan_approval_is_terminal_only_and_needs_the_plan_id_typed(tmp_path, monkeypatch):
    from test_plans import svc as plan_svc
    s = plan_svc(tmp_path)
    pid = asyncio.run(s.plan_create("ubuntu-a", "m", [{"op": "start"}]))["plan_id"]
    env = {"VMLOOM_CONFIG": str(tmp_path / "config.yaml")}
    (tmp_path / "config.yaml").write_text("mode: exec\n")
    monkeypatch.setattr(cli, "_is_tty", lambda: False)
    r = runner.invoke(cli.app, ["plan", "approve", pid], env=env)
    assert r.exit_code == 1 and not s._store().load_plan(pid)["approved"]
    monkeypatch.setattr(cli, "_is_tty", lambda: True)
    r = runner.invoke(cli.app, ["plan", "approve", pid], input="wrong\n", env=env)
    assert r.exit_code == 1 and not s._store().load_plan(pid)["approved"]
    r = runner.invoke(cli.app, ["plan", "approuver", pid], input=pid + "\n", env=env)
    assert r.exit_code == 0 and s._store().load_plan(pid)["approved"]["by"] == "human-tty"
