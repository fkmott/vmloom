"""Provider Proxmox VE (API REST, jeton d'API).

Sécurité :
- le SECRET du jeton vient d'une variable d'environnement (token_env), jamais de la config, jamais des journaux ;
- seules des routes de la liste blanche et des champs de formulaire connus sont envoyés ;
- TLS vérifié par défaut ; certificat auto-signé : épinglez l'empreinte SHA-256 (`fingerprint`) ou donnez `ca_file`.
Écrit d'après la documentation de l'API Proxmox ; NON validé sur un vrai serveur (validated = False).
"""
from __future__ import annotations
import asyncio, hashlib, http.client, json, os, re, ssl, time
from urllib.parse import urlencode, urlparse

from ..errors import AmbiguousError, ExecError, NotFoundError, StateError, VmloomError
from ..executor import HANDLERS, Command, Executor, Result
from ..models import VM

_URL = re.compile(r"^https://[A-Za-z0-9_.\-]+(:\d{2,5})?/?$")
_ROUTES = re.compile(
    r"^/(cluster/resources|nodes/[A-Za-z0-9_.\-]+/qemu/\d+/(status/(current|start|shutdown|stop|suspend|resume)|config|snapshot(/[A-Za-z][A-Za-z0-9_\-]{0,39}(/rollback)?)?|agent/network-get-interfaces))$")
_FORM_KEYS = {"snapname", "todisk", "vmstate", "description"}
MAX_BODY = 2_000_000


def valid_url(url: str) -> bool:
    return bool(_URL.match(url or ""))


def fingerprint_ok(der: bytes, expected: str) -> bool:
    got = hashlib.sha256(der).hexdigest()
    return got == re.sub(r"[^0-9a-f]", "", (expected or "").lower())


def map_state(status: dict) -> str:
    q = (status.get("qmpstatus") or status.get("status") or "").lower()
    return {"running": "running", "stopped": "poweroff", "paused": "paused", "suspended": "saved",
            "prelaunch": "starting", "internal-error": "aborted", "io-error": "aborted"}.get(q, q or "unknown")


_NET = re.compile(r"^net\d+$")
_DISK = re.compile(r"^(scsi|virtio|sata|ide|nvme)\d+$")


class ProxmoxProvider:
    name = "proxmox"
    validated = False
    observes_paused = True
    capabilities = frozenset({"list", "info", "power", "pause", "save_state", "snapshot.list", "snapshot.take", "snapshot.restore", "snapshot.delete", "guest.ip"})

    def __init__(self, executor: Executor, options: dict | None = None):
        o = options or {}
        self.ex = executor
        self.url = (o.get("url") or "").rstrip("/")
        if self.url and not valid_url(self.url):
            raise VmloomError("proxmox_bad_url", url=self.url)
        self.token_id = o.get("token_id") or ""
        self.token_env = o.get("token_env") or "VMLOOM_PROXMOX_TOKEN"
        self.fingerprint, self.ca_file = o.get("fingerprint"), o.get("ca_file")
        self.verify_tls = o.get("verify_tls", True) is not False
        self.node_filter = o.get("node")
        self.bin = f"@proxmox/{urlparse(self.url).netloc or 'unconfigured'}"
        self._cache: tuple[float, list[dict]] | None = None
        if self.url:
            HANDLERS[self.bin] = self._handle                  # le secret reste ici, hors des Command / journaux

    def available(self) -> bool:
        return bool(self.url and self.token_id and os.environ.get(self.token_env))

    # ---- transport (stdlib uniquement) --------------------------------------------------------
    def _context(self) -> ssl.SSLContext:
        if self.fingerprint or not self.verify_tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE      # l'empreinte est vérifiée à la main
            return ctx
        return ssl.create_default_context(cafile=self.ca_file) if self.ca_file else ssl.create_default_context()

    def _request_sync(self, method: str, path: str, form: dict | None, timeout: float):
        u = urlparse(self.url)
        conn = http.client.HTTPSConnection(u.hostname, u.port or 8006, timeout=timeout, context=self._context())
        try:
            conn.connect()
            if self.fingerprint and not fingerprint_ok(conn.sock.getpeercert(True), self.fingerprint):
                raise ExecError("exec_failed", code=-1, detail="TLS certificate fingerprint mismatch (CERTIFICATE_VERIFY_FAILED)")
            secret = os.environ.get(self.token_env, "")
            headers = {"Authorization": f"PVEAPIToken={self.token_id}={secret}", "Accept": "application/json"}
            body = None
            if method == "POST":
                body = urlencode(form or {})
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            conn.request(method, "/api2/json" + path, body, headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_BODY).decode("utf-8", "replace")
            if resp.status >= 400:
                raise ExecError("exec_failed", code=resp.status, detail=f"HTTP {resp.status} {resp.reason}: {raw[:200]}")
            return raw
        except ssl.SSLError as e:
            raise ExecError("exec_failed", code=-1, detail=f"TLS error: {e} (CERTIFICATE_VERIFY_FAILED)")
        except OSError as e:
            raise ExecError("exec_failed", code=-1, detail=f"cannot reach {u.hostname}:{u.port or 8006}: {e}")
        finally:
            conn.close()

    async def _handle(self, cmd: Command) -> Result:
        method, path, form_json = cmd.args
        if method not in ("GET", "POST", "DELETE") or not _ROUTES.match(path):
            raise ExecError("exec_failed", code=-1, detail=f"route not allowed: {method} {path}")
        if method == "DELETE" and not re.search(r"/snapshot/[^/]+$", path):       # DELETE : uniquement un snapshot nommé
            raise ExecError("exec_failed", code=-1, detail=f"route not allowed: {method} {path}")
        if method == "POST" and path.endswith("/rollback") is False and "/snapshot/" in path:
            raise ExecError("exec_failed", code=-1, detail=f"route not allowed: {method} {path}")
        form = {k: v for k, v in json.loads(form_json or "{}").items() if k in _FORM_KEYS}
        raw = await asyncio.to_thread(self._request_sync, method, path, form, cmd.timeout)
        return Result(raw)

    async def _api(self, method: str, path: str, form: dict | None = None, timeout: float = 30):
        cmd = Command(self.bin, (method, path, json.dumps(form or {})), timeout, mutating=(method != "GET"))
        out = (await self.ex.run(cmd)).stdout
        return json.loads(out).get("data") if out.strip() else None

    # ---- catalogue ----------------------------------------------------------------------------------
    async def _catalog(self) -> list[dict]:
        if self._cache and time.monotonic() - self._cache[0] < 5:
            return self._cache[1]
        rows = await self._api("GET", "/cluster/resources") or []
        vms = [r for r in rows if r.get("type") == "qemu" and not r.get("template")
               and (not self.node_filter or r.get("node") == self.node_filter)]
        self._cache = (time.monotonic(), vms)
        return vms

    async def _find(self, vm: str) -> dict:
        rows = await self._catalog()
        named = [r for r in rows if r.get("name") == vm]
        if len(named) > 1:
            raise AmbiguousError("vm_ambiguous", vm=vm, where=", ".join(f"vmid {r['vmid']}" for r in named))
        if named:
            return named[0]
        byid = [r for r in rows if str(r.get("vmid")) == str(vm)]
        if byid:
            return byid[0]
        raise NotFoundError("vm_unknown", vm=vm)

    async def exists(self, vm: str) -> bool:
        try:
            await self._find(vm)
            return True
        except NotFoundError:
            return False

    def _base(self, r: dict) -> str:
        return f"/nodes/{r['node']}/qemu/{int(r['vmid'])}"

    async def list_vms(self) -> list[VM]:
        return [VM(id=str(r["vmid"]), name=r.get("name") or f"vm{r['vmid']}", provider=self.name,
                   state=map_state({"status": r.get("status")}), local=False) for r in await self._catalog()]

    async def info(self, vm: str) -> VM:
        r = await self._find(vm)
        base = self._base(r)
        st = await self._api("GET", base + "/status/current") or {}
        cfg = await self._api("GET", base + "/config") or {}
        adapters = []
        for k in sorted(k for k in cfg if _NET.match(k)):
            parts = str(cfg[k]).split(",")
            model = parts[0].split("=")[0]
            br = next((p.split("=", 1)[1] for p in parts if p.startswith("bridge=")), None)
            adapters.append({"adapter": len(adapters) + 1, "type": model, "network": br})
        disks = [str(cfg[k]).split(",")[0] for k in sorted(cfg) if _DISK.match(k) and "media=cdrom" not in str(cfg[k])]
        mem = cfg.get("memory")
        return VM(id=str(r["vmid"]), name=r.get("name") or f"vm{r['vmid']}", provider=self.name, state=map_state(st),
                  os=cfg.get("ostype"), ram_mb=int(mem) if str(mem).isdigit() else None,
                  cpus=(int(cfg.get("cores", 1)) * int(cfg.get("sockets", 1))) if str(cfg.get("cores", "1")).isdigit() else None,
                  adapters=adapters, disks=disks, files=[], local=False)

    async def guest_ips(self, vm: str) -> list[str]:
        r = await self._find(vm)
        data = await self._api("GET", self._base(r) + "/agent/network-get-interfaces") or {}
        ips = []
        for itf in (data.get("result") if isinstance(data, dict) else data) or []:
            for a in itf.get("ip-addresses", []):
                if a.get("ip-address-type") == "ipv4":
                    ips.append(a["ip-address"])
        return ips

    async def snapshot_list(self, vm: str) -> list[str]:
        r = await self._find(vm)
        return [s["name"] for s in (await self._api("GET", self._base(r) + "/snapshot") or []) if s.get("name") != "current"][:40]

    # ---- actions ---------------------------------------------------------------------------------------
    async def _need(self, vm: str, states: list[str], action: str, required: str) -> dict:
        v = await self.info(vm)
        if v.state not in states:
            raise StateError("state_required", vm=v.name, required=required, action=action, state=v.state or "unknown")
        self._cache = None
        return await self._find(vm)

    async def _post(self, r: dict, route: str, form: dict | None = None, timeout: float = 30) -> None:
        await self._api("POST", self._base(r) + route, form, timeout)
        self._cache = None

    async def start(self, vm: str, headless: bool = True) -> str:
        r = await self._need(vm, ["poweroff", "saved"], "start", "powered off or saved")
        await self._post(r, "/status/start")
        return f'Start requested for "{r["name"]}" (Proxmox task).'

    async def shutdown(self, vm: str) -> str:
        r = await self._need(vm, ["running"], "shutdown", "running")
        await self._post(r, "/status/shutdown")
        return f'Graceful shutdown requested for "{r["name"]}" (needs ACPI / the QEMU guest agent).'

    async def poweroff(self, vm: str) -> str:
        r = await self._need(vm, ["running", "paused"], "poweroff", "running or paused")
        await self._post(r, "/status/stop")
        return f'Power off requested for "{r["name"]}".'

    async def pause(self, vm: str) -> str:
        r = await self._need(vm, ["running"], "pause", "running")
        await self._post(r, "/status/suspend")
        return f'"{r["name"]}" pause requested.'

    async def resume(self, vm: str) -> str:
        r = await self._need(vm, ["paused", "saved"], "resume", "paused")
        await self._post(r, "/status/resume")
        return f'"{r["name"]}" resume requested.'

    async def save_state(self, vm: str) -> str:
        r = await self._need(vm, ["running", "paused"], "save_state", "running or paused")
        await self._post(r, "/status/suspend", {"todisk": "1"})
        return f'Hibernation to disk requested for "{r["name"]}".'

    @staticmethod
    def _snap_ok(name: str) -> str:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]{0,39}", name or ""):
            raise VmloomError("invalid_name", name=name)        # Proxmox : lettres, chiffres, _ et -, commence par une lettre
        return name

    async def snapshot_restore(self, vm: str, name: str) -> str:
        r = await self._need(vm, ["poweroff"], "snapshot restore", "powered off")
        await self._post(r, f"/snapshot/{self._snap_ok(name)}/rollback", None, 120)
        return f'Rollback to snapshot "{name}" requested for "{r["name"]}" (Proxmox task; changes made since are lost).'

    async def snapshot_delete(self, vm: str, name: str) -> str:
        r = await self._need(vm, ["poweroff"], "snapshot delete", "powered off")
        await self._api("DELETE", self._base(r) + f"/snapshot/{self._snap_ok(name)}", None, 300)
        self._cache = None
        return f'Snapshot "{name}" deletion requested for "{r["name"]}" (Proxmox task).'

    async def snapshot_take(self, vm: str, name: str) -> str:
        r = await self._find(vm)
        await self._post(r, "/snapshot", {"snapname": name, "vmstate": "0"}, 60)
        return f'Snapshot "{name}" requested for "{r["name"]}" (Proxmox task).'
