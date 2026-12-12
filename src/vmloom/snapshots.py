"""Lecture des listes de snapshots (formats différents selon l'hyperviseur) : noms exacts et snapshot courant."""
from __future__ import annotations
import re

_VBOX = re.compile(r"^\s*Name:\s*(.+?)\s*\(UUID:\s*[^)]*\)\s*(\*)?\s*$")


def parse(lines: list[str]) -> list[tuple[str, bool]]:
    """-> [(nom, est_le_courant)]. VirtualBox : « Name: x (UUID: ...) * » ; sinon une ligne = un nom."""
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
