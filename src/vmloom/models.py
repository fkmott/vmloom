from __future__ import annotations
from dataclasses import dataclass, field, asdict


@dataclass
class VM:
    id: str
    name: str
    provider: str
    state: str | None = None
    os: str | None = None
    ram_mb: int | None = None
    cpus: int | None = None
    adapters: list[dict] = field(default_factory=list)
    disks: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)   # config + disques locaux (pour les contrôles de santé)
    log_file: str | None = None
    local: bool = True                                # False = hôte distant (fichiers non vérifiables)

    def to_dict(self) -> dict:
        return asdict(self)
