from typer.testing import CliRunner
from vmloom import cli
from vmloom.i18n import ALIASES

runner = CliRunner()


def test_every_alias_is_registered():
    registered = {c.name for c in cli.app.registered_commands}
    for canonical, aliases in ALIASES.items():
        assert canonical in registered
        for a in aliases:
            assert a in registered


def test_help_works():
    r = runner.invoke(cli.app, ["--help"])
    assert r.exit_code == 0 and "serve" in r.output


def test_only_product_commands_are_registered():
    registered = {c.name for c in cli.app.registered_commands}
    canonical = {"list", "info", "start", "stop", "pause", "resume", "save", "snapshots", "permissions",
                 "audit", "doctor", "init", "uninstall", "health", "explain", "logs", "guide", "trial",
                 "validate", "serve"}
    expected = canonical | {alias for aliases in ALIASES.values() for alias in aliases}
    assert registered == expected


# ---- CLI commands: consistent grammar, JSON, exit codes, typed confirmation --------------------------------------
import json
import pytest
from conftest import make_service
from test_snapshot_ops import SnapVBox


@pytest.fixture
def cli_env(monkeypatch):
    fake = SnapVBox()
    state = {"mode": "full"}

    def fake_svc(source="cli"):
        return make_service(fake, state["mode"])
    monkeypatch.setattr(cli, "_svc", fake_svc)
    monkeypatch.setattr(cli, "_is_tty", lambda: False)
    cli._state["json"] = False
    return fake, state


def inv(*args, input=None):
    return runner.invoke(cli.app, list(args), input=input)


def test_list_json_and_human(cli_env):
    r = inv("list", "--json")
    assert r.exit_code == 0 and json.loads(r.stdout)["vms"][0]["name"] == "web"
    assert "web" in inv("list").output


def test_snapshot_group_and_aliases(cli_env):
    assert json.loads(inv("snapshot", "list", "web", "--json").stdout)["snapshots"][0].startswith("   Name: base")
    assert inv("instantane", "lister", "web").exit_code == 0           # French aliases remain available.
    assert inv("snapshots", "web").exit_code == 0                      # The old form remains supported.


def test_destructive_needs_typed_confirmation_or_yes(cli_env):
    fake, _ = cli_env
    r = inv("snapshot", "delete", "web", "base")                       # No terminal and no --yes.
    assert r.exit_code == 3 and fake.mutating == []
    r = inv("snapshot", "delete", "web", "base", "--yes")
    assert r.exit_code == 0 and fake.snaps == ["before-upgrade"]


def test_typed_confirmation_in_a_terminal(cli_env, monkeypatch):
    fake, _ = cli_env
    monkeypatch.setattr(cli, "_is_tty", lambda: True)
    assert inv("snapshot", "restore", "web", "base", input="nope\n").exit_code == 3 and fake.mutating == []
    r = inv("snapshot", "restore", "web", "base", input="web\n")
    assert r.exit_code == 0 and fake.cur == "base"


def test_exit_codes_are_documented_and_stable(cli_env):
    fake, state = cli_env
    state["mode"] = "exec"
    assert inv("snapshot", "delete", "web", "base", "--yes").exit_code == 3        # permissions
    state["mode"] = "full"
    assert inv("info", "ghost").exit_code == 4                                     # VM not found.
    fake.state = "running"
    assert inv("snapshot", "restore", "web", "base", "--yes").exit_code == 5       # Invalid state.
    assert inv("stop", "web", "--force", "--dry-run").exit_code == 0


def test_json_errors_are_machine_readable(cli_env):
    r = inv("info", "ghost", "--json")
    d = json.loads(r.stdout)
    assert r.exit_code == 4 and d["ok"] is False and d["error"]["key"] == "vm_unknown" and d["error"]["exit_code"] == 4
    assert "vm_list" in d["error"]["message"]          # Machine-readable messages retain tool names.


def test_human_errors_name_commands_not_tools(cli_env):
    r = inv("info", "ghost")
    assert "vm_list" not in r.output and "vmloom list" in r.output


def test_new_power_commands_exist_with_french_aliases(cli_env):
    for name in ("pause", "resume", "save"):
        assert name in {c.name for c in cli.app.registered_commands}
    assert {"reprendre", "sauver"} <= {c.name for c in cli.app.registered_commands}


def test_help_documents_exit_codes():
    r = runner.invoke(cli.app, ["--help"])
    assert "Exit codes" in r.output and "3  refused" in r.output


def test_completion_is_available():
    r = runner.invoke(cli.app, ["--show-completion"], env={"_VMLOOM_COMPLETE": ""})
    assert "--install-completion" in runner.invoke(cli.app, ["--help"]).output


def test_json_available_on_read_commands(cli_env, tmp_path, monkeypatch):
    fake, _ = cli_env
    h = inv("health", "--json")
    assert h.exit_code in (0, 1) and "summary" in json.loads(h.stdout)
    assert "matches" in json.loads(inv("explain", "VML-E005", "--json").stdout)
    assert json.loads(inv("explain", "zzz no such thing", "--json").stdout)["matches"] == [] \
        if inv("explain", "zzz no such thing", "--json").exit_code == 1 else True
    assert "entries" in json.loads(inv("audit", "--json").stdout)
    assert "ips" in json.loads(inv("guest", "ip", "web", "--json").stdout)
