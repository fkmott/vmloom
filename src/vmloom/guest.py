"""Couche invité v1 : IP d'une VM, inspection LECTURE SEULE par SSH (commandes figées), préparation guidée.

Principes : aucune supposition (rien n'est « prêt » d'office), aucun secret dans la config (clé SSH dans le dossier de
données de vmloom), aucune commande libre : le texte exécuté dans l'invité vient de constantes de ce fichier ; les rares
paramètres (hôte, port) sont validés strictement. Invités Linux pour l'instant ; Windows : agent de l'hyperviseur (plus tard).
"""
from __future__ import annotations
import ipaddress, json, os, re, shutil, time
from dataclasses import dataclass
from pathlib import Path

from .errors import ExecError, VmloomError
from .executor import Command, Executor

_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
_USER = re.compile(r"^[a-z_][a-z0-9_\-]{0,31}$")
LOCAL_SUFFIXES = (".lan", ".local", ".internal", ".home.arpa", ".test", ".example", ".localdomain")


def usable_ipv4(ips: list[str]) -> list[str]:
    out = []
    for ip in ips:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if a.version == 4 and not a.is_loopback and not a.is_link_local and not a.is_unspecified and str(a) not in out:
            out.append(str(a))
    return out


def valid_host(h: str) -> bool:
    return bool(h) and not h.startswith("-") and bool(_HOST.match(h))


def is_lab_target(host: str) -> bool:
    """Cible « de laboratoire » : IP privée/loopback, nom sans point ou suffixe local."""
    try:
        a = ipaddress.ip_address(host)
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return "." not in host or host.lower().endswith(LOCAL_SUFFIXES)


# ---- commande figée d'inspection : une seule connexion, sections séparées par des marqueurs ------------------
INSPECT = (
    "echo '### os'; (. /etc/os-release 2>/dev/null && echo \"$PRETTY_NAME\") || uname -sr; "
    "echo '### kernel'; uname -r; echo '### hostname'; hostname; echo '### uptime'; uptime -p 2>/dev/null || uptime; "
    "echo '### addr'; ip -j addr 2>/dev/null || echo '[]'; "
    "echo '### route'; ip -j route 2>/dev/null || echo '[]'; "
    "echo '### dns'; grep -E '^(nameserver|search)' /etc/resolv.conf 2>/dev/null; "
    "echo '### disk'; df -P -x tmpfs -x devtmpfs 2>/dev/null; "
    "echo '### mem'; free -m 2>/dev/null; "
    "echo '### failed'; systemctl list-units --failed --no-legend --plain 2>/dev/null; "
    "echo '### listen'; ss -ltnH 2>/dev/null; "
    "echo '### netmgr'; for c in nmcli netplan networkctl; do command -v $c >/dev/null 2>&1 && echo $c; done; true"
)


def parse_inspect(text: str) -> dict:
    sec: dict[str, list[str]] = {}
    cur = None
    for line in text.replace("\r\n", "\n").splitlines():
        if line.startswith("### "):
            cur = line[4:].strip()
            sec[cur] = []
        elif cur:
            sec[cur].append(line)

    def js(name):
        try:
            return json.loads("\n".join(sec.get(name, [])) or "[]")
        except ValueError:
            return []

    addrs = []
    for itf in js("addr"):
        ips = [f'{a.get("local")}/{a.get("prefixlen")}' for a in itf.get("addr_info", []) if a.get("family") == "inet"]
        if itf.get("ifname") and itf["ifname"] != "lo":
            addrs.append({"interface": itf["ifname"], "state": itf.get("operstate"), "ipv4": ips})
    routes = [{"dst": r.get("dst"), "gateway": r.get("gateway"), "dev": r.get("dev")} for r in js("route")]
    disks = []
    for l in sec.get("disk", [])[1:]:
        p = l.split()
        if len(p) >= 6:
            disks.append({"mount": p[5], "size_kb": int(p[1]) if p[1].isdigit() else None, "use": p[4]})
    mem = next((l.split() for l in sec.get("mem", []) if l.startswith("Mem:")), None)
    return {
        "os": (sec.get("os") or [""])[0], "kernel": (sec.get("kernel") or [""])[0],
        "hostname": (sec.get("hostname") or [""])[0], "uptime": (sec.get("uptime") or [""])[0],
        "interfaces": addrs, "routes": routes,
        "gateway": next((r["gateway"] for r in routes if r["dst"] == "default"), None),
        "dns": [l.split()[1] for l in sec.get("dns", []) if l.startswith("nameserver") and len(l.split()) > 1],
        "disks": disks,
        "memory_mb": {"total": int(mem[1]), "used": int(mem[2])} if mem and len(mem) > 2 else None,
        "failed_units": [l.split()[0] for l in sec.get("failed", []) if l.strip()],
        "listening": sorted({l.split()[3] for l in sec.get("listen", []) if len(l.split()) >= 4}),
        "network_managers": [l for l in sec.get("netmgr", []) if l.strip()],
    }


@dataclass
class SshTarget:
    host: str
    user: str = "vmloom"
    port: int = 22

    def validate(self) -> None:
        if not valid_host(self.host):
            raise VmloomError("guest_bad_target", what="host", value=self.host)
        if not _USER.match(self.user):
            raise VmloomError("guest_bad_target", what="user", value=self.user)
        if not (isinstance(self.port, int) and 1 <= self.port <= 65535):
            raise VmloomError("guest_bad_target", what="port", value=str(self.port))


class SshChannel:
    """Canal SSH par CLÉ uniquement (jamais de mot de passe), hôte mémorisé dans un known_hosts propre à vmloom."""

    def __init__(self, executor: Executor, data_dir: Path, ssh_bin: str | None = None, key: Path | None = None,
                 connect_timeout: int = 8):
        self.ex, self.dir = executor, data_dir
        self.bin = ssh_bin or shutil.which("ssh") or "ssh"
        self.key = key or data_dir / "keys" / "id_ed25519"
        self.known_hosts = data_dir / "known_hosts"
        self.timeout = connect_timeout

    def available(self) -> bool:
        return bool(shutil.which(self.bin)) or os.path.exists(self.bin)

    def _cmd(self, t: SshTarget, remote: str, timeout: float = 25) -> Command:
        t.validate()
        args = ("-i", str(self.key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", "PasswordAuthentication=no", "-o", "StrictHostKeyChecking=accept-new",
                "-o", f"UserKnownHostsFile={self.known_hosts}", "-o", f"ConnectTimeout={self.timeout}",
                "-o", "LogLevel=ERROR", "-p", str(t.port), f"{t.user}@{t.host}", remote)
        return Command(self.bin, args, timeout, mutating=False)

    async def run(self, t: SshTarget, remote: str, timeout: float = 25) -> str:
        if not self.key.exists():
            raise VmloomError("guest_no_key", path=str(self.key))
        self.dir.mkdir(parents=True, exist_ok=True)
        return (await self.ex.run(self._cmd(t, remote, timeout))).stdout

    async def inspect(self, t: SshTarget) -> dict:
        return parse_inspect(await self.run(t, INSPECT))

    async def probe(self, t: SshTarget, kind: str, target: str, port: int | None = None, allow_public: bool = False) -> dict:
        """Sondes réseau en lecture seule, lancées DEPUIS l'invité. Cibles validées, de laboratoire sauf autorisation."""
        if not valid_host(target):
            raise VmloomError("guest_bad_target", what="target", value=target)
        if not allow_public and not is_lab_target(target) and kind != "dns":
            raise VmloomError("guest_probe_public", target=target)
        if kind == "ping":
            cmd = f"ping -c 1 -W 2 {target} >/dev/null 2>&1 && echo OK || echo FAIL"
        elif kind == "tcp":
            if not (isinstance(port, int) and 1 <= port <= 65535):
                raise VmloomError("guest_bad_target", what="port", value=str(port))
            cmd = f"(timeout 5 bash -c 'exec 3<>/dev/tcp/{target}/{port}' >/dev/null 2>&1 && echo OK || echo FAIL)"
        elif kind == "dns":
            cmd = f"getent hosts {target} | head -1 || echo FAIL"
        elif kind == "http":
            p = port if isinstance(port, int) and 1 <= port <= 65535 else 80
            cmd = f"curl -sS -m 8 -o /dev/null -w '%{{http_code}}' http://{target}:{p}/ 2>&1 || echo FAIL"
        else:
            raise VmloomError("guest_bad_target", what="kind", value=kind)
        t0 = time.monotonic()
        out = (await self.run(t, cmd, 20)).strip()
        ms = int((time.monotonic() - t0) * 1000)
        if kind in ("ping", "tcp"):
            return {"kind": kind, "target": target, "port": port, "ok": out.endswith("OK"), "detail": out, "ms": ms}
        if kind == "dns":
            return {"kind": kind, "target": target, "ok": bool(out) and "FAIL" not in out, "detail": out, "ms": ms}
        code = out if out.isdigit() else None
        return {"kind": kind, "target": target, "port": p, "ok": bool(code) and code != "000" and int(code) < 500,
                "detail": f"HTTP {code}" if code else out, "ms": ms}


def prepare_instructions(vm: str, public_key: str, user: str = "vmloom", lang: str = "en") -> dict:
    """Étapes à faire DANS l'invité (par un humain) pour autoriser une inspection lecture seule. Rien n'est exécuté."""
    key = public_key.strip()
    restricted = f'no-port-forwarding,no-agent-forwarding,no-X11-forwarding {key}'
    steps = {
        "debian_ubuntu": [
            "sudo apt-get update && sudo apt-get install -y openssh-server",
            "sudo systemctl enable --now ssh",
            f"sudo useradd -m -s /bin/bash {user}   # compte SANS droits sudo : lecture seule",
            f"sudo install -d -m 700 -o {user} -g {user} /home/{user}/.ssh",
            f"echo '{restricted}' | sudo tee /home/{user}/.ssh/authorized_keys >/dev/null",
            f"sudo chown {user}:{user} /home/{user}/.ssh/authorized_keys && sudo chmod 600 /home/{user}/.ssh/authorized_keys",
        ],
        "fedora_rhel": [
            "sudo dnf install -y openssh-server", "sudo systemctl enable --now sshd",
            f"sudo useradd -m {user}", f"sudo install -d -m 700 -o {user} -g {user} /home/{user}/.ssh",
            f"echo '{restricted}' | sudo tee /home/{user}/.ssh/authorized_keys >/dev/null",
            f"sudo chown {user}:{user} /home/{user}/.ssh/authorized_keys && sudo chmod 600 /home/{user}/.ssh/authorized_keys",
        ],
    }
    note = ("Run these commands INSIDE the VM as an administrator. They create a dedicated account with NO sudo rights "
            "and authorize only vmloom's public key (no password is ever used).") if lang == "en" else \
           ("Lancez ces commandes DANS la VM, en administrateur. Elles créent un compte dédié SANS droit sudo et autorisent "
            "uniquement la clé publique de vmloom (aucun mot de passe n'est jamais utilisé).")
    return {"vm": vm, "user": user, "note": note, "public_key": key, "steps": steps,
            "then": f'vmloom guest check "{vm}"'}


async def ensure_key(ex: Executor, key: Path, comment: str = "vmloom") -> bool:
    """Crée la paire de clés ed25519 si besoin (ssh-keygen) et restreint ses droits. True si créée."""
    if key.exists():
        return False
    key.parent.mkdir(parents=True, exist_ok=True)
    ssh_keygen = shutil.which("ssh-keygen") or "ssh-keygen"
    await ex.run(Command(ssh_keygen, ("-t", "ed25519", "-N", "", "-C", comment, "-f", str(key)), 30, mutating=True))
    if os.name == "nt":                       # ssh refuse une clé lisible par d'autres comptes
        user = os.environ.get("USERNAME", "")
        if user:
            await ex.run(Command("icacls", (str(key), "/inheritance:r", "/grant:r", f"{user}:F"), 15, mutating=True))
    else:
        os.chmod(key, 0o600)
    return True
