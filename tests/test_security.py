import asyncio, json
import pytest
from typer.testing import CliRunner

from conftest import FakeExecutor, make_service
from vmloom import cli, config as cfgmod
from vmloom.config import Config
from vmloom.errors import ConfigError, PolicyError, VmloomError

runner = CliRunner()


def write_cfg(tmp_path, mode="read", extra=""):
    p = tmp_path / "config.yaml"
    p.write_text(f"mode: {mode}\n{extra}", encoding="utf-8")
    return p


def no_system(tmp_path):
    return tmp_path / "no-policy.yaml"


# ---- ceiling: the environment and --mode can only LOWER it --------------------
def test_env_cannot_raise_above_ceiling(tmp_path):
    p = write_cfg(tmp_path, "read")
    with pytest.raises(ConfigError) as e:
        Config.load(p, no_system(tmp_path), env={"VMLOOM_MODE": "exec"})
    assert "permissions --set exec" in str(e.value)


def test_env_can_lower(tmp_path):
    p = write_cfg(tmp_path, "exec")
    cfg = Config.load(p, no_system(tmp_path), env={"VMLOOM_MODE": "read"})
    assert (cfg.mode, cfg.mode_ceiling) == ("read", "exec")


def test_cli_mode_flag_cannot_raise(tmp_path, monkeypatch):
    p = write_cfg(tmp_path, "read")
    r = runner.invoke(cli.app, ["--mode", "full", "list"], env={"VMLOOM_CONFIG": str(p)})
    assert r.exit_code == 3 and "permissions --set" in r.output     # 3 = refused (documented exit code).


# ---- system policy (administrator) -------------------------------------------
def sys_policy(tmp_path, text):
    p = tmp_path / "policy.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_system_policy_caps_the_ceiling(tmp_path):
    p = write_cfg(tmp_path, "full")
    sp = sys_policy(tmp_path, "max_mode: read\n")
    cfg = Config.load(p, sp, env={})
    assert cfg.mode_ceiling == "read" and cfg.mode == "read"
    with pytest.raises(ConfigError):
        Config.load(p, sp, env={"VMLOOM_MODE": "exec"})


def test_system_policy_invalid_fails_closed(tmp_path):
    with pytest.raises(ConfigError):
        Config.load(write_cfg(tmp_path), sys_policy(tmp_path, "max_mode: root\n"), env={})
    with pytest.raises(ConfigError):
        Config.load(write_cfg(tmp_path), sys_policy(tmp_path, "max_mode: [unclosed\n"), env={})


def test_system_policy_allow_and_caps_apply(tmp_path, fake):
    p = write_cfg(tmp_path, "full")
    sp = sys_policy(tmp_path, "max_mode: full\nallow: ['ubuntu-*', 'prod-*']\nvm_caps:\n  'prod-*': read\n")
    cfg = Config.load(p, sp, env={})
    cfg.providers = {"virtualbox": {"enabled": True, "bin": "VBoxManage"}, "vmware": {"enabled": False}, "libvirt": {"enabled": False}}
    cfg.audit_log = None
    from vmloom.service import Service
    s = Service(cfg, fake)
    names = [v["name"] for v in asyncio.run(s.vm_list())["vms"]]
    assert sorted(names) == ["prod-db", "ubuntu-a"]                   # debian-a is hidden.
    with pytest.raises(PolicyError):
        asyncio.run(s.vm_start("prod-db"))                              # Restricted to read mode.
    asyncio.run(s.vm_start("ubuntu-a"))
    assert fake.mutating == ["VBoxManage startvm ubuntu-a --type headless"]


# ---- permissions --set ---------------------------------------------------------
def invoke_perm(tmp_path, args, tty=False, input=None, monkeypatch=None):
    monkeypatch.setattr(cli, "_is_tty", lambda: tty)
    monkeypatch.setattr(cfgmod, "system_policy_path", lambda: no_system(tmp_path))
    return runner.invoke(cli.app, ["permissions", *args], input=input,
                         env={"VMLOOM_CONFIG": str(tmp_path / "config.yaml")})


def test_raise_refused_without_terminal(tmp_path, monkeypatch):
    p = write_cfg(tmp_path, "read")
    r = invoke_perm(tmp_path, ["--set", "exec"], tty=False, monkeypatch=monkeypatch)
    assert r.exit_code == 1 and "mode: read" in p.read_text()


def test_raise_needs_typed_confirmation(tmp_path, monkeypatch):
    p = write_cfg(tmp_path, "read", "limits:\n  max_tool_calls: 50\n")
    r = invoke_perm(tmp_path, ["--set", "exec"], tty=True, input="nope\n", monkeypatch=monkeypatch)
    assert r.exit_code == 1 and "mode: read" in p.read_text()
    r = invoke_perm(tmp_path, ["--set", "exec"], tty=True, input="exec\n", monkeypatch=monkeypatch)
    assert r.exit_code == 0
    text = p.read_text()
    assert "mode: exec" in text and "max_tool_calls: 50" in text      # The rest of the file is unchanged.
    events = [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    change = [e for e in events if e.get("tool") == "permissions_set"]
    assert change and change[0]["from"] == "read" and change[0]["to"] == "exec" and change[0]["source"] == "cli"


def test_lowering_needs_no_confirmation(tmp_path, monkeypatch):
    p = write_cfg(tmp_path, "full")
    r = invoke_perm(tmp_path, ["--set", "read"], tty=False, monkeypatch=monkeypatch)
    assert r.exit_code == 0 and "mode: read" in p.read_text()


def test_raise_blocked_by_system_policy(tmp_path, monkeypatch):
    p = write_cfg(tmp_path, "read")
    sp = sys_policy(tmp_path, "max_mode: read\n")
    monkeypatch.setattr(cli, "_is_tty", lambda: True)
    monkeypatch.setattr(cfgmod, "system_policy_path", lambda: sp)
    r = runner.invoke(cli.app, ["permissions", "--set", "exec"], input="exec\n",
                      env={"VMLOOM_CONFIG": str(p)})
    assert r.exit_code == 1 and "mode: read" in p.read_text()


# ---- limite de modifications (Code Mode) ---------------------------------------
def test_mutation_rate_limit_and_window(fake):
    t = [0.0]
    s = make_service(fake, "exec", max_mutations_per_minute=2, clock=lambda: t[0])
    asyncio.run(s.vm_start("ubuntu-a"))
    asyncio.run(s.vm_start("ubuntu-a"))
    with pytest.raises(PolicyError):
        asyncio.run(s.vm_start("ubuntu-a"))
    asyncio.run(s.vm_start("ubuntu-a", dry_run=True))   # Dry runs do not count.
    asyncio.run(s.vm_list())                              # Neither do reads.
    t[0] = 61
    asyncio.run(s.vm_start("ubuntu-a"))                  # The approval window expired.


def test_audit_has_source_and_tty(fake, tmp_path):
    s = make_service(fake, "read", audit_log=tmp_path / "a.jsonl", source="cli", tty=True)
    asyncio.run(s.vm_list())
    ev = s.audit.tail(5)[0]
    assert ev["source"] == "cli" and ev["tty"] is True


@pytest.mark.parametrize("bad", ["--description", "-x", "", "a" * 65, "x;rm -rf /", "a\nb", "$(id)", "a|b"])
def test_snapshot_name_rejects_option_like_or_odd_values(fake, bad):
    with pytest.raises(VmloomError):
        asyncio.run(make_service(fake, "exec").snapshot_take("ubuntu-a", bad))
    assert fake.mutating == []


@pytest.mark.parametrize("good", ["avant-maj", "Snapshot 1", "v1.2 (test)", "base_ok"])
def test_snapshot_name_accepts_normal_values(fake, good):
    asyncio.run(make_service(fake, "exec").snapshot_take("ubuntu-a", good))
    assert fake.mutating and good in fake.mutating[-1].replace("'", "")


def test_unknown_provider_is_refused(fake):
    from vmloom.errors import NotFoundError
    with pytest.raises(NotFoundError):
        asyncio.run(make_service(fake, "read").vm_info("ubuntu-a", provider="evil"))
