"""Read snapshot lists across provider-specific formats: exact names and current snapshot."""
from __future__ import annotations
import re

_VBOX = re.compile(r"^\s*Name:\s*(.+?)\s*\(UUID:\s*[^)]*\)\s*(\*)?\s*$")


def parse(lines: list[str]) -> list[tuple[str, bool]]:
    """Return [(name, is_current)]. VirtualBox uses `Name: x (UUID: ...) *`; otherwise, each line is a name."""
    out = []
    for raw in lines:
        if not raw.strip():
            continue
        m = _VBOX.match(raw)
        out.append((m.group(1), bool(m.group(2))) if m else (raw.strip(), False))
    return out


def names(lines: list[str]) -> list[str]:
    return [n for n, _ in parse(lines)]


def current(lines: list[str]) -> str | None:
    return next((n for n, cur in parse(lines) if cur), None)
