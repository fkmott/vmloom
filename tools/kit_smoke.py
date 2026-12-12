"""Test de fumée d'un kit (à lancer AVEC le Python du kit) : vérifie ce qu'un utilisateur ferait vraiment.
Usage : <python du kit> tools/kit_smoke.py <dossier du kit>"""
import asyncio, json, os, subprocess, sys
from pathlib import Path

kit = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(kit / "libs"))          # le client MCP du test tourne dans CE processus
py = sys.executable
env = {**os.environ, "PYTHONPATH": str(kit / "libs"), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
       "VMLOOM_CONFIG": str(kit / "data" / "config.yaml"), "VMLOOM_KIT_DIR": str(kit), "VMLOOM_LANG": "fr", "HOME": str(kit / "data")}
fails = []


def run(*args, expect=None, timeout=120, rcs=(0,)):
    r = subprocess.run([py, "-m", "vmloom", *args], env=env, capture_output=True, text=True, timeout=timeout)
    ok = r.returncode in rcs and (expect is None or expect in r.stdout + r.stderr)
    if not ok:
        fails.append(f"vmloom {' '.join(args)} -> rc={r.returncode} {(r.stderr or r.stdout)[-300:]}")
    return r


(kit / "data").mkdir(exist_ok=True)
run("init", "--yes", "--plain", "--no-test")
run("--help", expect="plan")
run("guide", expect="GUIDE")
run("expliquer", "VML-E001", expect="VT-x")
run("diagnostic", expect="fastmcp")
run("kit", "verify", expect="intact")
run("valider", expect="Résultat", rcs=(0, 1))          # 1 = un hyperviseur du poste hôte est en panne : sans lien avec le kit
r = subprocess.run([py, "-c", "import ssl, sqlite3, ctypes, asyncio, http.client, zlib, json"], env=env, capture_output=True, text=True)
if r.returncode:
    fails.append("stdlib: " + r.stderr[-200:])


async def mcp():
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    t = StdioTransport(command=py, args=["-m", "vmloom", "serve"], env={**env, "VMLOOM_MODE": "read", "VMLOOM_SANDBOX": "builtin"})
    async with Client(t) as c:
        names = sorted(x.name for x in await c.list_tools())
        res = await c.call_tool("execute", {"code": 'r = await call_tool("policy_show", {})\nr["mode"]'})
        if res.data is not None:
            return names, res.data
        txt = res.content[0].text
        try:
            return names, json.loads(txt)
        except ValueError:
            return names, txt
try:
    names, mode = asyncio.run(asyncio.wait_for(mcp(), 90))
    if names != ["execute", "get_schema", "search"] or mode != "read":
        fails.append(f"mcp: {names} {mode}")
except Exception as e:
    fails.append(f"mcp stdio: {type(e).__name__}: {str(e)[:300]}")
print("SMOKE", "FAIL" if fails else "OK")
for f in fails:
    print("  -", f)
sys.exit(1 if fails else 0)
