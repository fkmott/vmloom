import io, json
import yaml
from rich.console import Console
from typer.testing import CliRunner

from conftest import FakeExecutor, VBOX_ONLY
from vmloom import cli, installer
from vmloom.i18n import state_label

runner = CliRunner()


def test_state_labels():
    assert state_label("poweroff", "fr") == "éteinte" and state_label("poweroff", "en") == "poweroff"


def test_installer_non_interactive(tmp_path):
    cfg = tmp_path / "config.yaml"
    for name in ("init", "installer"):
        cfg.unlink(missing_ok=True)
        r = runner.invoke(cli.app, [name, "--yes", "--plain", "--no-test"], env={"VMLOOM_CONFIG": str(cfg)})
        assert r.exit_code == 0, r.output
        data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        assert data["mode"] == "read" and "virtualbox" in data["providers"] and "vmware" in data["providers"]
        snip = json.loads((tmp_path / "mcp-snippet.json").read_text(encoding="utf-8"))
        assert set(snip["servers"]) == {"vmloom-read", "vmloom-exec", "vmloom-full"}
        assert snip["servers"]["vmloom-exec"]["args"] == ["-m", "vmloom", "serve"]
        assert snip["servers"]["vmloom-exec"]["env"]["VMLOOM_MODE"] == "exec"
        assert "VMLOOM_CONFIG" in snip["servers"]["vmloom-read"]["env"]    # Non-default config path is forwarded.


def test_plain_mode_has_no_banner(tmp_path):
    r = runner.invoke(cli.app, ["init", "--yes", "--plain", "--no-test"],
                      env={"VMLOOM_CONFIG": str(tmp_path / "c.yaml")})
    assert "/ /___" not in r.output and "vmloom v" in r.output


def test_installer_keeps_existing_config(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("mode: exec\n", encoding="utf-8")
    r = runner.invoke(cli.app, ["init", "--yes", "--plain", "--no-test"], env={"VMLOOM_CONFIG": str(cfg)})
    assert r.exit_code == 0 and cfg.read_text(encoding="utf-8") == "mode: exec\n"


def test_interactive_flow_selects_and_protects(tmp_path, monkeypatch):
    answers = iter(["en", "choose", "1,2", "2", "exec", "copy"])       # Language, visibility, visible and protected VMs, mode, MCP file.
    monkeypatch.setattr("rich.prompt.Prompt.ask", classmethod(lambda cls, *a, **k: next(answers)))
    cfg = tmp_path / "config.yaml"
    buf = io.StringIO()
    console = Console(file=buf, width=100, force_terminal=False, highlight=False)
    installer.run_installer(
        "en", console=console, executor=FakeExecutor(), config_path=cfg, interactive=True,
        probe_providers=VBOX_ONLY, detect=lambda: [("VirtualBox", "ok", "7.2.22"), ("VMware", "missing", "")])
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert data["mode"] == "exec"
    assert len(data["policy"]["allow"]) == 2                       # 2 of 3 VMs are visible.
    assert list(data["policy"]["vms"].values()) == ["read"]       # One VM is protected.
    out = buf.getvalue()
    assert "[1/6]" in out and "[6/6]" in out and "Self-test passed" in out


def test_ascii_fallback_symbols():
    class C:  # Console whose encoding cannot display ✔.
        encoding = "ascii"
    assert installer.symbols(C())["ok"] == "[OK]"


def test_parse_numbers():
    assert installer.parse_numbers("1, 3", 3) == [1, 3]
    assert installer.parse_numbers("", 3) == []
    assert installer.parse_numbers("4", 3) is None and installer.parse_numbers("a", 3) is None


def test_uninstall_keeps_audit_unless_purged(tmp_path, monkeypatch):
    cfgp = tmp_path / "vm" / "config.yaml"
    cfgp.parent.mkdir()
    cfgp.write_text(f"mode: read\naudit_log: {tmp_path / 'vm' / 'audit.jsonl'}\n")
    (cfgp.parent / "mcp-snippet.json").write_text("{}")
    (cfgp.parent / "audit.jsonl").write_text("{}\n")
    monkeypatch.setenv("VMLOOM_CONFIG", str(cfgp))
    c = Console(file=io.StringIO(), width=100)
    installer.run_uninstaller("en", yes=True, console=c)
    assert not cfgp.exists() and (cfgp.parent / "audit.jsonl").exists()
    cfgp.write_text("mode: read\n")
    installer.run_uninstaller("en", yes=True, purge=True, console=c)
    assert not (cfgp.parent / "audit.jsonl").exists()


def test_first_run_hint(tmp_path):
    r = runner.invoke(cli.app, ["list"], env={"VMLOOM_CONFIG": str(tmp_path / "nope.yaml")})
    assert "vmloom installer" in r.output or "vmloom init" in r.output
