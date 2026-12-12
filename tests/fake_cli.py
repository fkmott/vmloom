"""Faux VBoxManage / vmrun / virsh en ligne de commande, pour tester les VRAIS collecteurs (script sh, collecteur Python).
Usage : python fake_cli.py {vbox|vmrun|virsh} ARGS...   (les scripts `VBoxManage`, `vmrun`, `virsh` du test l'appellent)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import INFO, VM_LIST                      # noqa: E402
from test_libvirt import XML, dominfo                   # noqa: E402

LOG = os.environ.get("FAKE_CLI_LOG")
STATE = os.environ.get("FAKE_STATE")          # fichier JSON : états des VM jetables du scénario (vmloom-scn-*)
SCN = "vmloom-scn-"


def load():
    if STATE and os.path.exists(STATE):
        import json
        return json.load(open(STATE))
    return {"vbox": {}, "vmw": {}, "lv": {}}


def save(st):
    import json
    json.dump(st, open(STATE, "w"))


def bad(msg):
    out("", 1, msg + "\n")


def out(text="", rc=0, err=""):
    sys.stdout.write(text if text.endswith("\n") or not text else text + "\n")
    sys.stderr.write(err)
    sys.exit(rc)


def scn_vbox(a, st):
    v = st["vbox"]
    byuuid = {x["uuid"]: n for n, x in v.items()}
    if a[0] == "createvm":
        name = a[a.index("--name") + 1]
        if name in v or os.environ.get("FAKE_FAIL_CREATE"):
            bad(f"VBoxManage: error: Machine settings file '{name}.vbox' already exists")
        v[name] = {"uuid": "dddddddd-%04x-2222-3333-444444444444" % (len(v) + 1), "state": "poweroff", "snaps": []}
        save(st)
        out(f"Virtual machine '{name}' is created and registered.\nUUID: {v[name]['uuid']}")
    name = byuuid.get(a[1], a[1]) if len(a) > 1 else None
    if a[0] == "list" and a[1] == "vms":
        out(VM_LIST + "".join(f'"{n}" {{{x["uuid"]}}}\n' for n, x in v.items()))
    if a[0] == "list" and a[1] == "runningvms":
        out('"debian-a" {22222222-bbbb}\n' + "".join(f'"{n}" {{{x["uuid"]}}}\n' for n, x in v.items() if x["state"] in ("running", "paused")))
    if name not in v:
        return False
    x = v[name]
    def need(*states):
        if x["state"] not in states:
            bad(f"VBoxManage: error: Invalid machine state: {x['state']}")
    if a[0] == "modifyvm":
        need("poweroff")
        out("")
    if a[0] == "startvm":
        need("poweroff", "saved"); x["state"] = "running"; save(st); out(f'Waiting for VM "{name}" to power on...\nVM "{name}" has been successfully started.')
    if a[0] == "controlvm":
        verb = a[2]
        if os.environ.get("FAKE_FAIL_VERB") == verb:
            bad("VBoxManage: error: injected failure")
        if verb == "pause":
            need("running"); x["state"] = "paused"
        elif verb == "resume":
            need("paused"); x["state"] = "running"
        elif verb == "savestate":
            need("running", "paused"); x["state"] = "saved"
        elif verb == "poweroff":
            need("running", "paused"); x["state"] = "poweroff"
        else:
            bad("unsupported controlvm " + verb)
        save(st); out("0%...10%...100%")
    if a[0] == "showvminfo":
        text = (f'name="{name}"\nUUID="{x["uuid"]}"\nVMState="{x["state"]}"\nostype="Other"\nmemory=32\ncpus=1\nnic1="none"\n')
        for i, sn in enumerate(x["snaps"]):
            text += f'SnapshotName{"" if i == 0 else "-%d" % i}="{sn}"\nSnapshotUUID{"" if i == 0 else "-%d" % i}="99999999-0000-0000-0000-00000000000{i}"\n'
        if x["snaps"]:
            text += f'CurrentSnapshotName="{x["snaps"][-1]}"\n'
        out(text)
    if a[0] == "snapshot":
        verb = a[2]
        if verb == "list":
            if not x["snaps"]:
                bad("This machine does not have any snapshots")
            out("\n".join(f"   Name: {n} (UUID: 99999999-0000-0000-0000-00000000000{i})" + (" *" if i == len(x["snaps"]) - 1 else "")
                         for i, n in enumerate(x["snaps"])))
        if verb == "take":
            x["snaps"].append(a[3]); x.setdefault("snapstate", {})[a[3]] = "saved" if x["state"] in ("running", "paused") else "poweroff"
            save(st); out("0%...100%\nSnapshot taken.")
        if verb == "restore":
            if a[3] not in x["snaps"]:
                bad("Could not find a snapshot")
            need("poweroff", "saved"); x["state"] = x.get("snapstate", {}).get(a[3], "poweroff"); save(st); out("Restoring snapshot")   # reel : snapshot pris VM allumee -> "saved"
        if verb == "delete":
            if a[3] not in x["snaps"]:
                bad("Could not find a snapshot")
            x["snaps"].remove(a[3]); save(st); out("0%...100%")
    if a[0] == "guestproperty":
        out("No properties found.")
    if a[0] == "unregistervm":
        need("poweroff", "saved"); del v[name]; save(st); out("0%...100%")
    return False


def vbox(a):
    if STATE:
        scn_vbox(a, load())
    ids = {u.strip("{}"): n for n, u in (l.rsplit(" ", 1) for l in VM_LIST.strip().splitlines())}
    ids = {u: n.strip('"') for u, n in ids.items()}
    if a == ["--version"]:
        out("7.2.22r170000")
    if a == ["list", "vms"]:
        out(VM_LIST)
    if a == ["list", "runningvms"]:
        out('"debian-a" {22222222-bbbb}')
    if a[:2] == ["list", "extpacks"]:
        out("Extension Packs: 0")
    if a[0] == "showvminfo":
        out(INFO[ids[a[1]]])
    if a[0] == "snapshot" and a[2] == "list":
        if ids[a[1]] == "prod-db":
            out("", 1, "This machine does not have any snapshots\n")
        out("   Name: base (UUID: 99999999-aaaa-bbbb-cccc-111111111111) *")
    if a[0] == "list" and a[1] in ("hostinfo", "systemproperties", "hostonlyifs", "bridgedifs", "natnets", "dhcpservers", "intnets",
                                   "hdds", "dvds"):
        out({"hostinfo": "Processor count: 8\nMemory size: 16000 MByte", "hostonlyifs": "Name: VirtualBox Host-Only Ethernet Adapter\nIPAddress: 192.168.56.1\nHardwareAddress: 0a:00:27:00:00:0c",
             "natnets": "NetworkName: NatNetwork"}.get(a[1], "") or f"({a[1]})")
    if a[0] == "snapshot" and a[2] == "list" and "--details" in a:
        out("   Name: base (UUID: 99999999-aaaa-bbbb-cccc-111111111111) *")
    if a[0] == "guestproperty":
        out("")
    out("", 2, "unknown fake command: " + " ".join(a))


def scn_vmware(a, st):
    v = st["vmw"]
    if a[0] == "list":
        r = os.environ.get("FAKE_VMX_RUNNING", "")
        out("Total running VMs: %d\n%s%s" % (1 + sum(1 for x in v.values() if x["state"] in ("running", "paused")), r + "\n",
                                          "".join(p + "\n" for p, x in v.items() if x["state"] in ("running", "paused"))))
    vmx = a[1] if len(a) > 1 else ""
    if SCN not in vmx:
        return
    if not os.path.exists(vmx):
        bad("Error: The virtual machine cannot be found")
    x = v.setdefault(vmx, {"state": "poweroff", "snaps": []})
    vmss = vmx[:-4] + ".vmss"
    def need(*states):
        if x["state"] not in states:
            bad("Error: The VMware Tools are not running in the virtual machine" if a[0] == "getGuestIPAddress" else "Error: Invalid operation for the current state")
    verb = a[0]
    if verb == "start":
        need("poweroff", "saved"); x["state"] = "running"
        if os.path.exists(vmss): os.remove(vmss)
    elif verb == "pause":
        need("running"); x["state"] = "paused"
    elif verb == "unpause":
        need("paused"); x["state"] = "running"
    elif verb == "suspend":
        need("running", "paused"); x["state"] = "saved"; open(vmss, "w").write("x")
    elif verb == "stop":
        need("running", "paused"); x["state"] = "poweroff"
    elif verb == "snapshot":
        x["snaps"].append(a[2])
    elif verb == "revertToSnapshot":
        x["state"] = "poweroff"
    elif verb == "deleteSnapshot":
        x["snaps"].remove(a[2])
    elif verb == "listSnapshots":
        save(st); out("Total snapshots: %d\n%s" % (len(x["snaps"]), "\n".join(x["snaps"])))
    elif verb == "getGuestIPAddress":
        need("running"); out("")
    elif verb == "deleteVM":
        need("poweroff"); del v[vmx]; save(st); out("")
    else:
        bad("unsupported " + verb)
    save(st); out("")


def vmrun(a):
    assert a[:2] == ["-T", "ws"], a
    a = a[2:]
    if STATE and a:
        scn_vmware(a, load())
    if not a:
        out("", 1, "vmrun version 17.5.0 build-22583795\nUsage: vmrun [AUTHENTICATION-FLAGS] COMMAND [PARAMETERS]")
    if a[0] == "checkToolsState":
        out("running")
    if a[0] == "list":
        r = os.environ["FAKE_VMX_RUNNING"]
        out(f"Total running VMs: 1\n{r}")
    if a[0] == "listSnapshots":
        out("Total snapshots: 1\nbase")
    if a[0] == "getGuestIPAddress":
        out("192.168.10.5")
    out("", 2, "unknown fake command: " + " ".join(a))


VIRSH = {"web": ("running", "no"), "db": ("shut off", "no"), "old": ("shut off", "yes")}


def scn_libvirt(a, st):
    v = st["lv"]
    verb = a[0]
    if verb == "define":
        import re as _re
        name = _re.search(r"<name>(.*?)</name>", open(a[1]).read()).group(1)
        v[name] = {"state": "shut off", "snaps": [], "saved": False}
        save(st); out(f"Domain '{name}' defined from {a[1]}")
    if verb == "list" and "--name" in a:
        out("\n".join(list(VIRSH) + list(v)) + "\n")
    name = a[1] if len(a) > 1 else None
    if name not in v:
        return
    x = v[name]
    def need(*states):
        if x["state"] not in states:
            bad(f"error: Requested operation is not valid: domain is {x['state']}")
    if verb == "start":
        need("shut off"); x["state"] = "running"; x["saved"] = False
    elif verb == "suspend":
        need("running"); x["state"] = "paused"
    elif verb == "resume":
        need("paused"); x["state"] = "running"
    elif verb == "managedsave":
        need("running", "paused"); x["state"] = "shut off"; x["saved"] = True
    elif verb == "destroy":
        need("running", "paused"); x["state"] = "shut off"
    elif verb == "snapshot-create-as":
        x["snaps"].append(a[2])
    elif verb == "snapshot-revert":
        x["state"] = "running" if a[2] == "scn-live" else "shut off"
    elif verb == "snapshot-delete":
        x["snaps"].remove(a[2])
    elif verb == "undefine":
        del v[name]; save(st); out(f"Domain '{name}' has been undefined")
    elif verb == "domstate":
        out(x["state"])
    elif verb == "dominfo":
        out(dominfo(name, x["state"], "yes" if x["saved"] else "no").replace("6695eb01-f6a4-8304-79aa-97f2502e193f", "6695eb01-9999-0000-0000-000000000001"))
    elif verb == "dumpxml":
        out(XML.replace("<name>web</name>", f"<name>{name}</name>"))
    elif verb == "snapshot-list":
        out("\n".join(x["snaps"]) + "\n")
    elif verb == "snapshot-current":
        if not x["snaps"]:
            bad("error: domain has no current snapshot")
        out(x["snaps"][-1])
    elif verb == "domifaddr":
        out("")
    else:
        bad("unsupported " + verb)
    save(st); out("")


def virsh(a):
    assert a[0] == "-c", a
    a = a[2:]
    if STATE:
        scn_libvirt(a, load())
    if a[0] == "version":
        out("Compiled against library: libvirt 10.0.0\nUsing library: libvirt 10.0.0\nRunning hypervisor: QEMU 8.2.0")
    if a[0] == "list" and "--name" not in a:
        out(" Id   Name   State\n--------------------\n 1    web    running\n")
    if a[0] == "list":
        out("\n".join(VIRSH) + "\n")
    if a[0] == "uri":
        out("qemu:///system")
    if a[0] == "nodeinfo":
        out("CPU model: x86_64\nCPU(s): 8\nMemory size: 16000000 KiB")
    if a[0] in ("capabilities", "domcapabilities"):
        out("<capabilities><host><uuid>aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb</uuid></host></capabilities>")
    if a[0] == "net-list":
        out("default\n")
    if a[0] == "net-dumpxml":
        out(f"<network><name>{a[1]}</name><bridge name='virbr0'/><ip address='192.168.122.1' netmask='255.255.255.0'/></network>")
    if a[0] == "pool-list":
        out("default\n")
    if a[0] == "pool-dumpxml":
        out(f"<pool type='dir'><name>{a[1]}</name><target><path>/var/lib/libvirt/images</path></target></pool>")
    name = a[1] if len(a) > 1 else None
    if name not in VIRSH:
        out("", 1, f"error: failed to get domain '{name}'")
    if a[0] == "domstate":
        out(VIRSH[name][0])
    if a[0] == "dominfo":                                 # un UUID distinct par domaine (comme un vrai libvirt)
        out(dominfo(name, *VIRSH[name]).replace("6695eb01-f6a4-8304-79aa-97f2502e193f",
                                                "6695eb01-0000-0000-0000-%012d" % (sorted(VIRSH).index(name) + 1)))
    if a[0] == "dumpxml":
        out(XML.replace("<name>web</name>", f"<name>{name}</name>"))
    if a[0] == "snapshot-list":
        out("base\n" if name == "web" else "\n")
    if a[0] == "snapshot-current":
        out("base" if name == "web" else "", 0 if name == "web" else 1, "" if name == "web" else "error: domain has no current snapshot\n")
    if a[0] in ("domblklist", "domiflist"):
        out(" Target   Source\n------------------\n vda      /var/lib/libvirt/images/%s.qcow2\n" % name)
    if a[0] == "domifaddr":
        out(" Name       MAC address          Protocol     Address\n-----------------------------------------------\n"
            " vnet0      52:54:00:aa:bb:cc    ipv4         192.168.122.50/24\n" if name == "web" else "")
    out("", 2, "unknown fake command: " + " ".join(a))


if __name__ == "__main__":
    tool, args = sys.argv[1], sys.argv[2:]
    if LOG:
        open(LOG, "a").write(tool + " " + " ".join(args) + "\n")
    {"vbox": vbox, "vmrun": vmrun, "virsh": virsh}[tool](args)
