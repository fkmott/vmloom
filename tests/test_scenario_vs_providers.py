"""a7 : les commandes que les PROVIDERS de vmloom construisent sont celles que le scenario a executees pour de vrai
(VirtualBox 7.2, VMware Workstation 17, libvirt 12.6, Hyper-V Windows 11) et qui ont reussi. Si un provider s'en ecarte,
ce test le dit : une commande jamais essayee en vrai est un risque."""
from __future__ import annotations
import asyncio
from pathlib import Path

from vmloom.collect import scenario as S
from vmloom.providers import virtualbox as VB, vmware as VW, libvirt as LV, hyperv as HV


class Rec:
    """Faux executeur : enregistre les commandes mutantes et repond ce qu'il faut pour passer les controles d'etat."""
    def __init__(self, state): self.state, self.cmds = state, []


def _norm(argv, name, vmx=""):
    return [a.replace(name, "{N}").replace(vmx, "{VMX}") if a else a for a in argv]


def _scn(steps, label):
    return next(s for s in steps if s.label == label).args


def _vbox(monkeypatch, state):
    p = VB.VirtualBoxProvider.__new__(VB.VirtualBoxProvider)
    cmds = []

    async def need(vm, states, action, human): return vm

    async def out(*a, timeout=None, mutating=False):
        if mutating:
            cmds.append(list(a))
        return ""
    monkeypatch.setattr(p, "_need", need, raising=False)
    monkeypatch.setattr(p, "_out", out, raising=False)
    return p, cmds


def test_virtualbox_provider_commands_match_the_scenario(monkeypatch):
    p, cmds = _vbox(monkeypatch, "poweroff")
    for fn, args in ((p.start, ()), (p.pause, ()), (p.resume, ()), (p.save_state, ()), (p.poweroff, ()),
                     (p.snapshot_take, ("scn-live",)), (p.snapshot_restore, ("scn-live",)), (p.snapshot_delete, ("scn-off",))):
        asyncio.run(fn("{N}", *args))
    got = {c[0] + (" " + c[2] if c[0] in ("controlvm", "snapshot") else ""): tuple(c) for c in cmds}
    by = {s.label: s.args for s in S.VBOX_STEPS}
    assert got["startvm"][:2] == by["start"][:2] and got["controlvm pause"] == by["pause"]
    assert got["controlvm resume"] == by["resume"] and got["controlvm savestate"] == by["savestate"]
    assert got["controlvm poweroff"] == by["poweroff"]
    assert got["snapshot take"] == by["snapshot_live"][:3] + ("scn-live",) or got["snapshot take"][:3] == by["snapshot_live"][:3]
    assert got["snapshot restore"] == by["snapshot_restore"] and got["snapshot delete"] == by["snapshot_delete"]


def test_vmware_provider_commands_match_the_scenario(monkeypatch):
    p = VW.VMwareProvider.__new__(VW.VMwareProvider)
    cmds = []

    async def need(vm, states, action, human): return vm, Path("{VMX}")

    async def find(vm): return vm, Path("{VMX}"), set()

    async def out(*a, timeout=None, mutating=False):
        if mutating:
            cmds.append(list(a))
        return ""
    monkeypatch.setattr(p, "_need", need, raising=False)
    monkeypatch.setattr(p, "_find", find, raising=False)
    monkeypatch.setattr(p, "_out", out, raising=False)
    for fn, args in ((p.start, ()), (p.pause, ()), (p.resume, ()), (p.save_state, ()), (p.poweroff, ()),
                     (p.snapshot_take, ("scn-live",)), (p.snapshot_restore, ("scn-live",)), (p.snapshot_delete, ("scn-off",))):
        asyncio.run(fn("vm", *args))
    got = {c[0]: tuple(c) for c in cmds}
    by = {s.label: s.args for s in S.VMW_STEPS}
    assert got["start"] == by["start"] and got["pause"] == by["pause"] and got["unpause"] == by["unpause"]
    assert got["suspend"] == by["suspend"] and got["stop"] == by["stop"]                    # stop hard, comme le scenario
    assert got["snapshot"][:2] == by["snapshot_live"][:2] and got["revertToSnapshot"] == by["snapshot_restore"]
    assert got["deleteSnapshot"] == by["snapshot_delete"]


def test_vmware_saved_state_is_detected_whatever_the_vmss_name(tmp_path):
    vmx = tmp_path / "vm" / "scn.vmx"
    vmx.parent.mkdir()
    vmx.write_text("displayName = \"x\"\n")
    assert VW.VMwareProvider._state(vmx, set()) == "poweroff"
    (vmx.parent / "scn-3f2a.vmss").write_text("")              # nom different du .vmx : toujours « sauvegardee »
    assert VW.VMwareProvider._state(vmx, set()) == "saved"
    (vmx.parent / "scn-3f2a.vmss").unlink()
    (vmx.parent / "scn.vmss").write_text("")
    assert VW.VMwareProvider._state(vmx, set()) == "saved"
