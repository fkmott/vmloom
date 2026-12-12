"""Commandes exactes de restauration / suppression de snapshot pour VMware, libvirt, Hyper-V et Proxmox (faux outils)."""
import asyncio, json
import pytest

from conftest import FakeExecutor, make_service
from test_hyperv import FakePS, svc as hv_svc
from test_libvirt import FakeVirsh, svc as lv_svc
from test_proxmox import FakePVE, svc as pve_svc
from test_vmware import world, svc as vmw_svc          # noqa: F401  (fixture `world`)
from vmloom.errors import ExecError, VmloomError
from vmloom.executor import Command, Result
from vmloom.providers.proxmox import ProxmoxProvider


def run(c):
    return asyncio.run(c)


# ---- libvirt ------------------------------------------------------------------------------------------------
def test_libvirt_restore_and_delete_commands_and_verification():
    class V(FakeVirsh):
        cur = "after-update"
        async def run(self, cmd):
            a = cmd.args[2:]
            if a[0] == "snapshot-revert":
                self.calls.append(cmd); V.cur = a[2]; return Result("")
            if a[0] == "snapshot-delete":
                self.calls.append(cmd); return Result("")
            if a[0] == "snapshot-current":
                self.calls.append(cmd); return Result(V.cur + "\n")
            return await super().run(cmd)
    f = V()
    s = lv_svc(f, "full")
    r = run(s.snapshot_restore("db", "base", confirm="db"))
    assert r["status"] == "verified" and r["verification"]["observed"] == "base"
    assert any(c.endswith("snapshot-revert db base") for c in f.mutating)
    d = run(s.snapshot_delete("db", "after-update", dry_run=True))
    assert d["status"] == "planned" and d["would_run"][0].endswith("snapshot-delete db after-update")


def test_libvirt_refuses_running_vm():
    with pytest.raises(VmloomError):
        run(lv_svc(FakeVirsh(), "full").snapshot_restore("web", "base", confirm="web"))   # web tourne


# ---- Hyper-V --------------------------------------------------------------------------------------------------
def test_hyperv_restore_delete_use_env_name_and_exact_check():
    class H(FakePS):
        async def run(self, cmd):
            op = cmd.args[-1].split("# vmloom:")[1].split("\n")[0]
            if op in ("snap_restore", "snap_delete"):
                self.calls.append(cmd)
                if op == "snap_delete":
                    self.snaps[dict(cmd.env)["VMLOOM_VM"]].remove(dict(cmd.env)["VMLOOM_SNAP"])
                return Result("")
            return await super().run(cmd)
    f = H(); f.snaps["web"] = ["base", "v2"]
    s = hv_svc(f, "full")
    r = run(s.snapshot_delete("web", "v2", confirm="web"))
    assert r["status"] == "verified" and f.snaps["web"] == ["base"]
    r2 = run(s.snapshot_restore("web", "base", confirm="web"))
    assert r2["status"] == "completed_unverified"                       # Hyper-V ne dit pas quel est le snapshot courant
    script = [c for c in f.calls if c.mutating][-1]
    assert "VMLOOM_SNAP" in script.args[-1] and "base" not in script.args[-1]      # le nom ne passe jamais dans le script
    with pytest.raises(VmloomError):
        run(s.snapshot_delete("web", "v*", confirm="web"))                        # pas de caractère générique


# ---- Proxmox --------------------------------------------------------------------------------------------------
def test_proxmox_rollback_and_delete_routes():
    class P(FakePVE):
        async def run(self, cmd):
            method, path = cmd.args[0], cmd.args[1]
            if "/snapshot/" in path:
                self.calls.append(cmd)
                vmid = int(path.split("/qemu/")[1].split("/")[0])
                if method == "DELETE":
                    self.snaps[vmid].remove(path.rsplit("/", 1)[1])
                return Result(json.dumps({"data": "UPID:pve:0002:task"}))
            return await super().run(cmd)
    f = P(); f.snaps[101] = ["current", "base", "v2"]
    s = pve_svc(f, "full")
    r = run(s.snapshot_delete("db", "v2", confirm="db"))
    assert r["status"] == "verified"
    run(s.snapshot_restore("db", "base", confirm="db"))
    sent = [(c.args[0], c.args[1]) for c in f.calls if c.mutating]
    assert ("DELETE", "/nodes/pve/qemu/101/snapshot/v2") in sent
    assert ("POST", "/nodes/pve/qemu/101/snapshot/base/rollback") in sent


def test_proxmox_route_allowlist_stays_tight():
    p = ProxmoxProvider(FakePVE(), {"url": "https://pve.lan:8006", "token_id": "a@b!c"})
    ok = [("DELETE", "/nodes/pve/qemu/101/snapshot/v2"), ("POST", "/nodes/pve/qemu/101/snapshot/v2/rollback")]
    bad = [("DELETE", "/nodes/pve/qemu/101/snapshot"), ("DELETE", "/nodes/pve/qemu/101/config"),
           ("DELETE", "/nodes/pve/qemu/101/snapshot/v2/rollback"), ("POST", "/nodes/pve/qemu/101/snapshot/v2"),
           ("DELETE", "/nodes/pve/qemu/101/snapshot/../config"), ("PUT", "/nodes/pve/qemu/101/snapshot/v2"),
           ("DELETE", "/nodes/pve/qemu/101/snapshot/-rf")]
    for method, path in bad:
        with pytest.raises(ExecError):
            run(p._handle(Command(p.bin, (method, path, "{}"))))
    for method, path in ok:                                  # autorisée par la liste blanche : l'échec ne peut venir que du réseau
        with pytest.raises(ExecError) as e:
            run(p._handle(Command(p.bin, (method, path, "{}"), timeout=0.2)))
        assert "route not allowed" not in str(e.value)


def test_proxmox_snapshot_name_rules():
    for bad in ("1abc", "with space", "a.b", "x" * 50):
        with pytest.raises(VmloomError):
            run(ProxmoxProvider(FakePVE(), {"url": "https://pve.lan:8006", "token_id": "a@b!c"}).snapshot_delete("db", bad))


# ---- VMware ---------------------------------------------------------------------------------------------------
def test_vmware_restore_delete_commands(world):
    fake, _, root, _ = world
    orig = fake.run

    async def run_(cmd):
        if cmd.bin == "vmrun" and cmd.args[2] == "listSnapshots":
            fake.calls.append(cmd)
            return Result("Total snapshots: 2\nbase\nv2")
        return await orig(cmd)
    fake.run = run_
    s = vmw_svc(world, "full")
    r = run(s.snapshot_restore("off", "base", confirm="off"))
    assert r["status"] == "completed_unverified"                         # vmrun ne donne pas le snapshot courant
    cmds = [c for c in fake.mutating]
    assert any("revertToSnapshot" in c and c.endswith("base") for c in cmds)
    d = run(s.snapshot_delete("off", "v2", dry_run=True))
    assert d["status"] == "planned" and "deleteSnapshot" in d["would_run"][0]
    with pytest.raises(VmloomError):
        run(s.snapshot_restore("web-1", "base", confirm="web-1"))            # VM en marche : refusé
