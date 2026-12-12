import asyncio
import pytest
from conftest import make_service
from vmloom.errors import VmloomError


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


def test_code_mode_script_hits_rate_limit(fake):
    import json
    from fastmcp import Client
    from vmloom.server import create_server
    s = make_service(fake, "exec", max_mutations_per_minute=2)
    code = """
out = []
for i in range(4):
    try:
        await call_tool("vm_start", {"vm": "ubuntu-a"})
        out.append("ok")
    except Exception:
        out.append("blocked")
out
"""
    async def go():
        async with Client(create_server(s)) as c:
            r = await c.call_tool("execute", {"code": code})
            return r.data if r.data is not None else json.loads(r.content[0].text)
    assert asyncio.run(go()) == ["ok", "ok", "blocked", "blocked"]
    assert len(fake.mutating) == 2
