"""Correctifs du build 6, issus des vraies collectes (statique pour PowerShell/.bat : pas de pwsh dans le bac à sable)."""
from vmloom.collect.importer import _is_expected_failure
from vmloom.collect.scripts import gen_bat_basic, gen_ps1, gen_sh
from vmloom.collect.runner import Record
import inspect


def test_ps1_vmx_extension_exacte():
    s = gen_ps1()
    assert "-Filter *.vmx" in s and "$_.Extension -eq '.vmx'" in s      # *.vmx matche aussi .vmxf (noms courts 8.3)


def test_bat_vmx_extension_exacte():
    assert '/e /c:".vmx"' in gen_bat_basic()


def test_sh_vmrun_absent_pas_de_rc127():
    s = gen_sh()
    assert 'if [ -n "$VMRUN" ]; then' in s


def test_marqueurs_vmss_et_files():
    for s in (gen_sh(), gen_ps1(), gen_bat_basic()):
        assert "#vmloom:vmss=yes" in s
    assert "#vmloom:files=" in gen_sh() and "#vmloom:files=" in gen_ps1()


def test_hyperv_feature_fallback_serveur():
    assert "Get-WindowsFeature" in gen_ps1()


def test_echecs_attendus_vm_eteinte():
    sig = inspect.signature(Record)
    kw = {n: ("" if p.annotation in (str, "str") else 0) for n, p in sig.parameters.items() if p.default is inspect._empty}
    for probe in ("vmware.guest_ip", "vmware.check_tools"):
        kw.update(probe=probe, rc=1, stderr="Error: The virtual machine is not powered on", stdout="")
        assert _is_expected_failure(Record(**kw))


def test_ps1_pas_de_split_path_literalpath_parent():
    # PowerShell 5.1 : « Split-Path -LiteralPath ... -Parent » = « jeu de paramètres ne peut pas être résolu » (vu sur un vrai PC)
    import re
    assert not re.search(r"Split-Path\s+-LiteralPath[^\n]*-Parent", gen_ps1())


def test_vmware_guest_ip_sans_tools_renvoie_liste_vide(monkeypatch):
    import asyncio
    from pathlib import Path
    from vmloom.errors import ExecError
    from vmloom.providers.vmware import VMwareProvider

    p = VMwareProvider.__new__(VMwareProvider)

    async def find(vm): return vm, Path("x.vmx"), set()

    async def out(*a, **k):
        raise ExecError("exec_failed", code=-1, detail="Error: The VMware Tools are not running in the virtual machine: x.vmx")
    monkeypatch.setattr(p, "_find", find, raising=False)
    monkeypatch.setattr(p, "_out", out, raising=False)
    assert asyncio.run(p.guest_ips("a")) == []
