"""Scénario sur VM jetable : sécurité (statique), exécution RÉELLE du script sh avec de faux outils à états, import et comparaison d'états."""
import json, platform, re, subprocess
from pathlib import Path

import pytest

from test_collect import _build_world, needs_sh
from vmloom.collect import bundle as B, catalog as C, scenario as SC, scripts as S
from vmloom.collect.importer import import_bundle


# ---- statique : rien ne vise autre chose que la VM jetable --------------------------------------------------------------------
def test_every_mutating_step_targets_only_the_throwaway_vm():
    sh = SC.gen_scenario_sh()
    for line in sh.splitlines():
        m = re.match(r"\s*(step|stepc|stepf)\s+(\S+)\s+(?:\S+\s+)?(?:\S+\s+)?(.*)", line)
        if not m or m.group(1) == "stepf":
            continue
        assert '"$SCN"' in line or '"$VMX"' in line, line                  # chaque commande qui modifie nomme NOTRE VM
    for line in sh.splitlines():
        if "rm " in line and "-f" in line:
            assert '"$OUT"' in line or '"$SCNDIR"' in line, line               # jamais de suppression ailleurs
    assert "SCENARIO" in sh and "VMLOOM_SCN_YES" in sh and "trap cleanup_current EXIT" in sh
    assert 'SCN="vmloom-scn-$SUFFIX"' in sh and "unregistervm" in sh and "deleteVM" in sh and "undefine" in sh


def test_powershell_scenario_is_guarded_and_static_sane():
    ps = SC.gen_scenario_ps1()
    for line in ps.splitlines():
        if "'scn.step'" in line and "Run-Tool" in line:
            assert "$Scn" in line or "$VmxFile" in line, line
        if "Get-Command" in line:
            continue
        if re.search(r"\b(New-VM|Start-VM|Stop-VM|Remove-VM|Save-VM|Suspend-VM|Resume-VM|Checkpoint-VM|Restore-VMSnapshot|Remove-VMSnapshot)\b", line) \
                and "function" not in line:
            assert "$Scn" in line, line
    for line in ps.splitlines():
        if "Remove-Item" in line:
            assert "scn-vmware" in line, line
    assert "Tapez SCENARIO" in ps and "VMLOOM_SCN_YES" in ps and "finally" in ps
    from test_collect import _strip_ps_strings
    plain = re.sub(r"#.*", "", _strip_ps_strings(ps))
    for a, b in ("{}", "()", "[]"):
        assert plain.count(a) == plain.count(b), (a, b)
    assert "-Name $Scn" in ps or "-VMName $Scn" in ps


def test_collect_scripts_never_contain_scenario_commands():
    for name, text in S.generate_all().items():
        if not name.startswith("scenario"):
            assert "vmloom-scn" not in text and "scn.step" not in text, name


# ---- exécution réelle (sh + faux outils à états) --------------------------------------------------------------------------------
def _run(world, tmp_path, extra=None, stdin=None, yes=True):
    tmp, env = world
    env = {**env, "FAKE_STATE": str(tmp / "state.json"), "VMLOOM_SCN_ONLY": "virtualbox,vmware,libvirt", "VMLOOM_SCN_NOWAIT": "1",
           **(extra or {})}
    if yes:
        env["VMLOOM_SCN_YES"] = "1"
    (tmp / "out").mkdir(exist_ok=True)
    script = S.write_scripts(tmp / "scripts")[[p.name for p in S.write_scripts(tmp / "scripts")].index("scenario.sh")]
    r = subprocess.run(["sh", str(script), str(tmp / "out")], env=env, capture_output=True, text=True, timeout=300, input=stdin)
    return r, tmp / "state.json"


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    w = _build_world(tmp_path_factory.mktemp("scn"))
    r, state = _run(w, w[0])
    return w, r, state


@needs_sh
def test_scenario_runs_creates_walks_states_and_deletes_its_vm(ran):
    (tmp, _), r, state = ran
    assert r.returncode == 0, r.stderr
    folder = next((tmp / "out").glob("vmloom-collect-*-scenario"))
    b = B.read_folder(folder)
    assert b.manifest["scenario"] == "yes" and b.manifest["mode"] == "scenario" and b.manifest["scenario_vm"].startswith("vmloom-scn-")
    phases = [r.phase for r in b.records if r.phase]
    assert any(p.startswith("vbox-") for p in phases) and any(p.startswith("vmw-") for p in phases)
    # nettoyage : plus aucune VM jetable nulle part
    st = json.loads(state.read_text())
    assert st["vbox"] == {} and st["vmw"] == {} and (st["lv"] == {} or platform.machine() != "x86_64")
    assert not (folder / "scn-vmware").exists()


@needs_sh
def test_scenario_never_touches_an_existing_vm(ran):
    (tmp, _), r, _ = ran
    verbs = C.FORBIDDEN_VERBS | {"take", "restore"}
    for line in (tmp / "calls.log").read_text().splitlines():
        tok = line.split()
        mutating = bool(set(tok) & verbs) or (tok[0] in ("vbox", "vmrun") and "snapshot" in tok and "list" not in tok)
        if mutating:
            assert "vmloom-scn" in line, line                              # nom de la VM ou son dossier temporaire (define)
    for existing in ("ubuntu-a", "debian-a", "prod-db", "web-1"):
        assert not any(existing in l and set(l.split()) & verbs for l in (tmp / "calls.log").read_text().splitlines())


@needs_sh
def test_scenario_import_compares_expected_states_with_what_the_real_providers_read(ran):
    (tmp, _), _, _ = ran
    folder = next((tmp / "out").glob("vmloom-collect-*-scenario"))
    res = import_bundle(folder, tmp / "imports")
    sc = res["report"]["scenario"]
    vb = sc["hypervisors"]["virtualbox"]
    assert vb["steps"] == 12 and vb["steps_failed"] == 0 and vb["mismatched"] == 0 and vb["cleanup"]["ok"], vb
    assert set(vb["states_observed"]) == {"poweroff", "running", "paused", "saved"}
    assert all("replay_misses" not in e for e in vb["phases"]), [e for e in vb["phases"] if "replay_misses" in e]
    ph = {e["step"]: e for e in vb["phases"]}
    assert ph["snapshot_live"]["snapshots"] == 1 and ph["snapshot_off"]["snapshots"] == 2          # vrai nombre de snapshots (pas de VM)
    assert ph["snapshot_restore"]["observed"] == "saved" and ph["snapshot_restore"]["expected"] == "saved"   # reel VirtualBox 7.2
    assert ph["snapshot_delete"]["snapshots"] == 1
    vm = sc["hypervisors"]["vmware"]
    assert vm["steps_failed"] == 0 and "saved" in vm["states_observed"] and "running" in vm["states_observed"]
    assert vm["mismatched"] == 0 and vm["cleanup"]["ok"]
    cov = res["report"]["coverage"]["per_hypervisor"]["virtualbox"]
    assert "saved" in cov["states_seen"] and "paused" in cov["states_seen"]
    # fixtures : les phases sont conservées et rejouables
    from vmloom.collect.importer import load_fixtures
    fx = load_fixtures(Path(res["out"]) / "a-envoyer" / "fixtures.json")
    assert any(r.phase for r in fx.records)


@needs_sh
@pytest.mark.skipif(platform.machine() != "x86_64", reason="libvirt scenario needs x86_64")
def test_scenario_libvirt_states(ran):
    (tmp, _), _, _ = ran
    folder = next((tmp / "out").glob("vmloom-collect-*-scenario"))
    sc = import_bundle(folder, tmp / "imports2")["report"]["scenario"]["hypervisors"]["libvirt"]
    assert sc["steps_failed"] == 0 and sc["mismatched"] == 0 and sc["cleanup"]["ok"], sc
    assert set(sc["states_observed"]) == {"poweroff", "running", "paused", "saved"}


@needs_sh
def test_scenario_asks_for_confirmation_and_changes_nothing_when_declined(tmp_path):
    w = _build_world(tmp_path)
    r, state = _run(w, tmp_path, stdin="no\n", yes=False)
    assert r.returncode == 3 and "annule" in r.stdout
    assert not state.exists() and "vmloom-scn-" not in (tmp_path / "calls.log").read_text() if (tmp_path / "calls.log").exists() else True


@needs_sh
def test_scenario_stops_at_once_when_creation_fails(tmp_path):
    w = _build_world(tmp_path)
    r, state = _run(w, tmp_path, extra={"FAKE_FAIL_CREATE": "1", "VMLOOM_SCN_ONLY": "virtualbox"})
    assert r.returncode == 0
    log = (tmp_path / "calls.log").read_text()
    for verb in ("startvm", "controlvm", "unregistervm", "modifyvm"):
        assert verb not in log, verb                                           # rien d'autre n'est lancé, rien à nettoyer


@needs_sh
def test_scenario_cleans_up_even_when_a_step_fails(tmp_path):
    w = _build_world(tmp_path)
    r, state = _run(w, tmp_path, extra={"FAKE_FAIL_VERB": "savestate", "VMLOOM_SCN_ONLY": "virtualbox"})
    assert r.returncode == 0
    assert json.loads(state.read_text())["vbox"] == {}                         # la VM jetable est supprimée malgré l'échec
    folder = next((tmp_path / "out").glob("vmloom-collect-*-scenario"))
    sc = import_bundle(folder, tmp_path / "imports")["report"]["scenario"]["hypervisors"]["virtualbox"]
    assert sc["steps_failed"] >= 1


@needs_sh
def test_tout_sh_runs_collection_then_scenario_in_one_go(tmp_path):
    tmp, env = _build_world(tmp_path)
    env = {**env, "FAKE_STATE": str(tmp / "state.json"), "VMLOOM_SCN_ONLY": "virtualbox", "VMLOOM_SCN_NOWAIT": "1", "VMLOOM_SCN_YES": "1"}
    script = S.write_scripts(tmp / "scripts")[[p.name for p in S.write_scripts(tmp / "scripts")].index("tout.sh")]
    r = subprocess.run(["sh", str(script), str(tmp / "out")], env=env, capture_output=True, text=True, timeout=200)
    assert r.returncode == 0, r.stderr
    folders = sorted(p.name for p in (tmp / "out").glob("vmloom-collect-*"))
    assert len(folders) == 2 and sum(f.endswith("-scenario") for f in folders) == 1, folders
    assert "ETAPE 1/2" in r.stdout and "ETAPE 2/2" in r.stdout and "python -m vmloom import" in r.stdout
    assert "[3/12] VirtualBox : demarrage ... OK (etat attendu : en marche)" in r.stdout          # suivi en francais, etape par etape
    assert "liste des VM VirtualBox ... OK" in r.stdout and "element(s) a examiner" in r.stdout and "- element 1/" in r.stdout
    assert "Resultats dans :" in r.stdout and "TERMINE" in r.stdout


def test_tout_bat_chains_collect_then_scenario_with_a_fallback():
    bat = S.generate_all()["tout.bat"]
    assert bat.index("collect.ps1") < bat.index("scenario.ps1") and "collect-basic.bat" in bat
    assert bat.count("\r\n") > 10 and "ETAPE 1/2" in bat and "ETAPE 2/2" in bat


def test_tout_bat_has_no_static_admin_or_hyperv_claim_and_names_the_output_folder():
    bat = S.generate_all()["tout.bat"]
    assert "net session" not in bat and "NOTE:" not in bat                  # l'ancien test d'admin mentait (service Serveur arrete)
    assert "%OUTD%" in bat and "n existe pas" in bat                       # dit toujours ou sont les resultats, ou qu'il n'y en a pas


def test_powershell_scripts_detect_admin_and_hyperv_dynamically_and_report_in_french():
    col, scn = S.generate_all()["collect.ps1"], S.generate_all()["scenario.ps1"]
    for ps in (col, scn):
        assert "$HvState" in ps and "is_admin=True" in ps and "$IsAdmin" in ps
    assert "module Get-VM absent ; fonctionnalite Windows Hyper-V : ' + $HvState" in col
    assert "NON administrateur" in col and "ATTENTION : impossible d ecrire dans" in col and "TEMPORAIRE" in col   # repli si la cle est en lecture seule
    assert "fonctionnalite Windows Hyper-V : ' + $HvState" in scn and "$script:PhT" in scn and "etat attendu" in scn
    assert "Resultats dans :" in col and "Resultats dans :" in scn and "$Labels = @{" in col and "$SlabelsFr" in scn


def test_progress_labels_are_french_and_only_cover_the_commands_of_each_script():
    from vmloom.collect.catalog import LABELS_FR, probes_for, HYPERVISORS
    assert {p.id for p in probes_for(HYPERVISORS)} - {"host.info"} <= set(LABELS_FR)       # aucune sonde sans libelle
    files = S.generate_all()
    assert "hyperv." not in files["collect.sh"] and "libvirt." not in files["collect.ps1"] and "libvirt." not in files["collect-basic.bat"]
