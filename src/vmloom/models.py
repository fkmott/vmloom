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
    files: list[str] = field(default_factory=list)   # Config and local disks, used for health checks.
    log_file: str | None = None
    local: bool = True                                # False for a remote host whose files cannot be checked.

    def to_dict(self) -> dict:
        return asdict(self)
