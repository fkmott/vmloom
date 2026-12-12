"""`vmloom valider` : série de vérifications sur de vraies machines, rapport anonymisé.

Phase passive : lecture seule (inventaire, infos, snapshots, simulations).
Phase active (optionnelle, confirmée) : uniquement sur des VM jetables `vmloom-test-*`.
Les sorties brutes de vmrun/virsh/VBoxManage sont enregistrées (nettoyées) pour devenir des jeux de tests.
"""
from __future__ import annotations
import asyncio, datetime as dt, getpass, glob, json, platform, re, socket, sys, time
from dataclasses import asdict, dataclass
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm

from . import __version__
from .config import Config
from .errors import VmloomError
from .executor import RecordingExecutor, SubprocessExecutor
from .i18n import t
from .installer import symbols
from .providers import PROVIDERS
from .service import Service

GUEST_READY_WAIT_S = 90          # attente maximale d'un signe de vie de l'invité
GUEST_FALLBACK_DELAY_S = 20       # délai fixe si l'invité ne donne aucun signe
GRACEFUL_WAIT_S = 90              # arrêt propre : attente totale (avec un renvoi à mi-parcours)

_GUID = re.compile(r"\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b")
_MAC = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_MAC_FLAT = re.compile(r'(?i)(mac(?:address)?\d*\\?["\']?\s*[=:]\s*\\?["\']?)[0-9a-f]{12}\b')
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_WIN_USER = re.compile(r"(?i)([A-Z]:(?:\\|/)+Users(?:\\|/)+)[^\\/\s\"']+")      # \ , \\ (sortie machine-readable) ou /
_NIX_USER = re.compile(r"(/home/|/Users/)[^/\s\"']+")


class Sanitizer:
    """Masque noms de VM, identifiants, utilisateur, machine, chemins personnels, MAC et IP."""

    def __init__(self):
        self.aliases: dict[str, str] = {}
        self.guids: dict[str, str] = {}

    def register(self, name: str) -> None:
        if name and name not in self.aliases:
            self.aliases[name] = f"vm-{len(self.aliases) + 1}"

    def clean(self, text: str | None) -> str | None:
        if text is None:
            return None
        s = str(text)
        for name in sorted(self.aliases, key=len, reverse=True):
            s = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(name)}(?![A-Za-z0-9_-])", self.aliases[name], s)
        s = _GUID.sub(lambda m: self.guids.setdefault(m.group(0).lower(), f"uuid-{len(self.guids) + 1}"), s)
        for private in {_safe(getpass.getuser), _safe(socket.gethostname)}:
            if private and len(private) >= 3:
                s = re.sub(rf"(?i)(?<![A-Za-z0-9_-]){re.escape(private)}(?![A-Za-z0-9_-])", "<private>", s)
        s = _WIN_USER.sub(r"\1<user>", s)
        s = _NIX_USER.sub(r"\1<user>", s)
        s = _MAC.sub("xx:xx:xx:xx:xx:xx", s)
        s = _MAC_FLAT.sub(r"\1xxxxxxxxxxxx", s)
        return _IPV4.sub("<ip>", s)


def _safe(fn):
    try:
        return fn()
    except Exception:
        return ""


@dataclass
class Step:
    provider: str
    name: str
    status: str          # ok | ko | warn | skip
    detail: str = ""
    ms: int = 0


class Validator:
    def __init__(self, out_dir: Path, lang: str, console: Console, executor=None, providers_cfg: dict | None = None,
                 sleep=asyncio.sleep, wait_scale: float = 1.0, test_pattern: str = "vmloom-test-*", max_vms: int = 5,
                 chosen: list[str] | None = None, live: bool = False):
        self.live = live
        self.out_dir, self.lang, self.c = out_dir, lang, console
        self.sym = symbols(console)
        self.executor, self.providers_cfg = executor, providers_cfg or {}
        self.sleep, self.wait_scale, self.pattern, self.max_vms = sleep, wait_scale, test_pattern, max_vms
        self.chosen = chosen or []
        self.snapshots: list[tuple[str, str, str]] = []
        self.steps: list[Step] = []
        self.san = Sanitizer()

    def tr(self, key: str, **kw) -> str:
        return t(key, self.lang, **kw)

    # ---- affichage / enregistrement ------------------------------------------------
    def _mark(self, status: str) -> str:
        s = self.sym
        return {"ok": f"[green]{s['ok']}[/green]", "ko": f"[red]{s['ko']}[/red]",
                "warn": "[yellow]![/yellow]", "skip": "[dim]--[/dim]"}[status]

    def _add(self, provider: str, name: str, status: str, detail: str = "", t0: float | None = None) -> None:
        ms = int((time.monotonic() - t0) * 1000) if t0 else 0
        self.steps.append(Step(provider, name, status, detail, ms))
        self.c.print(f"  {self._mark(status)} [bold]{escape(provider)}[/bold] {escape(name)}"
                     + (f"  [dim]{escape(detail[:110])}[/dim]" if detail else ""))

    async def _step(self, provider: str, name: str, fn, fmt=None) -> object:
        t0 = time.monotonic()
        try:
            res = await fn()
        except VmloomError as e:
            self._add(provider, name, "ko", str(e), t0)
            return None
        except Exception as e:  # une étape ne doit jamais arrêter la suite
            self._add(provider, name, "ko", f"{type(e).__name__}: {e}", t0)
            return None
        status, detail = fmt(res) if fmt else ("ok", "")
        self._add(provider, name, status, detail, t0)
        return res

    async def _wait(self, svc: Service, ref: str, target: str, timeout: float) -> str:
        end = time.monotonic() + timeout * self.wait_scale
        while True:
            state = (await svc.vm_info(ref))["vm"]["state"]
            if state == target:
                return state
            if time.monotonic() >= end:
                raise TimeoutError(f"state is '{state}', expected '{target}' after {timeout}s")
            await self.sleep(3 * self.wait_scale)

    def _svc(self, rec, mode: str, allow: list[str], audit: Path) -> Service:
        cfg = Config(mode=mode, allow=allow, providers=self.providers_cfg, audit_log=audit,
                     max_mutations_per_minute=60,
                     **({"verify_timeout_s": 0} if self.wait_scale == 0 else {}))
        return Service(cfg, rec, source="validate")

    # ---- déroulé ---------------------------------------------------------------------
    async def run(self, active: bool, yes: bool, only: str | None, interactive: bool) -> int:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        root = self.out_dir / f"valider-{stamp}"
        (root / "a-envoyer").mkdir(parents=True, exist_ok=True)
        (root / "prive").mkdir(parents=True, exist_ok=True)
        audit = root / "prive" / "audit.jsonl"
        rec = RecordingExecutor(self.executor or SubprocessExecutor())
        ro = self._svc(rec, "read", ["*"], audit)
        dry = self._svc(rec, "exec", ["*"], audit)
        c = self.c
        c.print(f"[bold]{t('val_title', self.lang)}[/bold]  v{__version__}")
        c.print(t("val_out", self.lang, path=root) + "\n")
        c.print(f"[bold]{t('val_phase_passive', self.lang)}[/bold]")

        found_any = False
        listings: dict[str, list[dict]] = {}
        for name in PROVIDERS:
            if only and name != only:
                continue
            if name not in ro._active(rec):
                self._add(name, "detect", "skip", "not found / not enabled")
                continue
            found_any = True
            prov = ro._active(rec)[name]
            self._add(name, "detect", "ok", f"{prov.bin}" + ("" if prov.validated else "  (experimental)"))
            res = await self._step(name, "list", lambda n=name: ro.vm_list(provider=n),
                                   lambda r: ("ko", "; ".join(e["error"] for e in r["errors"])) if r["errors"]
                                   else ("ok", f"{len(r['vms'])} VM(s): " + _count_states(r["vms"])))
            vms = (res or {}).get("vms", [])
            listings[name] = vms
            self._register_all(vms)
            await self._info_checks(ro, name, vms)
            self._record_vmx_samples(rec, prov, vms)
            if self.live:
                from .live import ip_on_running_vms
                await ip_on_running_vms(self, ro, name, vms)
            await self._step(name, "health", lambda n=name: ro.vm_health(provider=n, record=False),
                             lambda r: (("warn" if (r["summary"]["warn"] or r["summary"]["ko"]) else "ok"),
                                        f"{r['checked']} checked: {r['summary']}"))
            if vms:
                ref = f'{name}:{vms[0]["name"]}'
                await self._step(name, "snapshot_list", lambda r=ref: ro.snapshot_list(r),
                                 lambda r: ("ok", f"{len(r['snapshots'])} line(s)"))
            await self._dry_checks(dry, name, vms)
        if not found_any:
            c.print(f"[yellow]{t('val_no_hyp', self.lang)}[/yellow]")

        if active:
            await self._active_phase(rec, root, yes, only, interactive, listings)
        if self.live:
            from .live import live_phase
            await live_phase(self, rec, root, yes, only, interactive)

        return self._write(root, rec)

    def _register_all(self, vms: list[dict]) -> None:
        """Masque le nom affiché ET les noms de dossier/fichier qui en dérivent (ex. dossier « Debian » pour une VM « Debian 12 »)."""
        parents: dict[str, int] = {}
        for v in vms:
            if str(v["id"]).lower().endswith((".vmx", ".vbox")):
                parents[Path(v["id"].replace("\\", "/")).parent.name] = parents.get(Path(v["id"].replace("\\", "/")).parent.name, 0) + 1
        for v in vms:
            self.san.register(v["name"])
            vid = str(v["id"])
            if vid.lower().endswith((".vmx", ".vbox")):
                pp = Path(vid.replace("\\", "/"))
                self.san.register(pp.stem)
                if parents.get(pp.parent.name) == 1:         # dossier propre à la VM (pas un dossier commun)
                    self.san.register(pp.parent.name)

    def _record_vmx_samples(self, rec, prov, vms: list[dict]) -> None:
        sample = getattr(prov, "vmx_sample", None)
        if not sample:
            return
        for v in vms[: self.max_vms]:
            text = sample(v["id"])
            if text:
                rec.records.append({"bin": "(file: .vmx sample)", "args": [str(v["id"])], "mutating": False,
                                    "stdout": text, "stderr": "", "returncode": 0})

    async def _info_checks(self, ro: Service, provider: str, vms: list[dict]) -> None:
        if not vms:
            self._add(provider, "info", "skip", "no VM")
            return
        missing: dict[str, int] = {}
        failures, ok = 0, 0
        t0 = time.monotonic()
        for v in vms[: self.max_vms]:
            try:
                info = (await ro.vm_info(f'{provider}:{v["name"]}'))["vm"]
                ok += 1
                for field in ("os", "ram_mb", "cpus"):
                    if info.get(field) in (None, ""):
                        missing[field] = missing.get(field, 0) + 1
            except Exception:
                failures += 1
        total = ok + failures
        if failures:
            self._add(provider, "info", "ko", f"{failures}/{total} failed", t0)
        elif missing:
            self._add(provider, "info", "warn", f"{ok}/{total} read; missing fields: {missing}", t0)
        else:
            self._add(provider, "info", "ok", f"{ok}/{total} VM(s) fully read", t0)

    async def _dry_checks(self, dry: Service, provider: str, vms: list[dict]) -> None:
        off = next((v for v in vms if v["state"] in ("poweroff", "saved")), None)
        on = next((v for v in vms if v["state"] == "running"), None)
        for label, vm, fn in (("dry_run_start", off, lambda r: dry.vm_start(r, dry_run=True)),
                              ("dry_run_shutdown", on, lambda r: dry.vm_shutdown(r, dry_run=True))):
            if vm is None:
                self._add(provider, label, "skip", "no VM in the right state")
                continue
            ref = f'{provider}:{vm["name"]}'
            await self._step(provider, label, lambda r=ref, f=fn: f(r),
                             lambda r: ("ok", " | ".join(r["would_run"])))

    async def _active_phase(self, rec, root: Path, yes: bool, only: str | None, interactive: bool,
                            listings: dict[str, list[dict]]) -> None:
        c = self.c
        c.print(f"\n[bold]{t('val_phase_active', self.lang)}[/bold]")
        plan: list[tuple[str, str]] = []
        if self.chosen:                                    # VM choisies par l'humain : nom exact, jamais un motif large
            names = [r.split(":", 1)[1] if r.split(":", 1)[0] in PROVIDERS else r for r in self.chosen]
            act = self._svc(rec, "exec", [glob.escape(n) for n in names], root / "prive" / "audit.jsonl")
            for ref in self.chosen:
                pname, _, vmname = ref.partition(":") if ref.split(":", 1)[0] in PROVIDERS else ("", "", ref)
                res = await act.vm_list(provider=pname or None)
                match = [v for v in res["vms"] if v["name"] == vmname]
                self._register_all(res["vms"])
                if not match:
                    self._add(pname or "?", "chosen_vm", "ko", t("vm_unknown", "en", vm=vmname))
                elif match[0]["state"] not in ("poweroff", "saved"):
                    self._add(match[0]["provider"], "chosen_vm", "skip", t("val_vm_not_off", "en", vm=vmname, state=match[0]["state"]))
                    c.print(f"    [yellow]{escape(t('val_vm_not_off', self.lang, vm=vmname, state=match[0]['state']))}[/yellow]")
                else:
                    plan.append((match[0]["provider"], match[0]["name"]))
        else:
            act = self._svc(rec, "exec", [self.pattern], root / "prive" / "audit.jsonl")
            for name in PROVIDERS:
                if only and name != only:
                    continue
                if name not in listings:
                    continue
                res = await act.vm_list(provider=name)
                tests = [v for v in res["vms"] if v["state"] in ("poweroff",)]
                self._register_all(res["vms"])
                if not res["vms"]:
                    self._add(name, "test_vm", "skip", t("val_no_test_vm", "en", pattern=self.pattern, provider=name))
                    c.print(f"    [dim]{t('val_no_test_vm', self.lang, pattern=self.pattern, provider=name)}[/dim]")
                elif not tests:
                    self._add(name, "test_vm", "skip", "test VM is not powered off")
                else:
                    plan.append((name, tests[0]["name"]))
        if not plan:
            return
        c.print(t("val_plan", self.lang, pattern=("; ".join(n for _, n in plan) if self.chosen else self.pattern)))
        for prov, vm in plan:
            c.print(escape(t("val_plan_line", self.lang, provider=prov, vm=vm)))
        if self.chosen:
            c.print(f"[dim]{escape(t('val_chosen_note', self.lang))}[/dim]")
        if not yes:
            confirmed = False
            if interactive:
                if self.chosen:                           # confirmation FORTE : taper le nom exact de la VM
                    from rich.prompt import Prompt
                    confirmed = all(Prompt.ask(t("val_type_name", self.lang, vm=vm), console=c).strip() == vm for _, vm in plan)
                else:
                    confirmed = Confirm.ask(t("val_confirm", self.lang), default=False, console=c)
            if not confirmed:
                c.print(f"[yellow]{t('val_active_skipped', self.lang)}[/yellow]")
                self._add("all", "active_phase", "skip", "not confirmed")
                return
        for prov, vm in plan:
            await self._active_one(act, prov, vm)

    async def _active_one(self, act: Service, provider: str, vm: str) -> None:
        ref = f"{provider}:{vm}"
        caps = PROVIDERS[provider].capabilities
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        # Le snapshot d'abord : VirtualBox l'exige VM éteinte (VMware l'accepte aussi à chaud).
        await self._step(provider, "snapshot_take", lambda: act.snapshot_take(ref, f"vmloom-check-{stamp}"))
        self.snapshots.append((provider, vm, f"vmloom-check-{stamp}"))
        await self._step(provider, "snapshot_list_after", lambda: act.snapshot_list(ref),
                         lambda r: ("ok", f"{len(r['snapshots'])} line(s)") if r["snapshots"]
                         else ("warn", "no snapshot listed after take"))
        if await self._step(provider, "start", lambda: act.vm_start(ref, headless=True)) is None:
            return
        await self._step(provider, "wait_running", lambda: self._wait(act, ref, "running", 120),
                         lambda s: ("ok", s))
        guest_ready = await self._wait_guest_ready(act, ref, provider, caps)
        if "pause" in caps:
            paused = await self._step(provider, "pause", lambda: act.vm_pause(ref))
            if paused is not None and provider == "virtualbox":
                await self._step(provider, "wait_paused", lambda: self._wait(act, ref, "paused", 30),
                                 lambda s: ("ok", s))
            await self._step(provider, "resume", lambda: act.vm_resume(ref))
            if provider == "virtualbox":
                await self._step(provider, "wait_running_again", lambda: self._wait(act, ref, "running", 30),
                                 lambda s: ("ok", s))
        t0 = time.monotonic()
        await self._step(provider, "shutdown_graceful", lambda: act.vm_shutdown(ref))
        done = await self._wait_off(act, ref, GRACEFUL_WAIT_S / 2)
        if not done:                                       # le bouton ACPI peut être ignoré si l'invité n'écoutait pas encore : on le renvoie une fois
            await self._step(provider, "shutdown_graceful_retry", lambda: act.vm_shutdown(ref))
            done = await self._wait_off(act, ref, GRACEFUL_WAIT_S / 2)
        if done:
            self._add(provider, "wait_poweroff", "ok", "graceful stop completed", t0)
            return
        why = ("the guest had not signalled it was ready before the stop request" if not guest_ready
               else "guest tools / ACPI handling probably missing")
        self._add(provider, "wait_poweroff", "warn", f"graceful stop did not complete in {GRACEFUL_WAIT_S}s ({why}): forcing", t0)
        await self._step(provider, "poweroff_force", lambda: act.vm_poweroff(ref, force=True))
        await self._step(provider, "wait_poweroff_after_force", lambda: self._wait(act, ref, "poweroff", 60),
                         lambda s: ("ok", s))

    async def _wait_off(self, act: Service, ref: str, timeout: float) -> bool:
        try:
            await self._wait(act, ref, "poweroff", timeout)
            return True
        except Exception:
            return False

    async def _wait_guest_ready(self, act: Service, ref: str, provider: str, caps) -> bool:
        """Un arrêt propre demandé trop tôt est ignoré par l'invité (constaté sur Kali/VirtualBox).
        On attend un signe de vie (IP annoncée par l'hyperviseur) ; à défaut, un délai fixe, et on le note."""
        t0 = time.monotonic()
        if "guest.ip" in caps:
            end = time.monotonic() + GUEST_READY_WAIT_S * self.wait_scale
            while True:
                try:
                    if (await act.guest_ip(ref))["ips"]:
                        self._add(provider, "guest_ready", "ok", "guest reported an IP address", t0)
                        return True
                except VmloomError:
                    pass
                if time.monotonic() >= end:
                    break
                await self.sleep(3 * self.wait_scale)
        await self.sleep(GUEST_FALLBACK_DELAY_S * self.wait_scale)
        self._add(provider, "guest_ready", "warn",
                  "guest not ready: no IP / heartbeat seen (no guest tools?); waited a fixed delay instead", t0)
        return False

    # ---- rapport -----------------------------------------------------------------------
    def _write(self, root: Path, rec: RecordingExecutor) -> int:
        counts = {k: sum(1 for s in self.steps if s.status == k) for k in ("ok", "warn", "ko", "skip")}
        clean = self.san.clean
        meta = {"vmloom": __version__, "date": dt.datetime.now().isoformat(timespec="seconds"),
                "system": f"{platform.system()} {platform.release()} {platform.machine()}",
                "python": platform.python_version(),
                "mode": "live" if self.live else ("active" if any(s.name == "start" for s in self.steps) else "read-only")}
        steps = [{**asdict(s), "detail": clean(s.detail)} for s in self.steps]
        report = {"meta": meta, "summary": counts, "steps": steps}
        (root / "a-envoyer" / "rapport.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        fixtures = [{"bin": clean(r["bin"]), "args": [clean(a) for a in r["args"]], "mutating": r["mutating"],
                     "stdout": clean(r.get("stdout")), "stderr": clean(r.get("stderr")),
                     "returncode": r.get("returncode"), "error": clean(r.get("error"))} for r in rec.records]
        (root / "a-envoyer" / "fixtures.json").write_text(json.dumps(fixtures, indent=2, ensure_ascii=False), encoding="utf-8")
        (root / "prive" / "correspondance.json").write_text(
            json.dumps({"aliases": self.san.aliases, "WARNING": "private: do not send"}, indent=2, ensure_ascii=False),
            encoding="utf-8")
        lines = [f"# vmloom verification report", "",
                 f"- vmloom {meta['vmloom']} | {meta['system']} | Python {meta['python']} | mode: {meta['mode']}",
                 f"- {meta['date']}", "",
                 f"**{counts['ok']} ok, {counts['warn']} warning(s), {counts['ko']} failure(s), {counts['skip']} skipped**", "",
                 "| Provider | Step | Status | Detail | ms |", "|---|---|---|---|---|"]
        for s in steps:
            lines.append(f"| {s['provider']} | {s['name']} | {s['status']} | {(s['detail'] or '').replace('|', '/')} | {s['ms']} |")
        (root / "a-envoyer" / "rapport.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        import shutil
        zip_base = shutil.make_archive(str(root / "envoi"), "zip", root_dir=root / "a-envoyer")     # un seul fichier à envoyer
        self.c.print(t("val_zip", self.lang, path=zip_base))
        self.c.print("\n" + t("val_summary", self.lang, ok=counts["ok"], warn=counts["warn"], ko=counts["ko"], skip=counts["skip"]))
        self.c.print(t("val_saved", self.lang, path=root / "a-envoyer"))
        for prov, vm_, snap in self.snapshots:
            self.c.print(escape(t("val_snapshot_note", self.lang, vm=vm_, snap=snap)))
        self.c.print(t("val_review", self.lang))
        self.c.print(f"[bold]{escape(t('val_send', self.lang))}[/bold]")
        return 1 if counts["ko"] else 0


def _count_states(vms: list[dict]) -> str:
    counts: dict[str, int] = {}
    for v in vms:
        counts[v["state"] or "?"] = counts.get(v["state"] or "?", 0) + 1
    return ", ".join(f"{k}={n}" for k, n in sorted(counts.items()))


def run_validation(out_dir: Path, lang: str, active: bool = False, yes: bool = False, only: str | None = None,
                   test_pattern: str = "vmloom-test-*", console: Console | None = None, executor=None,
                   providers_cfg: dict | None = None, interactive: bool | None = None,
                   sleep=asyncio.sleep, wait_scale: float = 1.0, vm: list[str] | None = None, live: bool = False) -> int:
    if not vm and not test_pattern.startswith("vmloom-test"):
        raise VmloomError("val_bad_pattern")
    if vm:
        active = True
    c = console or Console(highlight=False)
    if interactive is None:
        interactive = sys.stdin.isatty()
    v = Validator(out_dir, lang, c, executor, providers_cfg, sleep, wait_scale, test_pattern, chosen=vm, live=live)
    return asyncio.run(v.run(active, yes, only, interactive))
