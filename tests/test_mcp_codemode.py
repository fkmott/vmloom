import asyncio, json
from fastmcp import Client
from conftest import make_service
from vmloom.server import create_server


def _val(r):
    return r.data if r.data is not None else json.loads(r.content[0].text)


def go(svc, fn):
    async def main():
        async with Client(create_server(svc)) as c:
            return await fn(c)
    return asyncio.run(main())


def test_only_meta_tools_visible_in_code_mode(fake):
    names = go(make_service(fake), lambda c: _names(c))
    assert sorted(names) == ["execute", "get_schema", "search"]


async def _names(c):
    return [t.name for t in await c.list_tools()]


def test_direct_exposure_shows_all_tools(fake):
    svc = make_service(fake)
    svc.cfg.exposure = "direct"
    names = go(svc, lambda c: _names(c))
    assert "vm_start" in names and "execute" not in names


def test_script_chains_tools_and_is_guarded(fake):
    code = '''
vms = (await call_tool("vm_list", {"state": "poweroff"}))["vms"]
out = []
for v in vms:
    try:
        r = await call_tool("vm_start", {"vm": v["name"]})
        out.append(["started", v["name"]])
    except Exception as e:
        out.append(["blocked", v["name"]])
out
'''
    async def f(c):
        return _val(await c.call_tool("execute", {"code": code}))
    res = go(make_service(fake, "read"), f)
    assert all(x[0] == "blocked" for x in res) and len(res) == 2
    assert fake.mutating == []

    fake2 = type(fake)()
    res2 = go(make_service(fake2, "exec"), f)
    assert all(x[0] == "started" for x in res2)
    assert len(fake2.mutating) == 2


def test_script_dry_run(fake):
    code = '''
r = await call_tool("vm_start", {"vm": "ubuntu-a", "dry_run": True})
r
'''
    async def f(c):
        return _val(await c.call_tool("execute", {"code": code}))
    res = go(make_service(fake, "exec"), f)
    assert res["dry_run"] is True and fake.mutating == []


# ---- bac à sable : Monty bloqué (Windows) => interpréteur intégré --------------------------------
SCRIPT = '''
vms = (await call_tool("vm_list", {"state": "poweroff"}))["vms"]
out = []
for v in vms:
    try:
        await call_tool("vm_start", {"vm": v["name"]})
        out.append(["started", v["name"]])
    except Exception as e:
        out.append(["blocked", v["name"]])
out
'''


def run_script(svc):
    async def f(c):
        return _val(await c.call_tool("execute", {"code": SCRIPT}))
    return go(svc, f)


def test_builtin_sandbox_runs_the_same_scripts_and_is_guarded(fake):
    svc = make_service(fake, "read")
    svc.cfg.sandbox = "builtin"
    res = run_script(svc)
    assert all(x[0] == "blocked" for x in res) and svc.runtime["sandbox"] == "builtin"
    assert fake.mutating == []
    fake2 = type(fake)()
    svc2 = make_service(fake2, "exec")
    svc2.cfg.sandbox = "builtin"
    assert all(x[0] == "started" for x in run_script(svc2)) and len(fake2.mutating) == 2


def test_monty_blocked_by_windows_falls_back_automatically(fake, monkeypatch, capsys):
    from fastmcp.experimental.transforms import code_mode
    from vmloom import server

    async def blocked(self, *a, **k):
        raise RuntimeError("failed to spawn monty worker: monty.exe: application control policy blocked this file (os error 4551)")

    monkeypatch.setattr(code_mode.MontySandboxProvider, "run", blocked)
    monkeypatch.setattr(server, "_PROBE", None)
    svc = make_service(fake, "exec")                      # sandbox = auto (défaut)
    assert all(x[0] == "started" for x in run_script(svc))
    assert svc.runtime["sandbox"] == "builtin" and "4551" in svc.runtime["note"]
    assert "built-in interpreter" in capsys.readouterr().err   # prévenu sur stderr, jamais sur stdout (protocole MCP)
    monkeypatch.setattr(server, "_PROBE", None)


def test_monty_strict_mode_fails_clearly_when_blocked(fake, monkeypatch):
    import pytest
    from fastmcp.experimental.transforms import code_mode
    from vmloom import server
    from vmloom.errors import VmloomError

    async def blocked(self, *a, **k):
        raise RuntimeError("blocked")

    monkeypatch.setattr(code_mode.MontySandboxProvider, "run", blocked)
    monkeypatch.setattr(server, "_PROBE", None)
    svc = make_service(fake, "exec")
    svc.cfg.sandbox = "monty"
    with pytest.raises(VmloomError):
        create_server(svc)
    monkeypatch.setattr(server, "_PROBE", None)


def test_policy_show_reports_the_sandbox(fake):
    svc = make_service(fake, "read")
    svc.cfg.sandbox = "builtin"
    async def f(c):
        return _val(await c.call_tool("execute", {"code": 'await call_tool("policy_show", {})'}))
    res = go(svc, f)
    assert res["runtime"]["sandbox"] == "builtin" and res["ceiling"] == "read"
