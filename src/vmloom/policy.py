"""Garde-fou central : niveaux read < exec < full, liste blanche, plafonds par VM.
Plusieurs couches (utilisateur + politique système) : chacune ne peut que RESTREINDRE."""
from __future__ import annotations
from dataclasses import dataclass, field
from fnmatch import fnmatch

from .errors import PolicyError

LEVELS = {"read": 0, "exec": 1, "full": 2}


def min_level(a: str, b: str) -> str:
    return a if LEVELS[a] <= LEVELS[b] else b


@dataclass
class Policy:
    mode: str = "read"
    allow_lists: list[list[str]] = field(default_factory=lambda: [["*"]])
    caps: list[tuple[str, str]] = field(default_factory=list)  # (motif, niveau max)

    def __post_init__(self):
        for lvl in [self.mode, *[c[1] for c in self.caps]]:
            if lvl not in LEVELS:
                raise ValueError(f'Invalid level "{lvl}" (use read, exec or full).')

    @classmethod
    def from_config(cls, cfg) -> "Policy":
        allow_lists = [list(cfg.allow)]
        caps = list(cfg.vm_caps.items())
        sysp = getattr(cfg, "system", None)
        if sysp is not None and sysp.loaded:
            allow_lists.append(list(sysp.allow))
            caps += list(sysp.vm_caps.items())
        return cls(cfg.mode, allow_lists, caps)

    def visible(self, vm: str) -> bool:
        return all(any(fnmatch(vm, p) for p in lst) for lst in self.allow_lists)

    def effective(self, vm: str | None) -> str:
        level = self.mode
        if vm:
            for pattern, cap in self.caps:
                if fnmatch(vm, pattern):
                    level = min_level(level, cap)
        return level

    def check(self, tool: str, need: str, vm: str | None = None) -> None:
        if vm and not self.visible(vm):
            raise PolicyError("policy_vm", vm=vm)
        have = self.effective(vm)
        if LEVELS[have] < LEVELS[need]:
            raise PolicyError("policy_level", tool=tool, need=need, have=have, vm=vm or "*")

    def describe(self) -> dict:
        return {"mode": self.mode, "allow": self.allow_lists, "vm_caps": [list(c) for c in self.caps]}
