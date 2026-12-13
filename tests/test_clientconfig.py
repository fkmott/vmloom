import json
from typer.testing import CliRunner
from vmloom import clientconfig as cc, cli

runner = CliRunner()


def test_create_vscode_file_with_three_entries(tmp_path):
    res = cc.add("vscode", tmp_path)
    assert res.status == "created" and res.path == tmp_path / ".vscode" / "mcp.json"
    data = json.loads(res.path.read_text(encoding="utf-8"))
    assert set(data["servers"]) == {"vmloom-read", "vmloom-exec", "vmloom-full"}
    for mode in ("read", "exec", "full"):
        e = data["servers"][f"vmloom-{mode}"]
        assert e["type"] == "stdio" and e["args"] == ["-m", "vmloom", "serve"] and e["env"]["VMLOOM_MODE"] == mode


def test_portable_format_uses_mcpServers_without_type(tmp_path):
    res = cc.add("portable", tmp_path)
    data = json.loads(res.path.read_text(encoding="utf-8"))
    assert "mcpServers" in data and "type" not in data["mcpServers"]["vmloom-exec"]


def test_existing_servers_are_kept_and_backup_made(tmp_path):
    p = tmp_path / ".vscode" / "mcp.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"servers": {"other": {"command": "x"}}, "inputs": [1]}), encoding="utf-8")
    res = cc.add("vscode", tmp_path)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert res.status == "updated" and res.backup and res.backup.exists()
    assert "other" in data["servers"] and data["inputs"] == [1] and "vmloom-full" in data["servers"]
    assert json.loads(res.backup.read_text(encoding="utf-8"))["servers"].keys() == {"other"}


def test_file_with_comments_is_never_touched(tmp_path):
    p = tmp_path / ".vscode" / "mcp.json"
    p.parent.mkdir()
    original = '{\n  // my servers\n  "servers": {}\n}\n'
    p.write_text(original, encoding="utf-8")
    res = cc.add("vscode", tmp_path)
    assert res.status == "unreadable" and p.read_text(encoding="utf-8") == original


def test_remove_only_removes_ours(tmp_path):
    p = tmp_path / ".vscode" / "mcp.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"servers": {"other": {"command": "x"}}}), encoding="utf-8")
    cc.add("vscode", tmp_path)
    res = cc.remove("vscode", tmp_path)
    assert res.status == "removed" and set(res.names) == {"vmloom-read", "vmloom-exec", "vmloom-full"}
    assert list(json.loads(p.read_text(encoding="utf-8"))["servers"]) == ["other"]
    assert cc.remove("vscode", tmp_path).status == "nothing"


def test_custom_config_path_is_forwarded(tmp_path):
    res = cc.add("vscode", tmp_path, config_path=tmp_path / "c.yaml")
    data = json.loads(res.path.read_text(encoding="utf-8"))
    assert data["servers"]["vmloom-read"]["env"]["VMLOOM_CONFIG"] == str(tmp_path / "c.yaml")


def test_cli_client_add_and_remove_with_french_aliases(tmp_path):
    env = {"VMLOOM_CONFIG": str(tmp_path / "config.yaml")}
    r = runner.invoke(cli.app, ["client", "ajouter", "--dir", str(tmp_path)], env=env)
    assert r.exit_code == 0 and (tmp_path / ".vscode" / "mcp.json").exists()
    r = runner.invoke(cli.app, ["client", "retirer", "--dir", str(tmp_path)], env=env)
    assert r.exit_code == 0 and "vmloom-read" in r.output


def test_installer_creates_client_file_non_interactively(tmp_path):
    env = {"VMLOOM_CONFIG": str(tmp_path / "config.yaml")}
    r = runner.invoke(cli.app, ["init", "--yes", "--plain", "--no-test", "--client", "vscode",
                                "--client-dir", str(tmp_path / "proj")], env=env)
    assert r.exit_code == 0, r.output
    data = json.loads((tmp_path / "proj" / ".vscode" / "mcp.json").read_text(encoding="utf-8"))
    assert set(data["servers"]) == {"vmloom-read", "vmloom-exec", "vmloom-full"}


def test_new_targets_cursor_and_claude_desktop(tmp_path, monkeypatch):
    import json
    from vmloom import clientconfig as cc
    monkeypatch.setattr(cc.Path, "home", classmethod(lambda c: tmp_path / "home"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    proj = tmp_path / "proj"; proj.mkdir()
    r = cc.add("cursor", proj)
    assert r.path == proj / ".cursor" / "mcp.json"
    data = json.loads(r.path.read_text())
    assert set(data["mcpServers"]) == set(cc.NAMES.values())
    assert "type" not in data["mcpServers"]["vmloom-read"]
    g = cc.add("cursor-global", proj)
    assert g.path == tmp_path / "home" / ".cursor" / "mcp.json"
    d = cc.add("claude-desktop", proj)           # The current directory is ignored.
    assert "claude_desktop_config.json" in d.path.name and str(proj) not in str(d.path)
    assert cc.remove("claude-desktop", proj).status == "removed"
