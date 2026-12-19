"""Guest layer v1: VM IP addresses, read-only SSH inspection (fixed commands), and guided preparation.

Principles: make no assumptions (nothing is considered ready by default); keep secrets out of the config (the SSH key is
in vmloom's data directory); never accept arbitrary commands. Guest commands come from constants in this file, and the
few parameters (host and port) are strictly validated. Linux guests only for now; Windows guest-agent support may follow.
"""
from __future__ import annotations
import ipaddress, json, os, re, shutil, time
from dataclasses import dataclass
from pathlib import Path

from .errors import ExecError, VmloomError
from .executor import Command, Executor

_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?$")
_USER = re.compile(r"^[a-z_][a-z0-9_\-]{0,31}$")
_SERVICE_UNIT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,117}\.service$")
_PACKAGE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,99}$")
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
    """Return whether a target is lab-scoped: private/loopback IP, single-label name, or local suffix."""
    try:
        a = ipaddress.ip_address(host)
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return "." not in host or host.lower().endswith(LOCAL_SUFFIXES)


def normalize_service_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise VmloomError("guest_bad_target", what="service", value=str(name)[:80])
    unit = name.strip()
    if not unit.endswith(".service"):
        unit += ".service"
    if not _SERVICE_UNIT.fullmatch(unit):
        raise VmloomError("guest_bad_target", what="service", value=unit[:80])
    return unit


def normalize_package_name(name: str) -> str:
    if not isinstance(name, str) or not _PACKAGE.fullmatch(name):
        raise VmloomError("guest_bad_target", what="package", value=str(name)[:80])
    return name


# ---- fixed inspection command: one connection, sections separated by markers -------------------------------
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
        details = itf.get("addr_info", [])
        ipv4 = [f'{a.get("local")}/{a.get("prefixlen")}' for a in details if a.get("family") == "inet"]
        ipv6 = [f'{a.get("local")}/{a.get("prefixlen")}' for a in details if a.get("family") == "inet6"]
        if itf.get("ifname") and itf["ifname"] != "lo":
            addrs.append({"interface": itf["ifname"], "state": itf.get("operstate"), "ipv4": ipv4, "ipv6": ipv6})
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
        if not (isinstance(self.port, int) and not isinstance(self.port, bool) and 1 <= self.port <= 65535):
            raise VmloomError("guest_bad_target", what="port", value=str(self.port))


class SshChannel:
    """Use SSH keys only (never passwords) and a vmloom-specific known_hosts file."""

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

    async def services(self, t: SshTarget) -> dict:
        text = await self.run(t, "systemctl list-units --type=service --all --no-legend --plain --no-pager")
        out = []
        for line in text.splitlines():
            fields = line.split(None, 4)
            if len(fields) >= 4 and fields[0].endswith(".service"):
                out.append({"name": fields[0], "load_state": fields[1], "active_state": fields[2],
                            "sub_state": fields[3], "description": fields[4] if len(fields) == 5 else ""})
        return {"services": out[:100], "truncated": len(out) > 100}

    async def service_status(self, t: SshTarget, service: str) -> dict:
        unit = normalize_service_name(service)
        text = await self.run(
            t, f"systemctl show --no-pager --property=LoadState,ActiveState,SubState,UnitFileState --value {unit} 2>/dev/null || true"
        )
        states = text.splitlines()
        if len(states) != 4 or states[0] in ("", "not-found"):
            raise VmloomError("guest_service_unknown", service=unit)
        return {"name": unit, "load_state": states[0], "active_state": states[1], "sub_state": states[2],
                "enabled_state": states[3]}

    async def control_service(self, t: SshTarget, service: str, action: str) -> str:
        unit = normalize_service_name(service)
        if action not in {"start", "stop", "restart", "enable", "disable"}:
            raise VmloomError("guest_bad_target", what="service action", value=action)
        return await self.run(t, f"sudo -n /usr/bin/systemctl {action} {unit}", timeout=60)

    async def package_preview(self, t: SshTarget, package: str) -> dict:
        name = normalize_package_name(package)
        text = await self.run(t, f"apt-get -s -o Dpkg::Use-Pty=0 install -- {name}", timeout=120)
        operations = [line.strip() for line in text.splitlines()
                      if line.startswith(("Inst ", "Conf ", "Remv "))]
        return {"package": name, "operations": operations[:100], "truncated": len(operations) > 100}

    async def package_status(self, t: SshTarget, package: str) -> dict:
        name = normalize_package_name(package)
        text = await self.run(t, f"dpkg-query -W -f='${{db:Status-Status}} ${{Version}}' -- {name} 2>/dev/null || true")
        status, _, version = text.strip().partition(" ")
        return {"package": name, "installed": status == "installed", "version": version if status == "installed" else None}

    async def install_package(self, t: SshTarget, package: str) -> str:
        name = normalize_package_name(package)
        return await self.run(t, f"sudo -n /usr/bin/apt-get install -y -- {name}", timeout=900)

    async def probe(self, t: SshTarget, kind: str, target: str, port: int | None = None, allow_public: bool = False) -> dict:
        """Run read-only network probes from the guest; targets must be lab-scoped unless explicitly allowed."""
        if not valid_host(target):
            raise VmloomError("guest_bad_target", what="target", value=target)
        if not allow_public and not is_lab_target(target):
            raise VmloomError("guest_probe_public", target=target)
        if kind == "ping":
            cmd = f"ping -c 1 -W 2 {target} >/dev/null 2>&1 && echo OK || echo FAIL"
        elif kind == "tcp":
            if not (isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535):
                raise VmloomError("guest_bad_target", what="port", value=str(port))
            cmd = f"(timeout 5 bash -c 'exec 3<>/dev/tcp/{target}/{port}' >/dev/null 2>&1 && echo OK || echo FAIL)"
        elif kind == "dns":
            cmd = f"getent hosts {target} | head -1 || echo FAIL"
        elif kind == "http":
            if port is not None and not (
                    isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535):
                raise VmloomError("guest_bad_target", what="port", value=str(port))
            p = port or 80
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


def prepare_instructions(vm: str, public_key: str, user: str = "vmloom", lang: str = "en",
                         services: list[str] | None = None, packages: list[str] | None = None) -> dict:
    """Return steps for a human to enable read-only guest inspection; this function executes nothing."""
    if not isinstance(user, str) or not _USER.fullmatch(user):
        raise VmloomError("guest_bad_target", what="user", value=str(user)[:80])
    key = public_key.strip()
    allowed_services = sorted({normalize_service_name(service) for service in (services or [])})
    allowed_packages = sorted({normalize_package_name(package) for package in (packages or [])})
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
    note = ("Run these commands INSIDE the VM as an administrator. They create a dedicated account without general sudo rights "
            "and authorize only vmloom's public key (no password is ever used).") if lang == "en" else \
           ("Lancez ces commandes DANS la VM, en administrateur. Elles créent un compte dédié sans droit sudo général et autorisent "
            "uniquement la clé publique de vmloom (aucun mot de passe n'est jamais utilisé).")
    result = {"vm": vm, "user": user, "note": note, "public_key": key, "steps": steps,
              "then": f'vmloom guest check "{vm}"'}
    if allowed_services or allowed_packages:
        commands = [f"/usr/bin/systemctl {action} {service}"
                    for service in allowed_services for action in ("start", "stop", "restart", "enable", "disable")]
        commands.extend(f"/usr/bin/apt-get install -y -- {package}" for package in allowed_packages)
        result["service_access"] = {
            "services": allowed_services,
            "packages": allowed_packages,
            "sudoers_rule": f"{user} ALL=(root) NOPASSWD: " + ", ".join(commands),
            "instructions": ("Create this exact rule with visudo in /etc/sudoers.d/vmloom-services, then validate it "
                             "with `sudo visudo -cf /etc/sudoers.d/vmloom-services`. It grants no shell or other sudo rights."),
        }
    return result


async def ensure_key(ex: Executor, key: Path, comment: str = "vmloom") -> bool:
    """Create an ed25519 key pair with ssh-keygen if needed and restrict its permissions; return whether it was created."""
    if key.exists():
        return False
    key.parent.mkdir(parents=True, exist_ok=True)
    ssh_keygen = shutil.which("ssh-keygen") or "ssh-keygen"
    await ex.run(Command(ssh_keygen, ("-t", "ed25519", "-N", "", "-C", comment, "-f", str(key)), 30, mutating=True))
    if os.name == "nt":                       # SSH rejects keys readable by other accounts.
        user = os.environ.get("USERNAME", "")
        if user:
            await ex.run(Command("icacls", (str(key), "/inheritance:r", "/grant:r", f"{user}:F"), 15, mutating=True))
    else:
        os.chmod(key, 0o600)
    return True
