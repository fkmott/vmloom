"""Régressions tirées de rapports RÉELS (VMware Workstation, Windows 11) envoyés par l'utilisatrice."""
import asyncio, io, json
from rich.console import Console

from conftest import FakeExecutor
from test_vmware import VMX, make_vm
from vmloom.executor import Command, Result
from vmloom.providers.vmware import VMwareProvider, parse_running
from vmloom.validate import run_validation

# sorties exactes enregistrées sur le terrain (chemins anonymisés par le kit)
REAL_LIST_3 = ("Total running VMs: 3\nC:\\Users\\<user>\\Documents\\Virtual Machines\\vm-8\\vm-8.vmx\n"
               "C:\\Users\\<user>\\Documents\\Virtual Machines\\Debian\\Debian.vmx\n"
               "C:\\Users\\<user>\\Documents\\Virtual Machines\\vm-12\\vm-12.vmx")
REAL_LIST_0 = "Total running VMs: 0"
REAL_SNAPS_0 = "Total snapshots: 0"


def run(c):
    return asyncio.run(c)


def test_real_vmrun_list_output_is_parsed():
    assert len(parse_running(REAL_LIST_3)) == 3 and parse_running(REAL_LIST_0) == set()


class Replay(FakeExecutor):
    def __init__(self, running=(), snaps=REAL_SNAPS_0):
        super().__init__(vmware_running=running)
        self.snaps = snaps

    async def run(self, cmd):
        if cmd.bin == "vmrun" and cmd.args[2] == "listSnapshots":
            self.calls.append(cmd)
            return Result(self.snaps)
        return await super().run(cmd)


def provider(tmp_path, ex):
    return VMwareProvider(ex, {"vmrun": "vmrun", "vm_dirs": [str(tmp_path / "VMs")]})


def test_zero_snapshots_is_really_zero(tmp_path):
    make_vm(tmp_path / "VMs", "web", "web")
    p = provider(tmp_path, Replay())
    assert run(p.snapshot_list("web")) == []                       # avant : 1 « ligne » (l'en-tête)
    p = provider(tmp_path, Replay(snaps="Total snapshots: 2\nbase\nafter-update"))
    assert run(p.snapshot_list("web")) == ["base", "after-update"]


def test_catalog_is_read_once_per_burst_not_per_call(tmp_path):
    for n in ("a", "b", "c", "d", "e"):
        make_vm(tmp_path / "VMs", n, n)
    ex = Replay()
    p = provider(tmp_path, ex)

    async def burst():
        await p.list_vms()
        for n in ("a", "b", "c", "d", "e"):
            await p.exists(n)
            await p.info(n)
        await p.snapshot_list("a")
    run(burst())
    lists = [c for c in ex.calls if c.args[2] == "list"]
    assert len(lists) == 1                                         # avant : 15 à 17 appels identiques


def test_cache_is_dropped_after_a_mutation(tmp_path):
    make_vm(tmp_path / "VMs", "web", "web")
    ex = Replay()
    p = provider(tmp_path, ex)

    async def seq():
        await p.exists("web")
        await p.start("web")                                       # modifie l'état
        await p.exists("web")
    run(seq())
    assert len([c for c in ex.calls if c.args[2] == "list"]) >= 2


def test_vmx_sample_keeps_technical_keys_only(tmp_path):
    vmx = make_vm(tmp_path / "VMs", "web", "Secret Project")
    vmx.write_text(vmx.read_text(encoding="utf-8") + '''uuid.bios = "56 4d aa bb cc dd ee ff"
ethernet0.address = "00:0C:29:AA:BB:CC"
sharedFolder0.hostPath = "C:\\\\Users\\\\Olivia\\\\Secrets"
nvram = "web.nvram"
''', encoding="utf-8")
    text = provider(tmp_path, Replay()).vmx_sample(str(vmx))
    assert 'guestOS = "ubuntu-64"' in text and 'memsize = "2048"' in text and "ethernet0.connectionType" in text
    assert "<name>" in text and "<file>.vmdk" in text
    for forbidden in ("Secret Project", "uuid.bios", "00:0C:29", "Olivia", "hostPath", "nvram", "disk.vmdk"):
        assert forbidden not in text, forbidden


def test_folder_named_differently_from_display_name_is_masked_in_reports(tmp_path):
    root = tmp_path / "Virtual Machines"
    web = make_vm(root, "Zebra-lab", "Project Phoenix")           # dossier ≠ nom affiché (cas réel : « Debian »)
    make_vm(root, "other", "other")
    ex = Replay(running=[str(web)])
    provs = {"virtualbox": {"enabled": False}, "libvirt": {"enabled": False},
             "vmware": {"enabled": True, "vmrun": "vmrun", "vm_dirs": [str(root)]}}

    async def nosleep(_):
        return None
    code = run_validation(tmp_path / "out", "en", console=Console(file=io.StringIO(), width=160), executor=ex,
                          providers_cfg=provs, interactive=False, sleep=nosleep, wait_scale=0)
    sent_dir = next((tmp_path / "out").glob("valider-*")) / "a-envoyer"
    sent = "".join(p.read_text(encoding="utf-8") for p in sent_dir.iterdir())
    for secret in ("Zebra-lab", "Project Phoenix"):
        assert secret not in sent, secret
    assert "(file: .vmx sample)" in sent and "guestOS" in sent    # l'échantillon .vmx est bien enregistré
