from __future__ import annotations
import copy, os, re, sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .errors import ConfigError
from .policy import LEVELS


def config_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "vmloom"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "vmloom"


def default_config_path() -> Path:
    return Path(os.environ.get("VMLOOM_CONFIG") or config_dir() / "config.yaml")


def system_policy_path() -> Path:
    """Fichier posé par un administrateur : ni l'utilisateur ni l'IA ne devraient pouvoir l'écrire."""
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "vmloom" / "policy.yaml"
    if sys.platform == "darwin":
        return Path("/Library/Application Support/vmloom/policy.yaml")
    return Path("/etc/vmloom/policy.yaml")


DEFAULT_PROVIDERS: dict[str, dict] = {
    "virtualbox": {"enabled": "auto", "bin": None},
    "vmware": {"enabled": "auto", "vmrun": None, "type": "ws", "vm_dirs": []},
    "libvirt": {"enabled": "auto", "virsh": None, "uri": "qemu:///system"},
    "hyperv": {"enabled": "auto", "powershell": None},
    "proxmox": {"enabled": "auto", "url": None, "token_id": None, "token_env": "VMLOOM_PROXMOX_TOKEN",
                "fingerprint": None, "ca_file": None, "verify_tls": True, "node": None},
}


@dataclass
class SystemPolicy:
    path: Path
    loaded: bool = False
    max_mode: str = "full"
    allow: list[str] = field(default_factory=lambda: ["*"])
    vm_caps: dict[str, str] = field(default_factory=dict)
    writable_by_user: bool = False


def load_system_policy(path: Path | None = None) -> SystemPolicy:
    path = path or system_policy_path()
    sp = SystemPolicy(path)
    if not path.exists():
        return sp
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        sp.max_mode = data.get("max_mode", "full")
        sp.allow = list(data.get("allow", ["*"]))
        sp.vm_caps = dict(data.get("vm_caps", {}) or {})
        for lvl in [sp.max_mode, *sp.vm_caps.values()]:
            if lvl not in LEVELS:
                raise ValueError(f'invalid level "{lvl}"')
    except Exception as e:  # fail closed : on ne démarre pas avec une politique illisible
        raise ConfigError("system_policy_invalid", path=path, detail=str(e))
    sp.loaded = True
    sp.writable_by_user = os.access(path, os.W_OK)
    return sp


@dataclass
class Config:
    language: str | None = None
    mode: str = "read"                       # niveau effectif de CE processus
    mode_ceiling: str | None = None          # plafond (fichier de config + politique système)
    file_mode: str | None = None             # valeur écrite dans le fichier de config
    exposure: str = "code"                   # code | direct
    sandbox: str = "auto"                    # auto | monty | builtin (bac à sable du Code Mode)
    audit_log: Path | None = None
    allow: list[str] = field(default_factory=lambda: ["*"])
    vm_caps: dict[str, str] = field(default_factory=dict)
    providers: dict[str, dict] = field(default_factory=dict)
    max_tool_calls: int = 50
    script_timeout_s: float = 60.0
    max_mutations_per_minute: int = 10
    verify_timeout_s: float = 6.0
    health_min_free_gb: float = 5.0
    health_max_snapshots: int = 10
    guest: dict = field(default_factory=dict)
    system: SystemPolicy | None = None
    path: Path | None = None

    def __post_init__(self):
        if self.mode not in LEVELS:
            raise ConfigError("mode_invalid", mode=self.mode)
        if self.mode_ceiling is None:
            self.mode_ceiling = self.mode
        if self.file_mode is None:
            self.file_mode = self.mode_ceiling

    @property
    def data_dir(self) -> Path | None:
        """Dossier de données de vmloom (clés SSH, plans, journaux) : à côté de la config."""
        if self.path is not None:
            return self.path.parent
        return self.audit_log.parent if self.audit_log else None

    def guest_cfg(self) -> dict:
        g = {"user": "vmloom", "port": 22, "key": None, "allow_public_probes": False, "vms": {}}
        g.update(self.guest or {})
        return g

    def provider_cfg(self, name: str) -> dict:
        merged = copy.deepcopy(DEFAULT_PROVIDERS.get(name, {}))
        merged.update(self.providers.get(name, {}) or {})
        return merged

    def apply_mode(self, requested: str) -> None:
        """Baisser est toujours permis ; monter au-dessus du plafond est refusé."""
        if requested not in LEVELS:
            raise ConfigError("mode_invalid", mode=requested)
        if LEVELS[requested] > LEVELS[self.mode_ceiling]:
            raise ConfigError("mode_exceeds", requested=requested, ceiling=self.mode_ceiling)
        self.mode = requested

    @classmethod
    def load(cls, path: Path | None = None, system_path: Path | None = None,
             env: dict | None = None) -> "Config":
        env = os.environ if env is None else env
        path = path or default_config_path()
        data = {}
        if path.exists():
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        system = load_system_policy(system_path)
        pol = data.get("policy", {}) or {}
        hl = data.get("health", {}) or {}
        lim = data.get("limits", {}) or {}
        file_mode = data.get("mode", "read")
        if file_mode not in LEVELS:
            raise ConfigError("mode_invalid", mode=file_mode)
        ceiling = file_mode
        if system.loaded and LEVELS[system.max_mode] < LEVELS[ceiling]:
            ceiling = system.max_mode
        cfg = cls(
            language=env.get("VMLOOM_LANG") or data.get("language"),
            mode=ceiling, mode_ceiling=ceiling, file_mode=file_mode,
            exposure=env.get("VMLOOM_EXPOSURE") or data.get("exposure", "code"),
            sandbox=env.get("VMLOOM_SANDBOX") or data.get("sandbox", "auto"),
            audit_log=Path(data["audit_log"]) if data.get("audit_log") else path.parent / "audit.jsonl",
            allow=pol.get("allow", ["*"]), vm_caps=pol.get("vms", {}) or {},
            providers=data.get("providers", {}) or {},
            max_tool_calls=lim.get("max_tool_calls", 50),
            script_timeout_s=lim.get("script_timeout_s", 60.0),
            max_mutations_per_minute=lim.get("max_mutations_per_minute", 10),
            verify_timeout_s=lim.get("verify_timeout_s", 6.0),
            guest=data.get("guest", {}) or {},
            health_min_free_gb=hl.get("min_free_gb", 5.0), health_max_snapshots=hl.get("max_snapshots", 10),
            system=system, path=path,
        )
        if env.get("VMLOOM_MODE"):
            cfg.apply_mode(env["VMLOOM_MODE"])   # peut seulement baisser, sinon ConfigError
        return cfg


def render_config(language: str, mode: str, allow: list[str] | None = None,
                  vm_caps: dict[str, str] | None = None) -> str:
    head = (
        "# vmloom - configuration (générée par `vmloom installer`)\n"
        "# 'mode' est un PLAFOND : ni l'IA, ni --mode, ni VMLOOM_MODE ne peuvent le dépasser.\n"
        "# Le monter : `vmloom permissions --set exec` (terminal interactif + confirmation).\n"
        "# sandbox: auto = Monty si utilisable, sinon l'interpréteur intégré (Windows peut bloquer monty.exe).\n"
    )
    body = {
        "language": language,
        "mode": mode,
        "exposure": "code",
        "sandbox": "auto",
        "policy": {"allow": allow or ["*"], "vms": vm_caps or {}},
        "limits": {"max_tool_calls": 50, "script_timeout_s": 60, "max_mutations_per_minute": 10, "verify_timeout_s": 6},
        "health": {"min_free_gb": 5, "max_snapshots": 10},
        "guest": {"user": "vmloom", "port": 22, "allow_public_probes": False, "vms": {}},
        "providers": copy.deepcopy(DEFAULT_PROVIDERS),
    }
    return head + yaml.safe_dump(body, allow_unicode=True, sort_keys=False)


def write_mode(path: Path, level: str) -> None:
    """Change uniquement la ligne `mode:` (garde commentaires et reste du fichier)."""
    if level not in LEVELS:
        raise ConfigError("mode_invalid", mode=level)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(f"mode: {level}\n", encoding="utf-8")
        return
    text = path.read_text(encoding="utf-8")
    if re.search(r"^mode:.*$", text, flags=re.M):
        text = re.sub(r"^mode:.*$", f"mode: {level}", text, count=1, flags=re.M)
    else:
        text = f"mode: {level}\n" + text
    path.write_text(text, encoding="utf-8")
