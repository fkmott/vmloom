import asyncio, hashlib, json, os, shutil, ssl, subprocess, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

from conftest import make_service
from vmloom.errors import AmbiguousError, ExecError, HintedExecError, NotFoundError, StateError, VmloomError
from vmloom.executor import Command, HANDLERS, Result, SubprocessExecutor
from vmloom.providers.proxmox import ProxmoxProvider, fingerprint_ok, map_state, valid_url

RES = [
    {"type": "qemu", "vmid": 100, "name": "web", "node": "pve", "status": "running", "maxmem": 2147483648, "maxcpu": 2},
    {"type": "qemu", "vmid": 101, "name": "db", "node": "pve", "status": "stopped"},
    {"type": "qemu", "vmid": 9000, "name": "tmpl", "node": "pve", "status": "stopped", "template": 1},
    {"type": "lxc", "vmid": 200, "name": "ct", "node": "pve", "status": "running"},
    {"type": "storage", "id": "storage/pve/local"},
]
CFG = {"memory": "2048", "cores": 2, "sockets": 1, "ostype": "l26", "net0": "virtio=AA:BB:CC:DD:EE:FF,bridge=vmbr0,firewall=1",
       "scsi0": "local-lvm:vm-100-disk-0,size=32G", "ide2": "local:iso/debian.iso,media=cdrom,size=600M"}


class FakePVE:
    def __init__(self):
        self.state = {100: "running", 101: "stopped", 102: "stopped"}
        self.snaps = {100: ["current"], 101: ["current"], 102: ["current"]}
        self.calls = []

    async def run(self, cmd: Command):
        self.calls.append(cmd)
        method, path, form = cmd.args[0], cmd.args[1], json.loads(cmd.args[2])
        if path == "/cluster/resources":
            return Result(json.dumps({"data": RES}))
        vmid = int(path.split("/qemu/")[1].split("/")[0]) if "/qemu/" in path else None
        if path.endswith("/status/current"):
            q = self.state[vmid]
            return Result(json.dumps({"data": {"status": "running" if q in ("running", "paused") else "stopped", "qmpstatus": q}}))
        if path.endswith("/config"):
            return Result(json.dumps({"data": CFG}))
        if path.endswith("/snapshot") and method == "GET":
            return Result(json.dumps({"data": [{"name": n} for n in self.snaps[vmid]]}))
        if path.endswith("/snapshot") and method == "POST":
            self.snaps[vmid].insert(0, form["snapname"])
        else:
            op = path.rsplit("/", 1)[1]
            self.state[vmid] = {"start": "running", "shutdown": "stopped", "stop": "stopped", "suspend": "suspended" if form.get("todisk") else "paused", "resume": "running"}[op]
        return Result(json.dumps({"data": "UPID:pve:0001:task"}))

    @property
    def posts(self):
        return [(c.args[1], json.loads(c.args[2])) for c in self.calls if c.mutating]


def svc(fake, mode="exec"):
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False}, "libvirt": {"enabled": False},
             "hyperv": {"enabled": False},
             "proxmox": {"enabled": True, "url": "https://pve.lan:8006", "token_id": "root@pam!vmloom"}}
    return make_service(fake, mode, providers=provs)


def run(c):
    return asyncio.run(c)


def test_list_skips_templates_containers_and_other_resources():
    states = {v["name"]: v["state"] for v in run(svc(FakePVE()).vm_list())["vms"]}
    assert states == {"web": "running", "db": "poweroff"}


def test_info_is_parsed_from_config():
    v = run(svc(FakePVE()).vm_info("web"))["vm"]
    assert (v["ram_mb"], v["cpus"], v["os"]) == (2048, 2, "l26")
    assert v["adapters"] == [{"adapter": 1, "type": "virtio", "network": "vmbr0"}]
    assert v["disks"] == ["local-lvm:vm-100-disk-0"] and v["local"] is False and v["files"] == []
    assert run(svc(FakePVE()).vm_info("101"))["vm"]["name"] == "db"          # par vmid


def test_actions_use_the_right_routes_and_are_verified():
    f = FakePVE()
    s = svc(f)
    assert run(s.vm_start("db"))["status"] == "verified"
    assert run(s.vm_pause("web"))["after"] == {"state": "paused"}
    assert run(s.vm_resume("web"))["status"] == "verified"
    assert run(s.vm_save_state("web"))["after"] == {"state": "saved"}
    assert run(s.snapshot_take("web", "avant-maj"))["status"] == "verified"
    assert f.posts == [("/nodes/pve/qemu/101/status/start", {}), ("/nodes/pve/qemu/100/status/suspend", {}),
                       ("/nodes/pve/qemu/100/status/resume", {}),
                       ("/nodes/pve/qemu/100/status/suspend", {"todisk": "1"}),
                       ("/nodes/pve/qemu/100/snapshot", {"snapname": "avant-maj", "vmstate": "0"})]


def test_state_rules_and_dry_run_and_duplicates():
    f = FakePVE()
    with pytest.raises(StateError):
        run(svc(f).vm_start("web"))
    res = run(svc(f).vm_start("db", dry_run=True))
    assert res["status"] == "planned" and f.posts == []
    RES.append({"type": "qemu", "vmid": 102, "name": "web", "node": "pve", "status": "stopped"})
    try:
        with pytest.raises(AmbiguousError):
            run(svc(FakePVE()).vm_start("web"))
        run(svc(FakePVE()).vm_start("102", dry_run=True))                      # The VM ID resolves the ambiguity.
    finally:
        RES.pop()


def test_map_state_and_url_and_fingerprint_helpers():
    assert map_state({"qmpstatus": "suspended"}) == "saved" and map_state({"status": "stopped"}) == "poweroff"
    assert valid_url("https://pve.lan:8006") and valid_url("https://10.0.0.5") and not valid_url("http://pve:8006")
    assert not valid_url("https://user:pw@pve:8006") and not valid_url("https://pve/ evil")
    with pytest.raises(VmloomError):
        ProxmoxProvider(FakePVE(), {"url": "http://pve:8006"})
    assert fingerprint_ok(b"abc", hashlib.sha256(b"abc").hexdigest()) and \
        fingerprint_ok(b"abc", ":".join(hashlib.sha256(b"abc").hexdigest().upper()[i:i + 2] for i in range(0, 64, 2)))
    assert not fingerprint_ok(b"abc", "00" * 32)


def test_available_needs_url_token_id_and_secret_env(monkeypatch):
    opts = {"url": "https://pve:8006", "token_id": "root@pam!t", "token_env": "VMLOOM_TEST_PVE"}
    monkeypatch.delenv("VMLOOM_TEST_PVE", raising=False)
    assert ProxmoxProvider(FakePVE(), opts).available() is False
    monkeypatch.setenv("VMLOOM_TEST_PVE", "s3cr3t")
    assert ProxmoxProvider(FakePVE(), opts).available() is True
    assert ProxmoxProvider(FakePVE(), {}).available() is False


def test_only_allowlisted_routes_and_fields_can_be_sent():
    p = ProxmoxProvider(FakePVE(), {"url": "https://pve:8006", "token_id": "t"})
    for bad in ("/nodes/pve/qemu/100/agent/exec", "/access/ticket", "/nodes/pve/qemu/100/status/../../x",
                "/nodes/pve/execute", "/storage"):
        with pytest.raises(ExecError):
            run(p._handle(Command(p.bin, ("POST", bad, "{}"))))
    with pytest.raises(ExecError):
        run(p._handle(Command(p.bin, ("DELETE", "/nodes/pve/qemu/100/snapshot", "{}"))))


def test_secret_never_appears_in_commands_or_records(monkeypatch):
    monkeypatch.setenv("VMLOOM_TEST_PVE", "TOP-SECRET-VALUE")
    f = FakePVE()
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False}, "libvirt": {"enabled": False}, "hyperv": {"enabled": False},
             "proxmox": {"enabled": True, "url": "https://pve:8006", "token_id": "root@pam!t", "token_env": "VMLOOM_TEST_PVE"}}
    run(make_service(f, "exec", providers=provs).vm_start("db"))
    assert "TOP-SECRET-VALUE" not in json.dumps([[c.bin, list(c.args), list(c.env)] for c in f.calls])


# ---- real HTTPS layer: local self-signed server -----------------------------------------------------------
openssl = pytest.mark.skipif(not shutil.which("openssl"), reason="openssl absent")


@pytest.fixture
def pve_server(tmp_path):
    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
                    "-subj", "/CN=localhost", "-days", "1", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
                   check=True, capture_output=True)
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            seen["auth"], seen["path"] = self.headers.get("Authorization"), self.path
            if self.headers.get("Authorization", "").endswith("=BAD"):
                body, code = b'{"data":null}', 401
            else:
                body, code = json.dumps({"data": [r for r in RES if r.get("type") == "qemu"]}).encode(), 200
            self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(crt), str(key))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    der = ssl.PEM_cert_to_DER_cert(crt.read_text())
    yield {"port": srv.server_address[1], "fp": hashlib.sha256(der).hexdigest(), "seen": seen, "crt": str(crt)}
    srv.shutdown()


def real_svc(port, **extra):
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False}, "libvirt": {"enabled": False}, "hyperv": {"enabled": False},
             "proxmox": {"enabled": True, "url": f"https://127.0.0.1:{port}", "token_id": "root@pam!vmloom",
                         "token_env": "VMLOOM_TEST_PVE", **extra}}
    from vmloom.config import Config
    from vmloom.service import Service
    return Service(Config(mode="read", providers=provs, audit_log=None), SubprocessExecutor())


@openssl
def test_real_https_with_pinned_fingerprint_sends_the_token_header(pve_server, monkeypatch):
    monkeypatch.setenv("VMLOOM_TEST_PVE", "SECRETVALUE")
    res = run(real_svc(pve_server["port"], fingerprint=pve_server["fp"]).vm_list())
    assert res["errors"] == [] and {v["name"] for v in res["vms"]} == {"web", "db"}
    assert pve_server["seen"]["auth"] == "PVEAPIToken=root@pam!vmloom=SECRETVALUE"
    assert pve_server["seen"]["path"] == "/api2/json/cluster/resources"


@openssl
def test_real_https_rejects_wrong_fingerprint_and_unknown_certificates(pve_server, monkeypatch):
    monkeypatch.setenv("VMLOOM_TEST_PVE", "SECRETVALUE")
    bad = run(real_svc(pve_server["port"], fingerprint="00" * 32).vm_list())
    assert bad["errors"] and "fingerprint mismatch" in bad["errors"][0]["error"] and "VML-E023" in bad["errors"][0]["issues"]
    default = run(real_svc(pve_server["port"]).vm_list())                     # Self-signed certificate with no trust configured.
    assert default["errors"] and "VML-E023" in default["errors"][0]["issues"]
    ok = run(real_svc(pve_server["port"], ca_file=pve_server["crt"]).vm_list())   # Accepted when the CA is provided.
    assert ok["errors"] == [] and len(ok["vms"]) == 2


@openssl
def test_real_https_401_is_explained(pve_server, monkeypatch):
    monkeypatch.setenv("VMLOOM_TEST_PVE", "BAD")
    res = run(real_svc(pve_server["port"], fingerprint=pve_server["fp"]).vm_list())
    assert "VML-E022" in res["errors"][0]["issues"] and "token" in res["errors"][0]["hint"].lower()
