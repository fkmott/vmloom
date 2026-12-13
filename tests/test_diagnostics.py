import asyncio
import pytest
from conftest import make_service
from vmloom.diagnostics import CATALOG, describe, find_issues, get_issue
from vmloom.errors import ExecError, HintedExecError
from vmloom.executor import Result

SAMPLES = {   # Real or representative messages -> expected code.
    "VERR_VMX_MSR_ALL_VMX_DISABLED": "VML-E001",
    "VT-x is disabled in the BIOS for all CPU modes (VERR_VMX_MSR_ALL_VMX_DISABLED)": "VML-E001",
    "VERR_NEM_VM_CREATE_FAILED (VERR_NEM_MISSING_KERNEL_API_2)": "VML-E002",
    "Kernel driver not installed (rc=-1908)": "VML-E003",
    "The machine 'x' is already locked for a session (or being unlocked)": "VML-E004",
    "Could not find a registered machine named 'zzz'": "VML-E005",
    "VD: error VERR_FILE_NOT_FOUND opening image file": "VML-E006",
    "Failed to open/create the internal network 'intnet' (VERR_INTNET_FLT_IF_NOT_FOUND)": "VML-E008",
    "Guru Meditation 1234": "VML-E009",
    "Failed to lock the file. Cannot open the disk ... .lck": "VML-E010",
    "The VMware Authorization Service is not running": "VML-E011",
    "error: Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied": "VML-E014",
    "error: failed to connect to the hypervisor\nerror: Failed to connect socket to '/var/run/libvirt/libvirt-sock': No such file or directory": "VML-E015",
    "error: Requested operation is not valid: domain is not running": "VML-E016",
    "No space left on device": "VML-E018",
    "failed to spawn monty worker: monty.exe: Une stratégie de contrôle d'application a bloqué ce fichier. (os error 4551)": "VML-E019",
}


@pytest.mark.parametrize("text,code", SAMPLES.items())
def test_known_messages_are_recognized(text, code):
    assert code in [i.code for i in find_issues(text)], text


def test_permission_denied_on_libvirt_socket_is_not_the_generic_one():
    codes = [i.code for i in find_issues("Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied")]
    assert "VML-E014" in codes and "VML-E007" not in codes


def test_unknown_message_gives_no_false_hint():
    assert find_issues("everything is fine, 42 VMs") == []


def test_every_entry_is_complete_and_bilingual():
    codes = [i.code for i in CATALOG]
    assert len(codes) == len(set(codes))
    for i in CATALOG:
        for lang in ("en", "fr"):
            d = describe(i, lang)
            assert d["title"] and d["why"] and d["fixes"], (i.code, lang)
        assert describe(i, "en")["title"] != describe(i, "fr")["title"]
    assert get_issue("vml-e019").code == "VML-E019" and get_issue("nope") is None


class Broken:
    def __init__(self, detail):
        self.detail = detail

    async def run(self, cmd):
        if cmd.args[:2] == ("list", "vms"):
            return Result('"x" {11111111-2222-3333-4444-555555555555}')
        if cmd.args[0] == "showvminfo":
            return Result('VMState="poweroff"\nostype="Linux"\nmemory=512\ncpus=1\n')
        raise ExecError("exec_failed", code=1, detail=self.detail)


def test_tool_errors_carry_the_diagnosis_for_the_ai_and_the_human(tmp_path):
    s = make_service(Broken("VERR_VMX_NO_VMX: VT-x is not available"), "exec", audit_log=tmp_path / "a.jsonl")
    with pytest.raises(HintedExecError) as e:
        asyncio.run(s.vm_start("x"))
    assert "VML-E001" in str(e.value) and "BIOS" in str(e.value)                 # English for the AI.
    assert "BIOS" in e.value.localized("fr") and "processeur" in e.value.localized("fr")
    assert any(ev.get("issues") == ["VML-E001"] for ev in s.audit.tail(10))       # Recorded in the audit log.


def test_list_errors_include_codes_and_hint():
    class Dead:
        async def run(self, cmd):
            raise ExecError("exec_failed", code=1, detail="Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied")
    from conftest import VBOX_ONLY
    provs = {"virtualbox": {"enabled": False}, "vmware": {"enabled": False}, "libvirt": {"enabled": True, "virsh": "virsh"}}
    res = asyncio.run(make_service(Dead(), "read", providers=provs).vm_list())
    assert res["errors"][0]["issues"] == ["VML-E014"] and "libvirt" in res["errors"][0]["hint"]
