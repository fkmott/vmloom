from vmloom.diagnostics import find_issues
from vmloom.errors import HintedExecError, ExecError, VmloomError
from vmloom.humanize import humanize


def test_tool_names_become_commands_en_and_fr():
    assert humanize("vm_logs (errors_only=true)", "en", "VM de test") == 'vmloom logs "VM de test" --errors'
    assert humanize("vm_logs (errors_only=true)", "fr", "VM de test") == 'vmloom traces "VM de test" --errors'
    assert humanize("explain_error VML-E009", "en") == "vmloom explain VML-E009"
    assert humanize("explain_error VML-E009", "fr") == "vmloom expliquer VML-E009"
    assert humanize("Run vm_health: it lists", "en") == "Run vmloom health: it lists"
    assert humanize("pass force=true", "en") == "pass --force"


def test_unknown_vm_uses_placeholder():
    assert humanize("vm_logs", "en") == 'vmloom logs "<VM>"'


def test_no_tool_name_survives_in_human_error_messages():
    msg = VmloomError("vm_unknown", vm="x").localized("en")
    assert "vm_list" not in msg and "vmloom list" in msg
    assert "force=true" not in VmloomError("force_required", action="poweroff").localized("en")


def test_catalog_hints_have_no_tool_names_for_humans():
    from vmloom.diagnostics import CATALOG
    for issue in CATALOG:
        text = " ".join(issue.text("en", "fixes") + issue.text("fr", "fixes"))
        h = humanize(text, "en")
        for banned in ("vm_logs", "vm_health", "vm_list", "explain_error", "errors_only"):
            assert banned not in h, (issue.code, banned)


def test_hinted_error_human_text_is_humanized():
    base = ExecError("exec_failed", code=1, detail="VERR_VMX_NO_VMX")
    err = HintedExecError(base, find_issues("VERR_VMX_NO_VMX"))
    assert "vm_" not in err.localized("en").replace("vmloom", "")
