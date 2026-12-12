"""Kit de collecte unifié : catalogue, scripts générés (sh exécuté POUR DE VRAI), collecteur Python, import, rejeu, anonymisation."""
import asyncio, json, os, re, shutil, stat, subprocess, sys
from pathlib import Path

import pytest

from conftest import FakeExecutor, make_service
from test_libvirt import FakeVirsh, svc as lv_svc
from test_vmware import VMX, make_vm
from vmloom.collect import bundle as B, catalog as C, scripts as S
from vmloom.collect.importer import import_bundle, load_fixtures
from vmloom.collect.replay import ReplayExecutor
from vmloom.collect.runner import Collector
from vmloom.errors import ExecError, VmloomError
from vmloom.executor import Command, Result

HERE = Path(__file__).resolve().parent
needs_sh = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX sh required")


def run(c):
    return asyncio.run(c)


# ---- catalogue : sûr, et fidèle aux providers (non-dérive) ----------------------------------------------------------
def test_catalog_is_read_only():
    for p in C.PROBES:
        assert not (set(p.args) & C.FORBIDDEN_VERBS), p.id
        assert p.kind in ("cmd", "find_vmx", "vmx_text", "host", "ps", "scn")
        if p.kind == "ps":                                   # PowerShell du catalogue : lecture seule, jamais autre chose que Get-/Select-/ConvertTo-
            cmdlets = re.findall(r"\b([A-Z][a-z]+-[A-Za-z]+)\b", p.script)
            assert cmdlets and all(c.split("-")[0] in ("Get", "Select", "ConvertTo") for c in cmdlets), (p.id, cmdlets)
        if p.per:
            assert p.per in C.BY_ID and "{vm}" in " ".join(p.args) or p.kind == "vmx_text"
    assert {p.hypervisor for p in C.PROBES} == {"host", "virtualbox", "vmware", "libvirt", "hyperv", "scenario"}


def test_identify_maps_provider_commands_to_probes():
    p, ref = C.identify(Command("VBoxManage", ("showvminfo", "web", "--machinereadable")))
    assert (p.id, ref) == ("vbox.showvminfo", "web")
    p, ref = C.identify(Command(r"C:\Program Files (x86)\VMware\vmrun.exe", ("-T", "ws", "listSnapshots", "C:\\vm\\a.vmx")))
    assert (p.id, ref) == ("vmware.list_snapshots", "C:\\vm\\a.vmx")
    p, ref = C.identify(Command("virsh", ("-c", "qemu:///system", "dominfo", "web")))
    assert (p.id, ref) == ("libvirt.dominfo", "web")
    assert C.identify(Command("VBoxManage", ("startvm", "web"), mutating=True)) is None
    assert C.identify(Command("rm", ("-rf", "/"))) is None


def _issued(fake_cls_ctor, svc_ctor, vm_refs):
    """Toutes les commandes de LECTURE que les providers lancent pour les opérations courantes."""
    fake = fake_cls_ctor()
    seen: list[Command] = []
    orig = fake.run

    async def spy(cmd):
        seen.append(cmd)
        return await orig(cmd)
    fake.run = spy
    s = svc_ctor(fake)

    async def go():
        await s.vm_list()
        for vm in vm_refs:
            for op in (s.vm_info, s.snapshot_list, s.guest_ip):
                try:
                    await op(vm)
                except VmloomError:
                    pass
        await s.vm_health(record=False)
    run(go())
    return [c for c in seen if not c.mutating]


def test_every_read_command_of_the_virtualbox_provider_is_in_the_catalog():
    cmds = _issued(FakeExecutor, lambda f: make_service(f, "read"), ["ubuntu-a", "debian-a"])
    assert cmds
    assert [c.display() for c in cmds if C.identify(c) is None] == []


def test_every_read_command_of_the_libvirt_provider_is_in_the_catalog():
    cmds = _issued(FakeVirsh, lambda f: lv_svc(f, "read"), ["web", "db"])
    assert cmds
    assert [c.display() for c in cmds if C.identify(c) is None] == []


def test_every_read_command_of_the_vmware_provider_is_in_the_catalog(tmp_path):
    from conftest import FakeExecutor as FE
    root = tmp_path / "vms"
    web = make_vm(root, "web-1", "web-1")
    make_vm(root, "off", "off")
    provs = {"virtualbox": {"enabled": False}, "libvirt": {"enabled": False}, "hyperv": {"enabled": False},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]}}
    fake = FE(vmware_running=[str(web)])
    seen = []
    orig = fake.run

    async def spy(cmd):
        seen.append(cmd)
        return await orig(cmd)
    fake.run = spy
    s = make_service(fake, "read", providers=provs)

    async def go():
        await s.vm_list()
        for vm in ("web-1", "off"):
            for op in (s.vm_info, s.snapshot_list, s.guest_ip):
                try:
                    await op(vm)
                except VmloomError:
                    pass
    run(go())
    assert seen and [c.display() for c in seen if not c.mutating and C.identify(c) is None] == []


# ---- scripts générés ---------------------------------------------------------------------------------------------------
def test_generated_scripts_are_ascii_read_only_and_well_formed():
    files = S.generate_all()
    assert set(files) == {"collect.sh", "collect.ps1", "collect-basic.bat", "collect.bat", "scenario.sh", "scenario.ps1", "scenario.bat", "tout.sh", "tout.bat"}
    for name, text in files.items():
        text.encode("ascii")                                                  # aucun caractère non ASCII
        if name.startswith("scenario"):
            continue                                                          # scripts séparés : testés dans test_scenario
        low = text.lower()
        for verb in ("startvm", "controlvm", "modifyvm", "unregistervm", "poweroff", "snapshot take", "snapshot-create",
                     "snapshot-revert", "revertToSnapshot".lower(), "deleteSnapshot".lower(), "destroy", "rm -rf", "del /s", "format-volume", "format c:", "remove-item", "set-content", "stop-vm", "start-vm"):
            assert verb not in low, (name, verb)
    assert files["collect.ps1"].count("\r\n") > 50 and "\n" not in files["collect.ps1"].replace("\r\n", "")
    assert files["collect-basic.bat"].count("\r\n") > 50 and "\n" not in files["collect-basic.bat"].replace("\r\n", "")
    assert "\r" not in files["collect.sh"]
    assert "FullLanguage" in files["collect.ps1"] and "exit 3" in files["collect.ps1"]
    assert "collect-basic.bat" in files["collect.bat"] and "-ExecutionPolicy Bypass" in files["collect.bat"]


def test_scripts_contain_exactly_the_catalog_commands():
    sh = S.gen_sh()
    for pid in (p.id for p in C.PROBES if p.kind in ("cmd", "find_vmx", "vmx_text", "host")):
        assert pid in sh, pid
    ps = S.gen_ps1()
    for p in C.PROBES:
        if p.hypervisor in ("virtualbox", "vmware", "hyperv") or p.id == "host.info":
            assert p.id in ps, p.id
    assert "libvirt." not in ps                                                 # virsh n'existe pas en natif sous Windows
    bat = S.gen_bat_basic()
    for pid in ("host.info", "vbox.version", "vbox.list_vms", "vbox.showvminfo", "vmware.list", "vmware.find_vmx",
                "vmware.vmx_text", "vmware.list_snapshots"):
        assert pid in bat, pid


def test_hypervisor_selection_limits_what_is_collected():
    sh = S.gen_sh(hypervisors=("virtualbox",))
    assert "vbox.list_vms" in sh and "libvirt." not in sh and "vmware." not in sh


def test_write_scripts_makes_sh_executable(tmp_path):
    paths = S.write_scripts(tmp_path)
    assert {p.name for p in paths} == {"collect.sh", "collect.ps1", "collect-basic.bat", "collect.bat", "scenario.sh", "scenario.ps1", "scenario.bat", "tout.sh", "tout.bat"}
    assert os.access(tmp_path / "collect.sh", os.X_OK) and os.access(tmp_path / "scenario.sh", os.X_OK)


# ---- bout en bout : le VRAI script sh, de faux outils, puis import et rejeu -----------------------------------------
def _build_world(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, key in (("VBoxManage", "vbox"), ("vmrun", "vmrun"), ("virsh", "virsh")):
        f = tools / name
        f.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE}/fake_cli.py" {key} "$@"\n')
        f.chmod(0o755)
    home = tmp_path / "home"
    vms = home / "vmware"
    web = make_vm(vms, "web-1", "web-1")
    make_vm(vms, "db", "db", suspended=True)
    make_vm(vms, "off", "off")
    env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(home), "FAKE_VMX_RUNNING": str(web),
           "FAKE_CLI_LOG": str(tmp_path / "calls.log"), "LANG": "C"}
    return tmp_path, env


@pytest.fixture
def world(tmp_path):
    return _build_world(tmp_path)


def _collect_sh(world):
    tmp, env = world
    (tmp / "out").mkdir()
    script = S.write_scripts(tmp / "scripts")[0]
    r = subprocess.run(["sh", str(script), str(tmp / "out")], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return next((tmp / "out").glob("vmloom-collect-*"))


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """Une seule collecte réelle (script sh + faux outils) pour tous les tests du module."""
    w = _build_world(tmp_path_factory.mktemp("kit"))
    return w, _collect_sh(w)


def collect_sh(world):
    return _collect_sh(world)


@needs_sh
def test_sh_collector_end_to_end_then_import_then_replay(shared):
    (tmp, env), folder = shared
    b = B.read_folder(folder)
    assert b.manifest["collector"] == "sh" and b.manifest["mode"] == "read-only"
    assert set(b.hypervisors()) == {"virtualbox", "vmware", "libvirt"}
    # jamais une commande qui modifie n'a été lancée
    log = (tmp / "calls.log").read_text()
    for verb in C.FORBIDDEN_VERBS:
        assert not re.search(rf"(^|\s){re.escape(verb)}(\s|$)", log), verb
    # rejeu : les VRAIS providers relisent ce qui a été enregistré
    ex = ReplayExecutor(b, workdir=tmp / "replay")
    res = import_bundle(folder, tmp / "imports")
    rep = res["report"]
    assert rep["replay_misses"] == []                                           # le collecteur a tout ce que les analyseurs demandent
    hv = rep["analysis"]["hypervisors"]
    assert hv["virtualbox"]["vm_count"] == 3 and hv["libvirt"]["vm_count"] == 3 and hv["vmware"]["vm_count"] == 3
    assert hv["vmware"]["states"] == {"running": 1, "saved": 1, "poweroff": 1}
    assert hv["libvirt"]["states"] == {"running": 1, "poweroff": 1, "saved": 1}
    assert hv["virtualbox"]["info_failed"] == [] and hv["libvirt"]["info_failed"] == []
    assert hv["libvirt"]["guest_ip"]["found"] == 1
    assert rep["tool_versions"]["virtualbox"].startswith("7.2.22")


@needs_sh
def test_import_report_is_anonymised_and_private_files_stay_private(shared):
    (tmp, _), folder = shared
    res = import_bundle(folder, tmp / "imports")
    out = Path(res["out"])
    shared = "".join(p.read_text() for p in (out / "a-envoyer").iterdir())
    for secret in ("ubuntu-a", "debian-a", "prod-db", "web-1", "11111111-aaaa", "192.168.122.50", "192.168.10.5"):
        assert secret not in shared, secret
    corr = json.loads((out / "prive" / "correspondance.json").read_text())
    assert "ubuntu-a" in corr["vm"]                                              # la correspondance existe… mais à part
    assert not (out / "a-envoyer" / "correspondance.json").exists()
    assert folder.exists() and not res["raw_deleted"]


@needs_sh
def test_import_can_delete_the_raw_bundle(shared, tmp_path):
    (tmp, _), original = shared
    folder = tmp_path / "copy"
    shutil.copytree(original, folder)
    res = import_bundle(folder, tmp / "imports", delete_raw=True)
    assert res["raw_deleted"] and not folder.exists()


@needs_sh
def test_sanitised_fixtures_are_replayable_non_regression_data(shared):
    (tmp, _), folder = shared
    res = import_bundle(folder, tmp / "imports")
    b = load_fixtures(Path(res["out"]) / "a-envoyer" / "fixtures.json")
    ex = ReplayExecutor(b, workdir=tmp / "r2")
    from vmloom.collect.importer import _analyse
    hv = run(_analyse(b, ex))["hypervisors"]
    assert hv["virtualbox"]["vm_count"] == 3 and hv["libvirt"]["vm_count"] == 3


@needs_sh
def test_python_collector_produces_the_same_records_as_the_sh_script(shared, monkeypatch):
    (tmp, env), folder_sh = shared
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(env["HOME"])))
    out = tmp / "py"
    out.mkdir()
    folder_py = Collector(out, say=lambda *_: None).run()
    a = {(r.probe, r.param) for r in B.read_folder(folder_sh).records if r.probe != "host.info"}
    p = {(r.probe, r.param) for r in B.read_folder(folder_py).records if r.probe != "host.info"}
    assert a == p
    assert B.read_folder(folder_py).manifest["collector"] == "python"


def test_python_collector_skips_missing_tools_without_failing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    for k in ("VBOXMANAGE", "VMRUN", "VIRSH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr("vmloom.collect.runner.find_tool", lambda *a, **k: None)
    folder = Collector(tmp_path, say=lambda *_: None).run()
    b = B.read_folder(folder)
    assert b.hypervisors() == []
    assert {r.probe for r in b.records} <= {"host.info", "vmware.find_vmx"}


# ---- format de dossier : robustesse de la lecture ---------------------------------------------------------------------
def mk(tmp_path, index, manifest="schema=1\ncollector=sh\n", files=None):
    d = tmp_path / "b"
    (d / "out").mkdir(parents=True)
    (d / "manifest.ini").write_text(manifest)
    (d / "index.tsv").write_text(index)
    for name, data in (files or {}).items():
        (d / "out" / name).write_bytes(data)
    return d


def test_bundle_rejects_missing_or_foreign_schema(tmp_path):
    with pytest.raises(VmloomError):
        B.read_folder(tmp_path)
    with pytest.raises(VmloomError):
        B.read_folder(mk(tmp_path, "", manifest="schema=99\n"))


def test_bundle_never_uses_names_from_the_index_as_paths(tmp_path):
    d = mk(tmp_path, "0001\tvbox.version\t../../etc/passwd\t0\t5\n", files={"0001.out": b"7.2.22"})
    b = B.read_folder(d)
    assert b.records[0].stdout == "7.2.22" and b.records[0].param == "../../etc/passwd"      # c'est une simple donnée


def test_bundle_rejects_garbage_index_and_ignores_unknown_probes(tmp_path):
    with pytest.raises(VmloomError):
        B.read_folder(mk(tmp_path, "not a valid line\n"))
    b = B.read_folder(mk(tmp_path / "x", "0001\tfuture.probe\t\t0\t1\n0002\tvbox.version\t\t0\t1\n", files={"0002.out": b"7"}))
    assert [r.probe for r in b.records] == ["vbox.version"]


def test_bundle_decodes_utf16_bom_and_crlf(tmp_path):
    raw = '"vm" {abc}\r\n'.encode("utf-16")
    b = B.read_folder(mk(tmp_path, "0001\tvbox.list_vms\t\t0\t1\n", files={"0001.out": raw}))
    assert b.records[0].stdout == '"vm" {abc}'
    b2 = B.read_folder(mk(tmp_path / "y", "0001\tvbox.list_vms\t\t0\t1\n", files={"0001.out": b"\xef\xbb\xbf\"vm\" {abc}\r\n"}))
    assert b2.records[0].stdout == '"vm" {abc}'


def test_bundle_caps_file_size(tmp_path):
    b = B.read_folder(mk(tmp_path, "0001\tvbox.version\t\t0\t1\n", files={"0001.out": b"x" * (B.MAX_FILE + 5000)}))
    assert len(b.records[0].stdout) <= B.MAX_FILE


# ---- ReplayExecutor ------------------------------------------------------------------------------------------------------
def test_replay_never_runs_mutating_commands_and_counts_misses():
    b = B.Bundle({"schema": "1"}, [B.Record(1, "vbox.version", "", 0, 1, "7.2.22", "")])
    ex = ReplayExecutor(b)
    with pytest.raises(ExecError):
        run(ex.run(Command("VBoxManage", ("startvm", "x"), mutating=True)))
    assert run(ex.run(Command("VBoxManage", ("--version",)))).stdout == "7.2.22"
    with pytest.raises(ExecError):
        run(ex.run(Command("VBoxManage", ("list", "vms"))))
    assert ex.misses == ["vbox.list_vms"]


def test_replay_reproduces_a_failed_command_like_the_real_tool():
    b = B.Bundle({"schema": "1"}, [B.Record(1, "libvirt.domstate", "ghost", 1, 1, "", "error: failed to get domain 'ghost'")])
    with pytest.raises(ExecError) as e:
        run(ReplayExecutor(b).run(Command("virsh", ("-c", "qemu:///system", "domstate", "ghost"))))
    assert "failed to get domain" in str(e.value)


def _strip_ps_strings(text: str) -> str:
    text = re.sub(r"'(?:[^']|'')*'", "''", text)
    return re.sub(r'"(?:[^"`]|`.)*"', '""', text)


def test_powershell_script_static_sanity():
    ps = S.gen_ps1()
    plain = _strip_ps_strings(ps)
    plain = re.sub(r"#.*", "", plain)
    for a, b in ("{}", "()", "[]"):
        assert plain.count(a) == plain.count(b), (a, b)
    assert "GetNewClosure" not in ps                      # ne s'écrit pas ainsi en mode commande
    assert ps.lstrip().startswith("#") and "param([string]$OutDir" in ps
    assert ps.index("param(") < ps.index("function ")      # param() doit précéder le code


def test_bat_script_does_not_rely_on_delayed_expansion_in_for_sets():
    bat = S.gen_bat_basic()
    assert re.search(r'in \("%OUT%\\vbox-list\.tmp"\)', bat) and "LISTN" not in bat
    assert "\t" in bat                                     # séparateurs TAB de index.tsv
    assert bat.count("call :next") == bat.count("call :done") or bat.count("call :next") >= bat.count("call :done")


# ---- commandes CLI : collect / collect-scripts / import -------------------------------------------------------------------
from typer.testing import CliRunner
from vmloom import cli

_runner = CliRunner()


def test_cli_collect_scripts_writes_collect_and_scenario_files(tmp_path):
    r = _runner.invoke(cli.app, ["collect-scripts", "--out", str(tmp_path / "s"), "--json"])
    assert r.exit_code == 0 and len(json.loads(r.stdout)["files"]) == 9
    assert (tmp_path / "s" / "collect.bat").exists()
    r2 = _runner.invoke(cli.app, ["scripts-collecte", "--out", str(tmp_path / "s2"), "--only", "virtualbox"])   # alias français
    assert r2.exit_code == 0 and "libvirt." not in (tmp_path / "s2" / "collect.sh").read_text()


def test_cli_collect_checks_its_arguments_and_asks_before_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "LANG", "en")
    monkeypatch.setattr(cli, "_is_tty", lambda: False)
    assert _runner.invoke(cli.app, ["collect", "--only", "xen", "--yes"]).exit_code == 2
    assert _runner.invoke(cli.app, ["collect", "--out", str(tmp_path)]).exit_code == 3          # pas de terminal, pas de --yes
    monkeypatch.setattr(cli, "_is_tty", lambda: True)
    r = _runner.invoke(cli.app, ["collect", "--out", str(tmp_path)], input="n\n")
    assert r.exit_code == 3 and "ONLY READ" in r.output and "vbox.list_vms" in r.output
    assert not list(tmp_path.glob("vmloom-collect-*"))


def test_cli_import_rejects_a_foreign_folder(tmp_path):
    r = _runner.invoke(cli.app, ["import", str(tmp_path), "--json"])
    assert r.exit_code == 2 and json.loads(r.stdout)["error"]["key"] == "bundle_invalid"


@needs_sh
def test_cli_collect_then_import_then_delete_raw(world, monkeypatch):
    tmp, env = world
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(env["HOME"])))
    monkeypatch.setattr(cli, "_is_tty", lambda: False)
    r = _runner.invoke(cli.app, ["collect", "--yes", "--out", str(tmp / "c"), "--json"])
    assert r.exit_code == 0, r.output
    summary = json.loads(r.stdout)
    assert set(summary["hypervisors_found"]) == {"virtualbox", "vmware", "libvirt"}
    folder = Path(summary["folder"])
    # supprimer le brut sans terminal et sans --yes : refusé, rien n'est supprimé
    assert _runner.invoke(cli.app, ["import", str(folder), "--out", str(tmp / "i"), "--delete-raw"]).exit_code == 3 and folder.exists()
    r = _runner.invoke(cli.app, ["importer", str(folder), "--out", str(tmp / "i"), "--delete-raw", "--yes"])
    assert r.exit_code == 0 and "Raw folder deleted" in r.output or "supprimé" in r.output
    assert not folder.exists() and list((tmp / "i").glob("import-*/a-envoyer/rapport.md"))


def test_file_names_and_snapshot_names_are_anonymised():
    """Régression (vraie collecte a6) : le nom d'origine d'une VM renommée, un ISO personnel et les snapshots fuyaient."""
    from vmloom.collect.importer import _clean
    from vmloom.validate import Sanitizer
    san = Sanitizer(); san.register("vm-renamed")
    raw = ('rec_screen_dest_filename="C:\\\\Users\\\\bob\\\\VirtualBox VMs\\\\X\\\\Kali linux-screen0.webm"\n'
           '"SCSI-0-0"="C:\\\\Users\\\\bob\\\\VirtualBox VMs\\\\X\\\\GNS3 VM-disk001.vdi"\n'
           '"SATA-1-0"="C:\\\\Users\\\\bob\\\\Downloads\\\\SERVER_EVAL_x64FRE_fr-fr.iso"\n'
           '"IDE-0-0"="C:\\\\Program Files\\\\Oracle\\\\VirtualBox\\\\VBoxGuestAdditions.iso"\n')
    out = _clean(san, raw)
    for secret in ("Kali", "GNS3", "SERVER_EVAL", "bob"):
        assert secret not in out, secret
    assert out.count(".webm") == 1 and ".vdi" in out and ".iso" in out and "VBoxGuestAdditions.iso" in out
    assert _clean(san, raw) == out                                     # stable : même nom -> même alias


@needs_sh
def test_expected_nonzero_snapshot_message_is_not_a_failure_and_coverage_is_reported(shared):
    (tmp, _), folder = shared
    rep = import_bundle(folder, tmp / "imports")["report"]
    assert all("does not have any snapshots" not in f["error"] for f in rep["commands"]["failures"])
    assert rep["commands"]["expected_nonzero"] >= 1
    assert rep["coverage"]["hypervisors_missing"] == []
    assert "states_missing" in rep["coverage"]["per_hypervisor"]["virtualbox"]


def test_nat_rule_names_are_anonymised():
    from vmloom.collect.importer import _clean
    from vmloom.validate import Sanitizer
    san = Sanitizer()
    out = _clean(san, 'Forwarding(0)="GNS3VM,tcp,127.0.0.1,54608,,80"\nForwarding(1)="ssh,tcp,,2222,,22"\n')
    assert "GNS3VM" not in out and "ssh," not in out and out.count("rule-") == 2
