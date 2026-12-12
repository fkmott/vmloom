import pytest
from vmloom.errors import PolicyError
from vmloom.policy import Policy


def test_levels():
    p = Policy("exec")
    p.check("vm_list", "read")
    p.check("vm_start", "exec")
    with pytest.raises(PolicyError):
        p.check("vm_delete", "full")


def test_vm_cap_lowers_level():
    p = Policy("full", caps=[("prod-*", "read")])
    p.check("vm_start", "exec", "dev-1")
    with pytest.raises(PolicyError):
        p.check("vm_start", "exec", "prod-db")


def test_allowlist():
    p = Policy("full", allow_lists=[["lab-*"]])
    p.check("vm_start", "exec", "lab-1")
    with pytest.raises(PolicyError):
        p.check("vm_start", "exec", "other")


def test_layers_only_restrict():
    # liste utilisateur large + liste système étroite : l'intersection l'emporte
    p = Policy("full", allow_lists=[["*"], ["lab-*"]], caps=[("lab-1", "exec"), ("lab-1", "read")])
    assert p.visible("lab-1") and not p.visible("dev-1")
    assert p.effective("lab-1") == "read"


def test_invalid_level():
    with pytest.raises(ValueError):
        Policy("root")


def test_denial_message_tells_how_to_raise():
    with pytest.raises(PolicyError) as e:
        Policy("read").check("vm_start", "exec", "x")
    assert "vmloom permissions --set exec" in str(e.value)
