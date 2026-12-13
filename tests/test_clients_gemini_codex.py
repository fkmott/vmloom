"""Gemini CLI (JSON) and Codex (TOML) formats, checked against their documentation but not in the applications."""
import json, tomllib
from vmloom import clientconfig as cc


def test_gemini_project_and_global(tmp_path, monkeypatch):
    monkeypatch.setattr(cc.Path, "home", classmethod(lambda c: tmp_path / "home"))
    r = cc.add("gemini", tmp_path)
    d = json.loads((tmp_path / ".gemini" / "settings.json").read_text())
    assert r.status == "created" and set(d["mcpServers"]) == {"vmloom-read", "vmloom-exec", "vmloom-full"}
    assert "type" not in d["mcpServers"]["vmloom-read"] and d["mcpServers"]["vmloom-read"]["args"] == ["-m", "vmloom", "serve"]
    cc.add("gemini-global", tmp_path)
    assert (tmp_path / "home" / ".gemini" / "settings.json").exists()


def test_gemini_keeps_other_settings(tmp_path):
    f = tmp_path / ".gemini" / "settings.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "x"}}}))
    cc.add("gemini", tmp_path)
    d = json.loads(f.read_text())
    assert d["theme"] == "dark" and "other" in d["mcpServers"] and "vmloom-full" in d["mcpServers"]


def test_codex_creates_valid_toml_with_longer_startup(tmp_path):
    r = cc.add("codex", tmp_path, python=r"C:\Users\A B\python.exe")
    d = tomllib.loads((tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8"))
    e = d["mcp_servers"]["vmloom-exec"]
    assert r.status == "created" and e["command"] == r"C:\Users\A B\python.exe" and e["args"] == ["-m", "vmloom", "serve"]
    assert e["env"]["VMLOOM_MODE"] == "exec" and e["startup_timeout_sec"] == 30


def test_codex_migrates_legacy_marker_and_can_remove_block(tmp_path):
    f = tmp_path / ".codex" / "config.toml"
    f.parent.mkdir()
    block = cc.toml_block().replace(cc._BEGIN, cc._LEGACY_BEGIN, 1)
    f.write_text('model = "x"\n\n' + block, encoding="utf-8")

    cc.add("codex", tmp_path)
    text = f.read_text(encoding="utf-8")
    assert cc._LEGACY_BEGIN not in text and text.count(cc._BEGIN) == 1
    assert cc.remove("codex", tmp_path).status == "removed"
    assert tomllib.loads(f.read_text(encoding="utf-8")) == {"model": "x"}


def test_codex_preserves_user_content_updates_in_place_and_removes(tmp_path):
    f = tmp_path / ".codex" / "config.toml"
    f.parent.mkdir()
    f.write_text('model = "x"\n\n[mcp_servers.autre]\ncommand = "npx"\nargs = ["-y", "z"]\n', encoding="utf-8")
    cc.add("codex", tmp_path)
    cc.add("codex", tmp_path)                                   # Idempotent: keep a single block.
    t = f.read_text(encoding="utf-8")
    assert t.count("[mcp_servers.vmloom-read]") == 1 and t.count("# >>> vmloom") == 1
    d = tomllib.loads(t)
    assert d["model"] == "x" and "autre" in d["mcp_servers"] and "vmloom-full" in d["mcp_servers"]
    r = cc.remove("codex", tmp_path)
    d2 = tomllib.loads(f.read_text(encoding="utf-8"))
    assert r.status == "removed" and d2["model"] == "x" and set(d2["mcp_servers"]) == {"autre"}


def test_codex_refuses_invalid_or_duplicate_toml(tmp_path):
    f = tmp_path / ".codex" / "config.toml"
    f.parent.mkdir()
    f.write_text("this is = not [valid", encoding="utf-8")
    assert cc.add("codex", tmp_path).status == "unreadable" and f.read_text(encoding="utf-8") == "this is = not [valid"
    f.write_text('[mcp_servers.vmloom-read]\ncommand = "mine"\n', encoding="utf-8")
    assert cc.add("codex", tmp_path).status == "unreadable"        # Leave manually created vmloom entries untouched.
