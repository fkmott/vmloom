"""Texte pour un HUMAIN : remplace les noms d'outils MCP (vm_logs, explain_error...) par la commande à taper.

Les données renvoyées à l'IA (MCP) gardent les noms d'outils ; seul l'affichage de la CLI passe par ici."""
from __future__ import annotations
import re

# (motif, remplacement anglais, remplacement français) — l'ordre compte : du plus précis au plus général
_RULES: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"vm_logs\s*(?:\(\s*|,\s*)errors_only=true\s*\)?"), 'vmloom logs "{vm}" --errors', 'vmloom traces "{vm}" --errors'),
    (re.compile(r"vm_logs\b"), 'vmloom logs "{vm}"', 'vmloom traces "{vm}"'),
    (re.compile(r"explain_error\s+(VML-E\d{3})"), r"vmloom explain \1", r"vmloom expliquer \1"),
    (re.compile(r"explain_error\b"), "vmloom explain <message>", "vmloom expliquer <message>"),
    (re.compile(r"vm_health\b"), "vmloom health", "vmloom sante"),
    (re.compile(r"vm_list\b"), "vmloom list", "vmloom lister"),
    (re.compile(r"vm_info\b"), 'vmloom info "{vm}"', 'vmloom infos "{vm}"'),
    (re.compile(r"vm_shutdown\b"), 'vmloom stop "{vm}"', 'vmloom arreter "{vm}"'),
    (re.compile(r"vm_poweroff\b"), 'vmloom stop "{vm}" --force', 'vmloom arreter "{vm}" --force'),
    (re.compile(r"snapshot_take\b"), 'vmloom snapshot take "{vm}" <name>', 'vmloom instantane prendre "{vm}" <nom>'),
    (re.compile(r"snapshot_list\b"), 'vmloom snapshot list "{vm}"', 'vmloom instantane lister "{vm}"'),
    (re.compile(r"\bforce=true\b"), "--force", "--force"),
    (re.compile(r"\bdry_run=true\b"), "--dry-run", "--dry-run"),
]


def humanize(text: str | None, lang: str = "en", vm: str | None = None) -> str:
    """`vm` : nom de la VM concernée si on le connaît ; sinon un repère « <VM> » à remplacer."""
    if not text:
        return text or ""
    name = vm or "<VM>"
    out = text
    for pattern, en, fr in _RULES:
        rep = (fr if lang == "fr" else en).replace("{vm}", name.replace("\\", "\\\\"))
        out = pattern.sub(rep, out)
    return out
