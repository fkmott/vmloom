"""Création / retrait automatique de l'entrée vmloom dans le fichier MCP d'un client.

Formats vérifiés dans la documentation de VS Code :
- `.vscode/mcp.json`  -> clé `servers`, entrées avec "type": "stdio"
- `.mcp.json` (portable, ex. Claude Code, Copilot CLI) -> clé `mcpServers`
- Claude Desktop : `claude_desktop_config.json` (chemin par OS, doc MCP officielle) -> `mcpServers`
- Cursor : `.cursor/mcp.json` (projet) ou `~/.cursor/mcp.json` (global) -> `mcpServers`
  (format confirmé via une doc tierce ; la doc cursor.com redirigeait ailleurs lors de la vérification)
- Gemini CLI : `.gemini/settings.json` (projet) ou `~/.gemini/settings.json` (utilisateur) -> `mcpServers` (doc google-gemini/gemini-cli, vérifiée)
- Codex (OpenAI) : `.codex/config.toml` (projet de confiance) ou `~/.codex/config.toml` -> tables `[mcp_servers.<nom>]` (doc OpenAI, vérifiée) ;
  `startup_timeout_sec` = 30 car Codex coupe à 10 s par défaut et vmloom peut démarrer plus lentement.
- Claude Code : `.mcp.json` (cible « portable ») ou la commande `claude mcp add` (voir README).
Trois entrées : vmloom-read, vmloom-exec, vmloom-full (le mode ne peut que BAISSER le plafond de la config).
Sécurité : sauvegarde horodatée, on ne touche qu'à NOS entrées, fichier illisible (commentaires...) = on n'y touche pas.
"""
from __future__ import annotations
import datetime as dt, json, os, shutil, sys
from dataclasses import dataclass
from pathlib import Path

NAMES = {"read": "vmloom-read", "exec": "vmloom-exec", "full": "vmloom-full"}


def _claude_desktop_path() -> Path:
    """Chemins documentés par modelcontextprotocol.io (connect-local-servers)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


# nom -> (chemin relatif au dossier OU fonction renvoyant un chemin absolu, clé JSON, "type": "stdio" ?)
TARGETS = {"vscode": (Path(".vscode") / "mcp.json", "servers", True),
           "portable": (Path(".mcp.json"), "mcpServers", False),                  # Claude Code, Copilot CLI...
           "cursor": (Path(".cursor") / "mcp.json", "mcpServers", False),         # projet
           "cursor-global": (lambda: Path.home() / ".cursor" / "mcp.json", "mcpServers", False),
           "claude-desktop": (_claude_desktop_path, "mcpServers", False),         # niveau utilisateur
           "gemini": (Path(".gemini") / "settings.json", "mcpServers", False),     # projet
           "gemini-global": (lambda: Path.home() / ".gemini" / "settings.json", "mcpServers", False)}
# Codex : TOML, géré à part (bloc délimité par des marqueurs, jamais le reste du fichier)
TOML_TARGETS = {"codex": Path(".codex") / "config.toml",
                "codex-global": lambda: Path.home() / ".codex" / "config.toml"}
ALL_TARGETS = {**TARGETS, **TOML_TARGETS}
_BEGIN = "# >>> vmloom (géré automatiquement : `vmloom client remove --target codex` pour retirer) >>>"
_END = "# <<< vmloom <<<"


@dataclass
class Result:
    status: str                 # created | updated | unreadable | removed | nothing
    path: Path
    names: list[str]
    backup: Path | None = None
    detail: str = ""


def build_entries(python: str | None = None, config_path: Path | None = None, with_type: bool = True) -> dict:
    out = {}
    for mode, name in NAMES.items():
        env = {"VMLOOM_MODE": mode}
        if config_path is not None:
            env["VMLOOM_CONFIG"] = str(config_path)
        entry = {"command": python or sys.executable, "args": ["-m", "vmloom", "serve"], "env": env}
        out[name] = {"type": "stdio", **entry} if with_type else entry
    return out


def target_path(target: str, directory: Path) -> tuple[Path, str, bool]:
    rel, key, with_type = TARGETS[target]
    if callable(rel):                      # cible au niveau utilisateur : le dossier courant est ignoré
        return rel(), key, with_type
    return Path(directory) / rel, key, with_type


def _load(path: Path):
    if not path.exists():
        return {}, True
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}, True
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None, False                 # commentaires JSONC, virgules finales... : on ne touche pas
    return (data, True) if isinstance(data, dict) else (None, False)


def toml_path(target: str, directory: Path) -> Path:
    rel = TOML_TARGETS[target]
    return rel() if callable(rel) else Path(directory) / rel


def toml_block(python: str | None = None, config_path: Path | None = None) -> str:
    q = json.dumps                                          # une chaîne JSON est une chaîne TOML valide (échappements identiques)
    lines = [_BEGIN]
    for name, e in build_entries(python, config_path, with_type=False).items():
        env = ", ".join(f"{k} = {q(v)}" for k, v in e["env"].items())
        lines += [f"[mcp_servers.{name}]", f"command = {q(e['command'])}", f"args = [{', '.join(q(a) for a in e['args'])}]",
                  "startup_timeout_sec = 30", f"env = {{ {env} }}", ""]
    lines.append(_END)
    return "\n".join(lines) + "\n"


def _toml_split(text: str):
    """(avant, après) si notre bloc existe ; (texte, None) sinon."""
    a, b = text.find(_BEGIN), text.find(_END)
    if a == -1 and b == -1:
        return text, None
    if a == -1 or b == -1 or b < a:
        raise ValueError("markers damaged")
    return text[:a], text[b + len(_END):].lstrip("\n")


def _toml_add(target, directory, config_path, python, dry_run) -> Result:
    import tomllib
    path = toml_path(target, directory)
    names = list(NAMES.values())
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        before, after = _toml_split(text)
        data = tomllib.loads(text) if text.strip() else {}
    except (ValueError, tomllib.TOMLDecodeError) as e:
        return Result("unreadable", path, names, detail=f"not valid TOML or damaged markers ({e}) - left untouched")
    if after is None and any(n in (data.get("mcp_servers") or {}) for n in names):
        return Result("unreadable", path, names, detail="vmloom entries already exist outside the managed block - left untouched")
    block = toml_block(python, config_path)
    new = (before.rstrip("\n") + "\n\n" if before.strip() else "") + block + (("\n" + after) if after else "")
    try:
        tomllib.loads(new)                                  # on ne livre jamais un fichier invalide
    except tomllib.TOMLDecodeError as e:
        return Result("unreadable", path, names, detail=f"generated TOML invalid ({e}) - left untouched")
    existed = path.exists()
    if dry_run:
        return Result("updated" if existed else "created", path, names)
    backup = None
    path.parent.mkdir(parents=True, exist_ok=True)
    if existed:
        backup = path.with_name(path.name + f".bak-{dt.datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(path, backup)
    path.write_text(new, encoding="utf-8")
    return Result("updated" if existed else "created", path, names, backup)


def _toml_remove(target, directory) -> Result:
    path = toml_path(target, directory)
    if not path.exists():
        return Result("nothing", path, [])
    text = path.read_text(encoding="utf-8")
    try:
        before, after = _toml_split(text)
    except ValueError:
        return Result("unreadable", path, [], detail="damaged markers - left untouched")
    if after is None:
        return Result("nothing", path, [])
    backup = path.with_name(path.name + f".bak-{dt.datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(path, backup)
    path.write_text(before.rstrip("\n") + ("\n\n" + after if after.strip() else "\n" if before.strip() else ""), encoding="utf-8")
    return Result("removed", path, list(NAMES.values()), backup)


def add(target: str, directory: Path, config_path: Path | None = None, python: str | None = None,
        dry_run: bool = False) -> Result:
    if target in TOML_TARGETS:
        return _toml_add(target, directory, config_path, python, dry_run)
    path, key, with_type = target_path(target, directory)
    entries = build_entries(python, config_path, with_type)
    data, ok = _load(path)
    if not ok:
        return Result("unreadable", path, list(entries), detail="not plain JSON (comments?) - left untouched")
    section = data.get(key)
    if section is not None and not isinstance(section, dict):
        return Result("unreadable", path, list(entries), detail=f'"{key}" is not an object')
    existed = path.exists()
    section = dict(section or {})
    section.update(entries)
    data[key] = section
    if dry_run:
        return Result("updated" if existed else "created", path, list(entries))
    backup = None
    path.parent.mkdir(parents=True, exist_ok=True)
    if existed:
        backup = path.with_name(path.name + f".bak-{dt.datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(path, backup)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return Result("updated" if existed else "created", path, list(entries), backup)


def remove(target: str, directory: Path) -> Result:
    if target in TOML_TARGETS:
        return _toml_remove(target, directory)
    path, key, _ = target_path(target, directory)
    data, ok = _load(path)
    if not ok:
        return Result("unreadable", path, [], detail="not plain JSON - left untouched")
    section = (data or {}).get(key)
    ours = [n for n in NAMES.values() if isinstance(section, dict) and n in section]
    if not ours:
        return Result("nothing", path, [])
    backup = path.with_name(path.name + f".bak-{dt.datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(path, backup)
    for n in ours:
        del section[n]
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return Result("removed", path, ours, backup)
