"""Interactive, colored installer (and uninstaller).
Decorations belong here: `vmloom serve` NEVER writes decoration (stdout is the MCP protocol channel)."""
from __future__ import annotations
import asyncio, glob, json, platform, re, shutil, sys
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from . import __version__
from .banner import BANNER, GRADIENT
from . import clientconfig
from .config import Config, config_dir, default_config_path, render_config
from .errors import VmloomError
from .executor import Command, SubprocessExecutor
from .i18n import state_label, t
from .providers import PROVIDERS
from .service import Service

LABELS = {"virtualbox": "VirtualBox", "vmware": "VMware", "libvirt": "QEMU / libvirt", "hyperv": "Hyper-V", "proxmox": "Proxmox VE"}
TOTAL = 6


def symbols(console: Console) -> dict[str, str]:
    enc = getattr(console, "encoding", None) or "utf-8"
    try:
        "✔✘…".encode(enc)
        return {"ok": "✔", "ko": "✘", "dots": "…"}
    except (UnicodeEncodeError, LookupError):
        return {"ok": "[OK]", "ko": "[X]", "dots": "..."}


def parse_numbers(text: str, n: int) -> list[int] | None:
    text = text.strip()
    if not text:
        return []
    try:
        nums = [int(x) for x in re.split(r"[,\s]+", text) if x]
    except ValueError:
        return None
    if any(i < 1 or i > n for i in nums):
        return None
    return sorted(set(nums))


def detect_hypervisors() -> list[tuple[str, str, str]]:
    """Return [(label, 'ok'|'missing'|'soon', detail)]; nothing is modified."""
    rows = []
    ex = SubprocessExecutor()
    for name, cls in PROVIDERS.items():
        prov = cls(ex, {})
        label = LABELS.get(name, name)
        if not prov.available():
            rows.append((label, "missing", ""))
            continue
        detail = prov.bin
        if name == "virtualbox":
            try:
                res = asyncio.run(ex.run(Command(prov.bin, ("--version",), 10)))
                detail = f"{res.stdout}  {prov.bin}"
            except VmloomError:
                pass
        if not cls.validated:
            detail += "  (experimental)"
        rows.append((label, "ok", detail))
    return rows


async def selftest(cfg: Config, report: dict | None = None) -> int:
    from fastmcp import Client
    from .server import create_server
    svc = Service(cfg, source="installer")
    server = create_server(svc)
    if report is not None:
        report.update(svc.runtime)
    async with Client(server) as client:
        if cfg.exposure == "code":
            r = await client.call_tool("execute", {"code": 'r = await call_tool("vm_list", {})\nlen(r["vms"])'})
            val = r.data if r.data is not None else json.loads(r.content[0].text)
            return int(val)
        r = await client.call_tool("vm_list", {})
        return len(r.data["vms"])


def run_installer(lang: str, yes: bool = False, plain: bool = False, no_test: bool = False,
                  console: Console | None = None, executor=None, config_path: Path | None = None,
                  detect=None, interactive: bool | None = None,
                  probe_providers: dict | None = None, client: str | None = None,
                  client_dir: Path | None = None) -> None:
    c = console or Console(no_color=plain, highlight=False)
    sym = symbols(c)
    if interactive is None:
        interactive = (not yes) and sys.stdin.isatty()

    def step(i: int, key: str):
        c.print(f"\n[bold cyan]{escape(f'[{i}/{TOTAL}]')}[/bold cyan] [bold]{t(key, lang)}[/bold]")

    # ---- banner (only in a real terminal, never with --plain) -------------------
    if not plain and c.is_terminal:
        for line, color in zip(BANNER.splitlines(), GRADIENT):
            c.print(Text(line, style=f"bold {color}"))
        c.print(Text(f"  {t('inst_tagline', lang)}  ·  v{__version__}", style="dim"))
    else:
        c.print(f"vmloom v{__version__} - {t('inst_tagline', lang)}")

    # ---- 1/5 system --------------------------------------------------------------
    step(1, "inst_step_system")
    c.print(f"  [green]{sym['ok']}[/green] {platform.system()} {platform.release()}  ·  Python {platform.python_version()}")

    # ---- 2/5 hyperviseurs --------------------------------------------------------
    step(2, "inst_step_hyp")
    with c.status(t("inst_detect", lang)):
        rows = (detect or detect_hypervisors)()
    table = Table(show_header=True, header_style="bold", box=None, padding=(0, 2))
    table.add_column(t("inst_col_hyp", lang))
    table.add_column(t("inst_col_status", lang))
    for label, kind, detail in rows:
        if kind == "ok":
            status = f"[green]{sym['ok']}[/green] {escape(detail)}"
        elif kind == "soon":
            status = f"[yellow]{sym['dots']}[/yellow] [dim]{t('inst_detected_soon', lang)}[/dim]"
        else:
            status = f"[red]{sym['ko']}[/red] [dim]{t('inst_not_found', lang)}[/dim]"
        table.add_row(label, status)
    c.print(table)

    # ---- 3/5 machines ------------------------------------------------------------
    step(3, "inst_step_vms")
    probe = Service(Config(mode="read", audit_log=None, providers=probe_providers or {}),
                    executor, source="installer")
    try:
        listing = asyncio.run(probe.vm_list())
    except VmloomError:
        listing = {"vms": [], "errors": []}
    vms = listing["vms"]
    if listing["errors"]:
        c.print(f"  [yellow]![/yellow] " + t("inst_vms_errors", lang,
                names=", ".join(e["provider"] for e in listing["errors"])))
    language, allow, caps = lang, ["*"], {}
    if vms:
        vt = Table(box=None, padding=(0, 2))
        vt.add_column(t("inst_col_n", lang), justify="right")
        vt.add_column(t("inst_col_prov", lang))
        vt.add_column(t("inst_col_vm", lang))
        vt.add_column(t("inst_col_state", lang))
        for i, v in enumerate(vms, 1):
            vt.add_row(str(i), v["provider"], escape(v["name"]), state_label(v["state"], lang))
        c.print(f"  {t('inst_vms_found', lang, n=len(vms))}")
        c.print(vt)
    else:
        c.print(f"  [dim]{t('inst_vms_none', lang)}[/dim]")

    if interactive:
        c.print()
        language = Prompt.ask(t("inst_ask_lang", lang), choices=["fr", "en"], default=lang, console=c)
        if vms:
            choice = Prompt.ask(t("inst_ask_visible", language), choices=["all", "choose"],
                                default="all", console=c)
            if choice == "choose":
                while True:
                    picked = parse_numbers(Prompt.ask(t("inst_ask_visible_nums", language), console=c, show_default=False), len(vms))
                    if picked:
                        break
                    c.print(f"[red]{t('inst_bad_numbers', language)}[/red]")
                allow = [glob.escape(vms[i - 1]["name"]) for i in picked]
            while True:
                prot = parse_numbers(Prompt.ask(t("inst_ask_protect", language), default="", console=c, show_default=False), len(vms))
                if prot is not None:
                    break
                c.print(f"[red]{t('inst_bad_numbers', language)}[/red]")
            caps = {glob.escape(vms[i - 1]["name"]): "read" for i in prot}

    # ---- 4/5 permissions ---------------------------------------------------------
    step(4, "inst_step_perm")
    mode = "read"
    c.print(Panel(f"[bold]read[/bold]  {t('inst_mode_read', language)}\n"
                  f"[bold]exec[/bold]  {t('inst_mode_exec', language)}\n"
                  f"[bold]full[/bold]  {t('inst_mode_full', language)}",
                  title=t("inst_modes_title", language), border_style="cyan"))
    if interactive:
        c.print()
        mode = Prompt.ask(t("inst_ask_mode", language), choices=["read", "exec", "full"], default="read", console=c)
    else:
        c.print(f"  [green]{sym['ok']}[/green] {mode}")

    # ---- 5/5 configuration + auto-test -------------------------------------------
    step(5, "inst_step_conf")
    path = config_path or default_config_path()
    write = True
    if path.exists():
        write = bool(interactive and Confirm.ask(t("inst_overwrite", language, path=path), default=False, console=c))
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_config(language, mode, allow, caps), encoding="utf-8")
        c.print(f"  [green]{sym['ok']}[/green] {t('inst_config_written', language, path=path)}")
    else:
        c.print(f"  [green]{sym['ok']}[/green] {t('inst_config_kept', language, path=path)}")

    if not no_test:
        try:
            cfg = Config.load(path)
            info: dict = {}
            with c.status("..."):
                n = asyncio.run(_selftest_with(cfg, executor, info))
            c.print(f"  [green]{sym['ok']}[/green] {t('inst_selftest_ok', language, n=n)}")
            if info.get("sandbox"):
                key = "sb_builtin" if info["sandbox"] == "builtin" else "sb_monty"
                c.print(f"  [green]{sym['ok']}[/green] {t(key, language)}")
                if info.get("note"):
                    c.print(f"    [dim]{escape(t('sb_why', language, reason=str(info['note'])[:160]))}[/dim]")
                    c.print(f"    [dim]{escape(t('sb_hint', language))}[/dim]")
        except Exception as e:  # A self-test failure must never crash the installer.
            c.print(f"  [red]{sym['ko']}[/red] {t('inst_selftest_ko', language, detail=escape(str(e)[:200]))}")

    # ---- 6/6 client MCP file -----------------------------------------------------------
    step(6, "inst_step_client")
    cfg_for_client = path if path != config_dir() / "config.yaml" else None
    snippet = {"servers": clientconfig.build_entries(sys.executable, cfg_for_client)}
    text = json.dumps(snippet, indent=2, ensure_ascii=False)
    snippet_file = path.parent / "mcp-snippet.json"
    snippet_file.write_text(text, encoding="utf-8")
    choice = client
    directory = client_dir or Path.cwd()
    if choice is None and interactive:
        choice = Prompt.ask(t("inst_ask_client", language), choices=["vscode", "portable", "copy"],
                            default="vscode", console=c)
        if choice != "copy":
            directory = Path(Prompt.ask(t("inst_ask_dir", language), default=str(directory), console=c))
    written = False
    if choice in ("vscode", "portable"):
        target, _, _ = clientconfig.target_path(choice, directory)
        preview = clientconfig.add(choice, directory, cfg_for_client, dry_run=True)
        go = preview.status != "unreadable"
        if go and interactive and target.exists():
            go = Confirm.ask(t("inst_client_confirm", language, path=target), default=True, console=c)
        if preview.status == "unreadable":
            c.print(f"  [yellow]![/yellow] " + escape(t("client_unreadable", language, path=target, detail=preview.detail)))
        elif go:
            res = clientconfig.add(choice, directory, cfg_for_client)
            written = True
            c.print(f"  [green]{sym['ok']}[/green] " + escape(t("client_created" if res.status == "created" else "client_updated", language, path=res.path)))
            if res.backup:
                c.print(f"    [dim]{escape(t('client_backup', language, path=res.backup))}[/dim]")
            c.print(f"    [dim]{escape(t('client_entries', language, names=', '.join(res.names)))}[/dim]")
            c.print(f"    [dim]{escape(t('client_modes_note', language))}[/dim]")
    if not written:
        c.print(t("inst_client_skipped", language))
        c.print(Panel(Syntax(text, "json", theme="ansi_dark", background_color="default") if not plain else text,
                      title=t("inst_snippet_title", language), border_style="blue"))
    c.print(f"[green]{sym['ok']}[/green] {t('inst_snippet_saved', language, path=snippet_file)}\n")
    c.print(Panel(t("inst_next_body", language), title=t("inst_next_title", language), border_style="green"))


async def _selftest_with(cfg: Config, executor, info: dict | None = None) -> int:
    if executor is None:
        return await selftest(cfg, info)
    from fastmcp import Client
    from .server import create_server
    svc = Service(cfg, executor, source="installer")
    server = create_server(svc)
    if info is not None:
        info.update(svc.runtime)
    async with Client(server) as client:
        r = await client.call_tool("execute", {"code": 'r = await call_tool("vm_list", {})\nlen(r["vms"])'})
        val = r.data if r.data is not None else json.loads(r.content[0].text)
        return int(val)


def run_uninstaller(lang: str, yes: bool = False, purge: bool = False, console: Console | None = None,
                    interactive: bool | None = None) -> None:
    c = console or Console(highlight=False)
    if interactive is None:
        interactive = sys.stdin.isatty()
    path = default_config_path()
    audit = path.parent / "audit.jsonl"
    try:
        audit = Config.load(path).audit_log or audit
    except Exception:
        pass
    files = [path, path.parent / "mcp-snippet.json"] + ([audit] if purge else [])
    existing = [p for p in files if p.exists()]
    if not existing:
        c.print(t("uninst_nothing", lang))
        return
    c.print(t("uninst_list", lang))
    for p in existing:
        c.print(f"  {escape(str(p))}")
    if not purge and audit.exists():
        c.print(f"[dim]{t('uninst_audit_kept', lang)}[/dim]")
    if not yes:
        if not interactive or not Confirm.ask(t("uninst_confirm", lang), default=False, console=c):
            return
    for p in existing:
        p.unlink(missing_ok=True)
    try:
        path.parent.rmdir()           # seulement si vide
    except OSError:
        pass
    c.print(t("uninst_done", lang))
