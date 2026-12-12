"""CLI bilingue FR/EN : même commande sous son nom anglais et son alias français."""
from __future__ import annotations
import asyncio, json, os, sys
from pathlib import Path

import typer

from .audit import Audit
from .config import Config, default_config_path, load_system_policy, system_policy_path, write_mode
from .errors import AmbiguousError, ConfigError, NotFoundError, NotSupportedError, PolicyError, StateError, VmloomError
from .humanize import humanize
from .i18n import ALIASES, detect_lang, state_label, t
from .policy import LEVELS
from .service import Service

try:
    _cfg0 = Config.load()
except Exception:
    _cfg0 = Config()
LANG = detect_lang(_cfg0.language)

EXIT_CODES = """\b
Exit codes / Codes de sortie
  0  OK
  1  problem found or operation failed / problème constaté ou opération échouée
  2  usage, not supported, missing tool or bad config / usage, non supporté, outil ou config manquant
  3  refused: permissions, confirmation, --force needed / refusé : permissions, confirmation, --force requis
  4  VM, snapshot or plan not found (or ambiguous) / introuvable (ou ambigu)
  5  wrong VM state for this action / état de la VM incompatible avec l'action
"""

app = typer.Typer(no_args_is_help=True, add_completion=True, epilog=EXIT_CODES, rich_markup_mode=None,
                  help="vmloom - universal virtualization MCP / MCP universel de virtualisation")
_state: dict = {"mode": None, "json": False}
JSON = typer.Option(False, "--json", help="Machine-readable output / Sortie lisible par un programme")
NO_HINT = {"collect", "collecter", "collect-scripts", "scripts-collecte", "import", "importer", "kit", "guide", "aide", "skills", "competences", "plan", "guest", "trial", "essai", "explain", "expliquer", "client", "init", "installer", "doctor", "diagnostic", "serve", "serveur", "validate", "valider",
           "uninstall", "desinstaller", "désinstaller"}


def _is_tty() -> bool:
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


@app.callback()
def _global(ctx: typer.Context,
            mode: str = typer.Option(None, "--mode", help="read | exec | full (can only LOWER the ceiling / ne peut que baisser le plafond)")):
    _state["mode"] = mode
    if (ctx.invoked_subcommand and ctx.invoked_subcommand not in NO_HINT and "--json" not in sys.argv[1:]
            and not default_config_path().exists()):
        typer.echo(t("no_config_hint", LANG), err=True)


def _sub_late(app_, names, help_key):
    def deco(fn):
        app_.command(names[0], help=t(help_key, LANG))(fn)
        for alias in names[1:]:
            app_.command(alias, hidden=True, help=t(help_key, LANG))(fn)
        return fn
    return deco


def command(canonical: str, help_key: str):
    def deco(fn):
        app.command(canonical, help=t(help_key, LANG))(fn)
        for alias in ALIASES.get(canonical, []):
            app.command(alias, hidden=True, help=t(help_key, LANG))(fn)
        return fn
    return deco


def exit_code(e: VmloomError) -> int:
    """Code de sortie documenté (voir EXIT_CODES)."""
    if isinstance(e, PolicyError) or e.key in ("confirm_required", "force_required", "mode_exceeds"):
        return 3
    if isinstance(e, (NotFoundError, AmbiguousError)) or e.key in ("plan_unknown", "job_unknown"):
        return 4
    if isinstance(e, StateError):
        return 5
    if isinstance(e, (NotSupportedError, ConfigError)) or e.key in ("invalid_name", "tool_missing", "no_provider", "plan_invalid", "bundle_invalid", "bundle_schema"):
        return 2
    return 1


def _fail(e: VmloomError):
    code = exit_code(e)
    if _state["json"]:
        typer.echo(json.dumps({"ok": False, "error": {"key": e.key, "message": str(e), "exit_code": code}}, ensure_ascii=False))
    else:
        typer.echo(e.localized(LANG), err=True)
    raise typer.Exit(code)


def _j(json_: bool) -> bool:
    _state["json"] = bool(json_)
    return bool(json_)


def _svc(source: str = "cli") -> Service:
    try:
        cfg = Config.load()
        if _state["mode"]:
            cfg.apply_mode(_state["mode"])
        return Service(cfg, source=source, tty=_is_tty())
    except VmloomError as e:
        _fail(e)


def _run(coro):
    try:
        return asyncio.run(coro)
    except VmloomError as e:
        _fail(e)


def _dump(data) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _show(result: dict, json_: bool = False):
    if json_:
        _dump(result)
    elif result.get("dry_run"):
        typer.echo(t("dry_title", LANG))
        for c in result["would_run"]:
            typer.echo(f"  {c}")
    else:
        typer.echo(result.get("message") or json.dumps(result, ensure_ascii=False, indent=2))
        for w in result.get("warnings") or []:
            typer.echo(f"  ! {w}", err=True)


DRY = typer.Option(False, "--dry-run", help=t("opt_dry", LANG))


@command("list", "cli_list")
def list_cmd(state: str = typer.Option(None, "--state"),
             provider: str = typer.Option(None, "--provider"), json_: bool = JSON):
    _j(json_)
    res = _run(_svc().vm_list(provider=provider, state=state))
    if json_:
        _dump(res)
        raise typer.Exit(1 if res["errors"] and not res["vms"] else 0)
    for v in res["vms"]:
        typer.echo(f'{v["provider"]:<11} {v["name"]:<28} {state_label(v["state"], LANG):<12} {v["id"]}')
    for e in res["errors"]:
        typer.echo(f'[{e["provider"]}] {humanize(e["error"], LANG)}', err=True)


@command("info", "cli_info")
def info_cmd(vm: str, json_: bool = JSON):
    _j(json_)
    typer.echo(json.dumps(_run(_svc().vm_info(vm))["vm"], ensure_ascii=False, indent=2))


@command("start", "cli_start")
def start_cmd(vm: str,
              headless: bool = typer.Option(True, "--headless/--gui", help=t("opt_headless", LANG)),
              dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    _show(_run(_svc().vm_start(vm, headless, dry_run=dry_run)), json_)


@command("stop", "cli_stop")
def stop_cmd(vm: str,
             force: bool = typer.Option(False, "--force", help=t("opt_force", LANG)),
             dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    s = _svc()
    _show(_run(s.vm_poweroff(vm, True, dry_run=dry_run) if force else s.vm_shutdown(vm, dry_run=dry_run)), json_)


@command("pause", "cli_pause")
def pause_cmd(vm: str, dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    _show(_run(_svc().vm_pause(vm, dry_run=dry_run)), json_)


@command("resume", "cli_resume")
def resume_cmd(vm: str, dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    _show(_run(_svc().vm_resume(vm, dry_run=dry_run)), json_)


@command("save", "cli_save")
def save_cmd(vm: str, dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    _show(_run(_svc().vm_save_state(vm, dry_run=dry_run)), json_)


# ---- snapshots : vmloom snapshot list|take|restore|delete ---------------------------------------------------------
snapshot_app = typer.Typer(no_args_is_help=True, help=t("cli_snapshot", LANG))
app.add_typer(snapshot_app, name="snapshot")
app.add_typer(snapshot_app, name="instantane", hidden=True)


@_sub_late(snapshot_app, ["list", "lister"], "cli_snapshot_list")
def snapshot_list_cmd(vm: str, json_: bool = JSON):
    _j(json_)
    res = _run(_svc().snapshot_list(vm))
    if json_:
        _dump(res)
    else:
        typer.echo("\n".join(res["snapshots"]) or t("no_snapshots", LANG))


@command("snapshots", "cli_snapshot_list")                      # ancienne forme, conservée : = snapshot list
def snapshots_cmd(vm: str, json_: bool = JSON):
    snapshot_list_cmd(vm, json_)


@_sub_late(snapshot_app, ["take", "prendre"], "cli_snapshot_take")
def snapshot_take_cmd(vm: str, name: str, dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    _show(_run(_svc().snapshot_take(vm, name, dry_run=dry_run)), json_)


def _confirm_destructive(svc: Service, vm: str, name: str, action_key: str, yes: bool) -> str:
    """Retaper le NOM EXACT de la VM (comme `permissions --set`), sauf --yes explicite (scripts)."""
    shown = _run(svc.vm_info(vm))["vm"]["name"]
    if yes:
        return shown
    if not _is_tty():
        typer.echo(t("confirm_need_tty", LANG), err=True)
        raise typer.Exit(3)
    typer.echo(t(action_key, LANG, vm=shown, name=name))
    if typer.prompt(t("confirm_type_vm", LANG, vm=shown)).strip() != shown:
        typer.echo(t("perm_cancelled", LANG))
        raise typer.Exit(3)
    return shown


@_sub_late(snapshot_app, ["restore", "restaurer"], "cli_snapshot_restore")
def snapshot_restore_cmd(vm: str, name: str, yes: bool = typer.Option(False, "--yes", "-y", help=t("opt_yes_destructive", LANG)),
                         dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    s = _svc()
    confirm = None if dry_run else _confirm_destructive(s, vm, name, "snap_restore_warn", yes)
    _show(_run(s.snapshot_restore(vm, name, confirm=confirm, dry_run=dry_run)), json_)


@_sub_late(snapshot_app, ["delete", "supprimer"], "cli_snapshot_delete")
def snapshot_delete_cmd(vm: str, name: str, yes: bool = typer.Option(False, "--yes", "-y", help=t("opt_yes_destructive", LANG)),
                        dry_run: bool = DRY, json_: bool = JSON):
    _j(json_)
    s = _svc()
    confirm = None if dry_run else _confirm_destructive(s, vm, name, "snap_delete_warn", yes)
    _show(_run(s.snapshot_delete(vm, name, confirm=confirm, dry_run=dry_run)), json_)


def _set_ceiling(cfg: Config, level: str) -> None:
    if level not in LEVELS:
        typer.echo(t("mode_invalid", LANG, mode=level), err=True)
        raise typer.Exit(1)
    sysp = cfg.system
    smax = sysp.max_mode if sysp and sysp.loaded else "full"
    if LEVELS[level] > LEVELS[smax]:
        typer.echo(t("perm_exceeds_system", LANG, path=sysp.path, max=smax), err=True)
        raise typer.Exit(1)
    current = cfg.file_mode or cfg.mode_ceiling
    if level == current:
        typer.echo(t("perm_same", LANG, mode=level))
        return
    tty = _is_tty()
    if LEVELS[level] > LEVELS[current]:                      # MONTER : humain devant un terminal
        if not tty:
            typer.echo(t("perm_need_tty", LANG), err=True)
            raise typer.Exit(1)
        what = t("perm_what_full" if level == "full" else "perm_what_exec", LANG)
        typer.echo(t("perm_warn", LANG, mode=level, what=what))
        if typer.prompt(t("perm_confirm", LANG, mode=level)).strip() != level:
            typer.echo(t("perm_cancelled", LANG))
            raise typer.Exit(1)
    path = cfg.path or default_config_path()
    try:
        write_mode(path, level)
    except OSError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1)
    Audit(cfg.audit_log).write(**{"source": "cli", "tty": tty, "tool": "permissions_set",
                                  "from": current, "to": level, "allowed": True})
    typer.echo(t("perm_done", LANG, mode=level))


@command("permissions", "cli_perms")
def permissions_cmd(set_: str = typer.Option(None, "--set", help=t("opt_set", LANG)), json_: bool = JSON):
    _j(json_)
    try:
        cfg = Config.load()
    except VmloomError as e:
        _fail(e)
    if set_ is not None:
        _set_ceiling(cfg, set_)
        return
    if json_:
        _dump(Service(cfg).policy_show())
        return
    typer.echo(t("perm_show_ceiling", LANG, ceiling=cfg.mode_ceiling, mode=cfg.mode))
    sysp = cfg.system
    state = (t("perm_system_cap", LANG, path=sysp.path, max=sysp.max_mode)
             if sysp and sysp.loaded else t("perm_system_none", LANG))
    typer.echo(t("perm_system", LANG, state=state))
    typer.echo(json.dumps(Service(cfg).policy_show(), ensure_ascii=False, indent=2))


@command("audit", "cli_audit")
def audit_cmd(n: int = typer.Option(20, "-n"), json_: bool = JSON):
    _j(json_)
    entries = _svc().audit_tail(n)["entries"]
    if json_:
        _dump({"entries": entries})
        return
    for e in entries:
        typer.echo(json.dumps(e, ensure_ascii=False))


@command("doctor", "cli_doctor")
def doctor_cmd(refresh_probe: bool = typer.Option(False, "--retest", help="Re-test Code Mode now (ignore the 24 h cache) / Retester le Code Mode maintenant")):
    from . import __version__
    from .executor import Command, SubprocessExecutor
    from .providers import PROVIDERS
    ok, ko, warn, skip = (t(k, LANG) for k in ("doctor_ok", "doctor_ko", "doctor_warn", "doctor_skip"))
    typer.echo(f"vmloom {__version__} | python {sys.version.split()[0]} | lang={LANG}")
    cfg_path = default_config_path()
    typer.echo(f"[{ok if cfg_path.exists() else skip}] config: {cfg_path}" + ("" if cfg_path.exists() else " (absent : valeurs par défaut / not found: defaults)"))
    try:
        cfg = Config.load()
    except VmloomError as e:
        typer.echo(f"[{ko}] {e.localized(LANG)}")
        raise typer.Exit(1)
    typer.echo(f"[{ok}] mode={cfg.mode} (ceiling={cfg.mode_ceiling}) exposure={cfg.exposure}")
    ex = SubprocessExecutor()
    for name, cls in PROVIDERS.items():
        prov = cls(ex, cfg.provider_cfg(name))
        label = {"virtualbox": "VirtualBox", "vmware": "VMware", "libvirt": "QEMU/libvirt", "hyperv": "Hyper-V", "proxmox": "Proxmox VE"}.get(name, name)
        if not prov.available():
            typer.echo(f"[{skip}] " + t("doctor_provider_missing", LANG, name=label))
            continue
        extra = ""
        if name == "virtualbox":
            try:
                extra = f" ({asyncio.run(ex.run(Command(prov.bin, ('--version',), 10))).stdout})"
            except VmloomError:
                pass
        if not cls.validated:
            extra += t("doctor_experimental", LANG)
        typer.echo(f"[{ok}] " + t("doctor_provider_ok", LANG, name=label, path=prov.bin, extra=extra))
    if os.name != "nt" and sys.platform != "darwin" and "libvirt" in PROVIDERS:
        lib = PROVIDERS["libvirt"](ex, cfg.provider_cfg("libvirt"))
        if lib.available():
            if os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK):
                typer.echo(f"[{ok}] /dev/kvm accessible")
            else:
                typer.echo(f"[{warn}] " + t("doctor_kvm", LANG))
    sysp = cfg.system or load_system_policy()
    if sysp.loaded:
        typer.echo(f"[{ok}] " + t("doctor_policy_loaded", LANG, path=sysp.path, max=sysp.max_mode))
        if sysp.writable_by_user:
            typer.echo(f"[{warn}] " + t("doctor_policy_writable", LANG))
    else:
        typer.echo(f"[{skip}] " + t("doctor_policy_none", LANG, path=system_policy_path()))
    try:
        from fastmcp import __version__ as fv
        from fastmcp.experimental.transforms.code_mode import CodeMode  # noqa: F401
        from .server import probe_monty
        typer.echo(f"[{ok}] fastmcp {fv} (Code Mode)")
        good, reason = (False, None) if cfg.sandbox == "builtin" else probe_monty(cache_dir=cfg.data_dir, refresh=refresh_probe)
        if cfg.sandbox == "builtin":
            typer.echo(f"[{ok}] " + t("sb_builtin_chosen", LANG))
        elif good:
            typer.echo(f"[{ok}] " + t("sb_monty", LANG))
        else:
            typer.echo(f"[{warn}] " + t("sb_builtin", LANG))
            typer.echo(f"      {t('sb_why', LANG, reason=reason)}")
            typer.echo(f"      {t('sb_hint', LANG)}")
    except Exception as e:
        typer.echo(f"[{ko}] Code Mode: {e}")
    try:
        if cfg.audit_log:
            cfg.audit_log.parent.mkdir(parents=True, exist_ok=True)
            cfg.audit_log.open("a").close()
        typer.echo(f"[{ok}] audit: {cfg.audit_log}")
    except OSError as e:
        typer.echo(f"[{ko}] audit: {e}")


@command("init", "cli_init")
def init_cmd(yes: bool = typer.Option(False, "--yes", "-y", help="Accept defaults / Accepter les défauts"),
             plain: bool = typer.Option(False, "--plain", help="No colors, no banner / Sans couleurs ni bannière"),
             no_test: bool = typer.Option(False, "--no-test", help="Skip the self-test / Sans auto-test"),
             client: str = typer.Option(None, "--client", help="vscode | portable | copy"),
             client_dir: Path = typer.Option(None, "--client-dir", help=t("opt_dir", LANG))):
    from .installer import run_installer
    run_installer(LANG, yes=yes, plain=plain, no_test=no_test, client=client, client_dir=client_dir)


client_app = typer.Typer(no_args_is_help=True, help=t("cli_client", LANG))
app.add_typer(client_app, name="client")


def _client_cmd(names, help_key):
    def deco(fn):
        client_app.command(names[0], help=t(help_key, LANG))(fn)
        for alias in names[1:]:
            client_app.command(alias, hidden=True, help=t(help_key, LANG))(fn)
        return fn
    return deco


@_client_cmd(["add", "ajouter"], "cli_client_add")
def client_add(target: str = typer.Option("vscode", "--target", help=t("opt_target", LANG)),
               directory: Path = typer.Option(None, "--dir", help=t("opt_dir", LANG)),
               dry_run: bool = typer.Option(False, "--dry-run", help=t("opt_dry", LANG))):
    from . import clientconfig
    if target not in clientconfig.ALL_TARGETS:
        typer.echo(t("opt_target", LANG), err=True)
        raise typer.Exit(1)
    cfg_path = default_config_path()
    from .config import config_dir
    res = clientconfig.add(target, directory or Path.cwd(), None if cfg_path == config_dir() / "config.yaml" else cfg_path,
                           dry_run=dry_run)
    if res.status == "unreadable":
        typer.echo(t("client_unreadable", LANG, path=res.path, detail=res.detail), err=True)
        if target in clientconfig.TOML_TARGETS:
            typer.echo(clientconfig.toml_block())
        else:
            typer.echo(json.dumps({"servers": clientconfig.build_entries()}, indent=2))
        raise typer.Exit(1)
    if dry_run:
        typer.echo(t("dry_title", LANG))
    typer.echo(t("client_created" if res.status == "created" else "client_updated", LANG, path=res.path))
    if res.backup:
        typer.echo(t("client_backup", LANG, path=res.backup))
    typer.echo(t("client_entries", LANG, names=", ".join(res.names)))
    typer.echo(t("client_modes_note", LANG))


@_client_cmd(["remove", "retirer"], "cli_client_remove")
def client_remove(target: str = typer.Option("vscode", "--target", help=t("opt_target", LANG)),
                  directory: Path = typer.Option(None, "--dir", help=t("opt_dir", LANG))):
    from . import clientconfig
    if target not in clientconfig.ALL_TARGETS:
        typer.echo(t("opt_target", LANG), err=True)
        raise typer.Exit(1)
    res = clientconfig.remove(target, directory or Path.cwd())
    if res.status == "removed":
        typer.echo(t("client_removed", LANG, names=", ".join(res.names), path=res.path))
    elif res.status == "unreadable":
        typer.echo(t("client_unreadable", LANG, path=res.path, detail=res.detail), err=True)
        raise typer.Exit(1)
    else:
        typer.echo(t("client_nothing", LANG, path=res.path))


@command("uninstall", "cli_uninstall")
def uninstall_cmd(yes: bool = typer.Option(False, "--yes", "-y"),
                  purge: bool = typer.Option(False, "--purge", help="Also remove the audit log / Supprimer aussi le journal")):
    from .installer import run_uninstaller
    run_uninstaller(LANG, yes=yes, purge=purge)


@command("health", "cli_health")
def health_cmd(vm: str = typer.Argument(None), provider: str = typer.Option(None, "--provider"),
               all_: bool = typer.Option(False, "--all", help="Also list healthy VMs / Lister aussi les VM saines"),
               no_record: bool = typer.Option(False, "--no-record", help="Do not update the inventory journal / Ne pas mettre à jour le journal"),
               json_: bool = JSON):
    _j(json_)
    res = _run(_svc().vm_health(vm, provider, record=not no_record, only_problems=not all_))
    sm = res["summary"]
    if json_:
        _dump(res)
        raise typer.Exit(1 if sm["ko"] or (res["errors"] and not res["vms"] and not res["disappeared"]) else 0)
    for e in res["errors"]:
        typer.echo(f'[{e["provider"]}] {e["error"][:160]}' + (f'  ->  {humanize(e["hint"], LANG)}' if e.get("hint") else ""), err=True)
    for r in res["vms"]:
        typer.echo(f'{r["health"].upper():<8} {r["provider"]:<10} {r["vm"]}')
        for f in r["findings"]:
            typer.echo(f'   - {f["rule"]}: {f["status"]} ({f["confidence"]}) {f["evidence"]}')
            for n in f["next"]:
                typer.echo(f"       > {humanize(n, LANG, r['vm'])}")
    for d in res["disappeared"]:
        typer.echo(f'{t("health_gone", LANG)}  {d["evidence"]}')
        for n in d["next"]:
            typer.echo(f"       > {humanize(n, LANG)}")
    if res["appeared"]:
        typer.echo(t("health_new", LANG, names=", ".join(a["vm"] for a in res["appeared"])))
    if res["errors"] and not res["vms"] and not res["disappeared"]:
        typer.echo(t("health_incomplete", LANG, n=res["checked"], names=", ".join(e["provider"] for e in res["errors"])))
        raise typer.Exit(1)
    if not res["vms"] and not res["disappeared"]:
        typer.echo(t("health_ok", LANG, n=res["checked"]))
    else:
        typer.echo(t("health_summary", LANG, n=res["checked"], **sm))
    raise typer.Exit(1 if sm["ko"] else 0)


@command("explain", "cli_explain")
def explain_cmd(query: str = typer.Argument(..., help="VML-E0xx / message"), json_: bool = JSON):
    from .diagnostics import describe, find_issues, get_issue
    _j(json_)
    one = get_issue(query)
    found = [one] if one else find_issues(query, limit=5)
    if json_:
        _dump({"matches": [describe(i, LANG) for i in found]})
        raise typer.Exit(0 if found else 1)
    if not found:
        typer.echo(humanize(t("explain_none", LANG), LANG))
        raise typer.Exit(1)
    for i in found:
        d = describe(i, LANG)
        typer.echo(f'{d["code"]}  {d["title"]}\n  {d["why"]}\n  {t("explain_fixes", LANG)}')
        for fx in d["fixes"]:
            typer.echo(f"   - {humanize(fx, LANG)}")


@command("logs", "cli_logs")
def logs_cmd(vm: str, lines: int = typer.Option(60, "--lines", "-n"),
             errors: bool = typer.Option(False, "--errors", help="Only error-like lines / Seulement les lignes d'erreur"),
             json_: bool = JSON):
    _j(json_)
    res = _run(_svc().vm_logs(vm, lines, errors))
    if json_:
        _dump(res)
        return
    typer.echo(f'# {res["path"]}' + ("  (début tronqué)" if res["truncated"] else ""))
    typer.echo("\n".join(res["lines"]))


@command("guide", "cli_guide")
def guide_cmd():
    from .guide import GUIDE
    typer.echo(GUIDE["fr" if LANG == "fr" else "en"])


def _sub(app_, names, help_key):
    def deco(fn):
        app_.command(names[0], help=t(help_key, LANG))(fn)
        for alias in names[1:]:
            app_.command(alias, hidden=True, help=t(help_key, LANG))(fn)
        return fn
    return deco


# ---- plans ------------------------------------------------------------------------------------------------
plan_app = typer.Typer(no_args_is_help=True, help=t("cli_plan", LANG))
app.add_typer(plan_app, name="plan")


@_sub(plan_app, ["list", "lister"], "cli_plan")
def plan_list_cmd(json_: bool = JSON):
    _j(json_)
    plans = _svc().plan_list()["plans"]
    if json_:
        _dump({"plans": plans})
        return
    for p in plans:
        typer.echo(f'{p["id"]}  {p["status"]:<9} {"approuvé" if p["approved"] and LANG == "fr" else ("approved" if p["approved"] else "-"):<9} '
                   f'{p["provider"]}:{p["vm"]}  {p["title"]}  ({p["steps"]})')


@_sub(plan_app, ["show", "voir"], "cli_plan")
def plan_show_cmd(plan_id: str):
    try:
        typer.echo(json.dumps(_svc().plan_show(plan_id), ensure_ascii=False, indent=2))
    except VmloomError as e:
        _fail(e)


@_sub(plan_app, ["approve", "approuver"], "cli_plan")
def plan_approve_cmd(plan_id: str):
    from . import plans as P
    svc = _svc()
    try:
        plan = P.Store(svc.cfg.data_dir).load_plan(plan_id)
    except VmloomError as e:
        _fail(e)
    typer.echo(t("plan_approve_warn", LANG, ident=plan["id"], vm=plan["vm"], provider=plan["provider"], title=plan["title"]))
    for i, st in enumerate(plan["steps"], 1):
        typer.echo(f'  {i}. ' + ", ".join(f"{k}={v}" for k, v in st.items()))
    if not _is_tty():
        typer.echo(t("perm_need_tty", LANG), err=True)
        raise typer.Exit(1)
    if typer.prompt(t("plan_approve_confirm", LANG)).strip() != plan["id"]:
        typer.echo(t("perm_cancelled", LANG))
        raise typer.Exit(1)
    try:
        P.approve(P.Store(svc.cfg.data_dir), plan["id"])
    except VmloomError as e:
        _fail(e)
    svc.audit.write(source="cli", tty=True, tool="plan_approved", plan=plan["id"], vm=plan["vm"], allowed=True)
    typer.echo(t("plan_approved", LANG, ttl=plan["ttl_s"]))


@_sub(plan_app, ["apply", "appliquer"], "cli_plan")
def plan_apply_cmd(plan_id: str):
    job = _run(_svc().plan_apply(plan_id))
    for st in job["steps"]:
        typer.echo(f'  {st["i"]}. {st["op"]:<13} {st["status"]:<7} {st.get("detail", "")}')
    typer.echo(f'{job["status"].upper()}' + (f' - {job["error"]}' if job.get("error") else ""))
    raise typer.Exit(0 if job["status"] == "done" else 1)


# ---- invité --------------------------------------------------------------------------------------------------
guest_app = typer.Typer(no_args_is_help=True, help="Inside the VMs / À l'intérieur des VM")
app.add_typer(guest_app, name="guest")


@_sub(guest_app, ["ip"], "cli_info")
def guest_ip_cmd(vm: str, json_: bool = JSON):
    _j(json_)
    res = _run(_svc().guest_ip(vm))
    if json_:
        _dump(res)
        return
    typer.echo(", ".join(res["ips"]) or (res["hint"] or ""))


@_sub(guest_app, ["inspect", "inspecter"], "cli_info")
def guest_inspect_cmd(vm: str, host: str = typer.Option(None, "--host"), user: str = typer.Option(None, "--user")):
    typer.echo(json.dumps(_run(_svc().guest_inspect(vm, host, user)), ensure_ascii=False, indent=2))


@_sub(guest_app, ["check", "verifier"], "cli_info")
def guest_check_cmd(vm: str):
    res = _run(_svc().guest_inspect(vm))
    g = res["guest"]
    typer.echo(f'OK  {res["target"]["user"]}@{res["target"]["host"]}  {g["os"]}  ({g["hostname"]})')
    typer.echo(f'    IPv4: {", ".join(a for i in g["interfaces"] for a in i["ipv4"])}   passerelle/gateway: {g["gateway"]}   DNS: {", ".join(g["dns"])}')
    if g["failed_units"]:
        typer.echo(f'    services en échec / failed: {", ".join(g["failed_units"])}')


@_sub(guest_app, ["prepare", "preparer", "préparer"], "cli_info")
def guest_prepare_cmd(vm: str, user: str = typer.Option(None, "--user"), yes: bool = typer.Option(False, "--yes", "-y")):
    svc = _svc()
    key_exists = (svc.cfg.data_dir / "keys" / "id_ed25519").exists() if svc.cfg.data_dir else False
    if not key_exists and not yes:
        if not _is_tty() or not typer.confirm("Créer la clé SSH de vmloom ? / Create vmloom's SSH key?", default=True):
            typer.echo(t("perm_need_tty", LANG), err=True)
            raise typer.Exit(1)
    res = _run(svc.guest_prepare(vm, user, create_key=True, lang=LANG))
    typer.echo(res["note"] + "\n")
    if res["detected_ips"]:
        typer.echo(f'IP: {", ".join(res["detected_ips"])}\n')
    for fam, cmds in res["steps"].items():
        typer.echo(f"# {fam}")
        for c_ in cmds:
            typer.echo(c_)
        typer.echo("")
    typer.echo(f'-> {res["then"]}')


# ---- skills VS Code ----------------------------------------------------------------------------------------------
skills_app = typer.Typer(no_args_is_help=True, help=t("cli_skills", LANG))
app.add_typer(skills_app, name="skills")


@_sub(skills_app, ["install", "installer"], "cli_skills_install")
def skills_install_cmd(where: str = typer.Option("workspace", "--where", help="workspace | user"),
                       directory: Path = typer.Option(None, "--dir", help=t("opt_dir", LANG)),
                       force: bool = typer.Option(False, "--force")):
    from . import skills as S
    base = (Path.home() / ".copilot" / "skills") if where == "user" else ((directory or Path.cwd()) / ".github" / "skills")
    res = S.install(base, LANG, force)
    if res["written"]:
        typer.echo(t("skills_done", LANG, dir=res["dir"], written=", ".join(res["written"])))
    if res["skipped"]:
        typer.echo(t("skills_skipped", LANG, skipped=", ".join(res["skipped"])))
    typer.echo(t("skills_use", LANG))


@_sub(skills_app, ["list", "lister"], "cli_skills")
def skills_list_cmd():
    from . import skills as S
    for sk in S.SKILLS:
        typer.echo(f'/{sk["name"]:<20} {sk["desc"]["fr" if LANG == "fr" else "en"]}')


# ---- kit USB : intégrité -------------------------------------------------------------------------------------
kit_app = typer.Typer(no_args_is_help=True, help="USB kit / Kit USB")
app.add_typer(kit_app, name="kit")


@_sub(kit_app, ["verify", "verifier", "vérifier"], "cli_doctor")
def kit_verify_cmd(directory: Path = typer.Option(None, "--dir"), deep: bool = typer.Option(False, "--deep", help="Also check contents (slower) / Vérifier aussi le contenu (plus long)")):
    from .kit import verify
    root = directory or (Path(os.environ["VMLOOM_KIT_DIR"]) if os.environ.get("VMLOOM_KIT_DIR") else None)
    if root is None:
        typer.echo("Pas de kit (VMLOOM_KIT_DIR absent) / Not a kit (VMLOOM_KIT_DIR not set).", err=True)
        raise typer.Exit(2)
    r = verify(root, deep)
    if r["ok"]:
        typer.echo(f'OK  kit intact / intact kit: {r["checked"]} fichiers/files')
        return
    if r["reason"] == "no_manifest":
        typer.echo("ATTENTION / WARNING: kit-manifest.json absent: kit incomplet / incomplete kit.", err=True)
    else:
        typer.echo(f'PROBLEME / PROBLEM: {r["n_missing"]} manquant(s)/missing, {r["n_bad"]} abîmé(s)/damaged', err=True)
        for f in (r["missing"] + r["bad"])[:8]:
            typer.echo(f"   - {f}", err=True)
    typer.echo("-> Recopiez le kit en entier, puis ÉJECTEZ la clé avant de la retirer. / Copy the whole kit again, then EJECT the drive before removing it.", err=True)
    raise typer.Exit(1)


# ---- essai guidé sur SA VM -------------------------------------------------------------------------------------
@command("trial", "cli_trial")
def trial_cmd(vm: str = typer.Argument(None, help='VM name or provider:name / nom ou fournisseur:nom'),
              out: Path = typer.Option(None, "--out")):
    from .validate import run_validation
    svc = _svc()
    ref = vm
    if not ref:
        res = _run(svc.vm_list())
        off = [v for v in res["vms"] if v["state"] in ("poweroff", "saved")]
        if not off:
            typer.echo(t("pick_none", LANG), err=True)
            raise typer.Exit(1)
        for i, v in enumerate(off, 1):
            typer.echo(f'{i}) {v["provider"]:<11} {v["name"]}')
        n = typer.prompt(t("pick_vm", LANG), type=int)
        if not 1 <= n <= len(off):
            raise typer.Exit(1)
        ref = f'{off[n - 1]["provider"]}:{off[n - 1]["name"]}'
    kit = os.environ.get("VMLOOM_KIT_DIR")
    out_dir = out or (Path(kit) / "rapports" if kit else Path("vmloom-rapports"))
    try:
        raise typer.Exit(run_validation(out_dir, LANG, vm=[ref], interactive=_is_tty()))
    except VmloomError as e:
        _fail(e)


@command("validate", "cli_validate")
def validate_cmd(out: Path = typer.Option(None, "--out", help="Reports folder / Dossier des rapports"),
                 provider: str = typer.Option(None, "--provider"),
                 active: bool = typer.Option(False, "--active", "--actif",
                                             help="Also act on throwaway test VMs (vmloom-test-*) / Agir aussi sur des VM de test"),
                 yes: bool = typer.Option(False, "--yes", "-y", help="No confirmation / Sans confirmation"),
                 test_vm: str = typer.Option("vmloom-test-*", "--test-vm"),
                 vm: list[str] = typer.Option(None, "--vm", help="Act on THIS VM (exact name or provider:name) / Agir sur CETTE VM"),
                 live: bool = typer.Option(False, "--live", "--reel",
                                           help="Create a throwaway VM and drive it with vmloom itself / Créer une VM jetable et la piloter avec vmloom")):
    from .validate import run_validation
    kit = os.environ.get("VMLOOM_KIT_DIR")
    out_dir = out or (Path(kit) / "rapports" if kit else Path("vmloom-rapports"))
    try:
        code = run_validation(out_dir, LANG, active=active, yes=yes, only=provider, test_pattern=test_vm, vm=vm or None, live=live)
    except VmloomError as e:
        _fail(e)
    raise typer.Exit(code)


@command("serve", "cli_serve")
def serve_cmd():
    from .server import create_server
    create_server(_svc("mcp")).run()


# ---- kit de collecte unifié : collect / collect-scripts / import ----------------------------------------------------------
def _hypervisor_choice(only: str | None) -> tuple[str, ...]:
    from .collect.catalog import HYPERVISORS
    if not only:
        return HYPERVISORS
    chosen = tuple(x.strip().lower() for x in only.split(",") if x.strip())
    bad = [x for x in chosen if x not in HYPERVISORS]
    if bad:
        typer.echo(t("collect_bad_only", LANG, bad=", ".join(bad), ok=", ".join(HYPERVISORS)), err=True)
        raise typer.Exit(2)
    return chosen


@command("collect", "cli_collect")
def collect_cmd(out: Path = typer.Option(Path("collectes"), "--out", help=t("opt_collect_out", LANG)),
                only: str = typer.Option(None, "--only", help="virtualbox,vmware,libvirt"),
                libvirt_uri: str = typer.Option("qemu:///system", "--libvirt-uri"),
                yes: bool = typer.Option(False, "--yes", "-y", help=t("opt_yes", LANG)), json_: bool = JSON):
    from .collect.runner import Collector, describe_plan
    _j(json_)
    hyps = _hypervisor_choice(only)
    if not json_:
        typer.echo(t("collect_plan", LANG))
        typer.echo("\n".join(describe_plan(hyps, libvirt_uri)))
    if not yes:
        if not _is_tty():
            typer.echo(t("confirm_need_tty", LANG), err=True)
            raise typer.Exit(3)
        if not typer.confirm(t("collect_confirm", LANG), default=False):
            typer.echo(t("perm_cancelled", LANG))
            raise typer.Exit(3)
    folder = Collector(out, hyps, libvirt_uri, say=(lambda *_: None) if json_ else typer.echo).run()
    from .collect.bundle import read_folder
    b = read_folder(folder)
    summary = {"folder": str(folder), "commands": len(b.records), "failed": sum(1 for r in b.records if r.rc != 0),
               "hypervisors_found": b.hypervisors()}
    if json_:
        _dump(summary)
    else:
        typer.echo(t("collect_done", LANG, folder=folder, n=summary["commands"], failed=summary["failed"],
                     found=", ".join(summary["hypervisors_found"]) or "-"))


@command("collect-scripts", "cli_collect_scripts")
def collect_scripts_cmd(out: Path = typer.Option(Path("collecte-scripts"), "--out"),
                        only: str = typer.Option(None, "--only", help="virtualbox,vmware,libvirt"),
                        libvirt_uri: str = typer.Option("qemu:///system", "--libvirt-uri"), json_: bool = JSON):
    from .collect.scripts import write_scripts
    _j(json_)
    files = write_scripts(out, _hypervisor_choice(only), libvirt_uri)
    if json_:
        _dump({"files": [str(f) for f in files]})
    else:
        typer.echo(t("collect_scripts_done", LANG, out=out))
        for f in files:
            typer.echo(f"  {f}")


def _cover_lines(cov: dict) -> list[str]:
    todo = ([t("import_cover_hyp", LANG, names=", ".join(cov["hypervisors_missing"]))] if cov.get("hypervisors_missing") else [])
    for h, c in cov.get("per_hypervisor", {}).items():
        if c["states_missing"]:
            todo.append(t("import_cover_states", LANG, h=h, names=", ".join(c["states_missing"])))
        if c.get("states_known_limit"):
            todo.append(t("import_cover_limit", LANG, h=h, names=", ".join(c["states_known_limit"])))
        if c.get("states_opportunistic"):
            todo.append(t("import_cover_opp", LANG, h=h, names=", ".join(c["states_opportunistic"])))
    return todo


@command("import", "cli_import")
def import_cmd(folder: Path = typer.Argument(..., help=t("opt_import_folder", LANG)),
               out: Path = typer.Option(Path("imports"), "--out"),
               delete_raw: bool = typer.Option(False, "--delete-raw", help=t("opt_delete_raw", LANG)),
               again: bool = typer.Option(False, "--again", help="Re-import collections already imported (folder of collections)"),
               keep_dirs: bool = typer.Option(False, "--keep-dirs", help="Folder of collections: also keep the unzipped envoi-<date> folder"),
               yes: bool = typer.Option(False, "--yes", "-y", help=t("opt_yes_destructive", LANG)), json_: bool = JSON):
    from .collect.importer import find_bundles, import_bundle, import_many
    _j(json_)
    batch = not (Path(folder) / "manifest.ini").exists() and bool(find_bundles(folder))     # sinon : ancien chemin (erreur bundle_invalid)
    if batch and delete_raw:
        typer.echo(t("import_batch_raw", LANG), err=True)
        raise typer.Exit(2)
    if delete_raw and not yes:
        if not _is_tty():
            typer.echo(t("confirm_need_tty", LANG), err=True)
            raise typer.Exit(3)
        typer.echo(t("import_delete_warn", LANG, folder=folder))
        if typer.prompt(t("confirm_type_vm", LANG, vm=folder.name)).strip() != folder.name:
            typer.echo(t("perm_cancelled", LANG))
            raise typer.Exit(3)
    if batch:
        try:
            res = import_many(folder, out, again=again, keep_dirs=keep_dirs)
        except VmloomError as e:
            _fail(e)
        if json_:
            _dump(res)
            return
        if not res["items"]:
            typer.echo(t("import_batch_nothing", LANG))
            return
        typer.echo(t("import_batch_done", LANG, n=len(res["items"]), skipped=len(res["skipped"])))
        for it in res["items"]:
            sc = "".join(f" · {h}: {d['matched']} ok/{d['mismatched']} ecart/{d['steps_failed']} echec" for h, d in it["scenario"].items())
            typer.echo(f"  {it['name']}: {it['commands']} cmd, {it['failed']} echec{sc}")
        for line in _cover_lines(res["coverage"]):
            typer.echo("  " + line)
        typer.echo(t("import_batch_zip", LANG, zip=res["zip"]))
        if res.get("prive"):
            typer.echo(t("import_batch_private", LANG, folder=res["prive"]))
        return
    try:
        res = import_bundle(folder, out, delete_raw=delete_raw)
    except VmloomError as e:
        _fail(e)
    if json_:
        _dump({"out": res["out"], "raw_deleted": res["raw_deleted"], "report": res["report"]})
        return
    rep = res["report"]
    typer.echo(t("import_done", LANG, out=res["out"], n=rep["commands"]["total"], failed=rep["commands"]["failed"]))
    for h, d in rep["analysis"]["hypervisors"].items():
        typer.echo(f"  {h}: {d['vm_count']} VM, {d['states']}")
    if rep["replay_misses"]:
        typer.echo(t("import_misses", LANG, n=len(rep["replay_misses"])))
    for line in _cover_lines(rep.get("coverage", {})):
        typer.echo("  " + line)
    typer.echo(t("import_send", LANG, shared=Path(res["out"]) / "a-envoyer"))
    if res["raw_deleted"]:
        typer.echo(t("import_raw_deleted", LANG))


def main():
    app()


if __name__ == "__main__":
    main()
