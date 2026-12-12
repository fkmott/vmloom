"""Import par lot (une tournee en une commande), zip unique, couverture cumulee et honnete."""
from __future__ import annotations
import json, shutil, zipfile
from pathlib import Path

from test_collect import needs_sh, shared  # noqa: F401  (fixture)
from vmloom import __build__
from vmloom.collect import importer as I
from vmloom.collect.importer import _cov_entry, find_bundles, import_many, merge_coverage


def _parent(tmp, folder, n=2):
    root = tmp / "kit" / "collectes"
    for i in range(n):
        shutil.copytree(folder, root / f"{folder.name}-{i}" if i else root / folder.name)
    return root


@needs_sh
def test_find_bundles_accepts_a_bundle_a_folder_of_bundles_or_the_kit_folder(shared, tmp_path):
    (_, _), folder = shared
    root = _parent(tmp_path, folder)
    assert find_bundles(folder) == [folder]
    assert len(find_bundles(root)) == 2
    assert len(find_bundles(root.parent)) == 2                 # dossier du kit : on trouve collectes/ tout seul
    assert find_bundles(tmp_path / "vide") == []


@needs_sh
def test_batch_import_makes_one_zip_with_only_shareable_files(shared, tmp_path):
    (_, _), folder = shared
    root = _parent(tmp_path, folder)
    res = import_many(root, tmp_path / "imports")
    assert len(res["items"]) == 2 and res["zip"] and Path(res["zip"]).exists()
    names = zipfile.ZipFile(res["zip"]).namelist()
    assert any(n.endswith("couverture.json") for n in names)
    for it in res["items"]:
        for f in ("rapport.json", "rapport.md", "fixtures.json", "compat.json"):
            assert any(n.endswith(f"{it['name']}/{f}") for n in names), (it["name"], f)
    assert not any("correspondance" in n or "prive" in n for n in names)            # rien de prive dans le zip
    blob = b"".join(zipfile.ZipFile(res["zip"]).read(n) for n in names)
    assert b"debian-a" not in blob and b"prod-db" not in blob                      # noms reels des VM absents


@needs_sh
def test_batch_import_skips_what_is_already_imported_unless_again(shared, tmp_path):
    (_, _), folder = shared
    root = _parent(tmp_path, folder)
    first = import_many(root, tmp_path / "imports")
    assert (root / folder.name / I.MARKER).read_text() == str(__build__)
    second = import_many(root, tmp_path / "imports")
    assert second["items"] == [] and second["zip"] is None and len(second["skipped"]) == 2
    assert len(import_many(root, tmp_path / "imports", again=True)["items"]) == 2
    assert first["coverage"] == merge_coverage(first["reports"])


def test_coverage_is_computed_not_fixed():
    only_vbox = {"hypervisors": {"virtualbox": {"states": {"poweroff": 2}, "with_snapshots": 0, "guest_ip": {"found": 0}}}}
    cov = I._coverage(only_vbox, None, None)
    assert cov["hypervisors_missing"] == ["vmware", "libvirt"]
    assert cov["per_hypervisor"]["virtualbox"]["states_missing"] == ["running", "paused", "saved"]
    both = {"hypervisors": {"virtualbox": {"states": {"poweroff": 1, "running": 1, "paused": 1, "saved": 1}, "with_snapshots": 1,
                                           "guest_ip": {"found": 1}},
                            "vmware": {"states": {"running": 1}, "with_snapshots": 0, "guest_ip": {"found": 0}},
                            "libvirt": {"states": {}, "with_snapshots": 0, "guest_ip": {"found": 0}}}}
    cov2 = I._coverage(both, None, None)
    assert cov2["hypervisors_missing"] == [] and cov2["per_hypervisor"]["virtualbox"]["states_missing"] == []
    assert cov2["per_hypervisor"]["vmware"]["states_missing"] == ["poweroff", "saved"]       # paused = limite connue, pas a collecter


def test_known_limit_and_unsimulable_states_are_not_listed_as_to_collect():
    e = _cov_entry("vmware", ["running", "poweroff", "saved"], {})
    assert e["states_missing"] == [] and e["states_known_limit"] == ["paused"] and e["states_opportunistic"] == ["aborted"]
    e = _cov_entry("virtualbox", ["running", "poweroff", "saved", "paused", "aborted"], {})
    assert e["states_missing"] == [] and e["states_opportunistic"] == []


def test_merged_coverage_accumulates_over_the_whole_tour():
    r1 = {"coverage": {"per_hypervisor": {"virtualbox": {"states_seen": ["poweroff", "saved"]}}}}
    r2 = {"coverage": {"per_hypervisor": {"virtualbox": {"states_seen": ["running", "paused"], "from_scenario": ["running", "paused"]}}}}
    r3 = {"coverage": {"per_hypervisor": {"libvirt": {"states_seen": ["running"]}}}}
    m = merge_coverage([r1, r2, r3])
    assert m["hypervisors_missing"] == ["vmware"]
    assert m["per_hypervisor"]["virtualbox"]["states_missing"] == []
    assert m["per_hypervisor"]["libvirt"]["states_missing"] == ["poweroff", "paused", "saved"]


@needs_sh
def test_cli_import_on_a_folder_of_collections_prints_the_single_zip(shared, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from vmloom import cli
    (_, _), folder = shared
    root = _parent(tmp_path, folder)
    monkeypatch.chdir(tmp_path)
    r = CliRunner().invoke(cli.app, ["import", str(root)])
    assert r.exit_code == 0, r.output
    assert "envoi-" in r.output and ".zip" in r.output and len(list((tmp_path / "imports").glob("envoi-*.zip"))) == 1
    r = CliRunner().invoke(cli.app, ["import", str(root), "--delete-raw"])
    assert r.exit_code == 2


@needs_sh
def test_batch_import_leaves_only_the_zip_and_the_private_folder(shared, tmp_path):
    (_, _), folder = shared
    root = _parent(tmp_path, folder)
    res = import_many(root, tmp_path / "imports")
    left = sorted(p.name for p in (tmp_path / "imports").iterdir())
    assert len(left) == 2 and left[0].startswith("envoi-") and left[0].endswith(".zip") and left[1].startswith("prive-"), left   # pas de import-* en vrac
    assert not any(p.name.startswith(".travail") for p in (tmp_path / "imports").iterdir())
    assert res["envoi"] is None and any(Path(res["prive"]).rglob("correspondance.json"))
    kept = import_many(root, tmp_path / "imports2", again=True, keep_dirs=True)
    assert kept["envoi"] and Path(kept["envoi"]).is_dir()
