"""Catalogue de collecte : TOUTES les commandes que le kit lance, en un seul endroit.

Règles de sécurité (vérifiées par des tests) :
- uniquement des commandes de LECTURE (aucun verbe qui modifie : start, stop, snapshot take, ...) ;
- uniquement des outils d'éditeurs (VBoxManage, vmrun, virsh) et les outils de base de l'OS : aucun programme non signé ;
- chaque commande du catalogue correspond à une commande que les providers lancent vraiment (test de non-dérive).
"""
from __future__ import annotations
import os, re
from dataclasses import dataclass
from pathlib import PurePath

from ..executor import Command

SCHEMA = 1
MAX_VMS = 50                       # plafond par hyperviseur (volume, vie privée)

# Verbes qui modifieraient quelque chose : interdits dans le catalogue (test)
FORBIDDEN_VERBS = {
    "startvm", "controlvm", "modifyvm", "unregistervm", "registervm", "createvm", "clonevm", "export", "import",
    "start", "stop", "suspend", "pause", "unpause", "reset", "snapshot-create-as", "snapshot-revert", "snapshot-delete",
    "destroy", "shutdown", "undefine", "define", "managedsave", "revertToSnapshot", "deleteSnapshot", "delete",
    "runProgramInGuest", "copyFileFromHostToGuest", "writeVariable", "clone",
}


@dataclass(frozen=True)
class Probe:
    id: str
    hypervisor: str                 # virtualbox | vmware | libvirt | hyperv | host | scenario
    kind: str                       # cmd | find_vmx | vmx_text | host | ps (PowerShell en lecture seule) | scn (étape de scénario)
    tool: str | None = None         # vboxmanage | vmrun | virsh
    args: tuple[str, ...] = ()      # « {vm} » = la référence de la VM
    per: str | None = None          # id du probe dont la sortie liste les VM
    refs: str | None = None         # extracteur de références : vbox_uuid | lines
    desc: str = ""
    script: str = ""                # kind="ps" : corps PowerShell (cmdlets Get-* seulement, vérifié par un test)
    context: bool = False           # True : donnée collectée pour les versions futures, aucun provider ne la lit encore


PROBES: tuple[Probe, ...] = (
    Probe("host.info", "host", "host", desc="OS, architecture, mémoire, virtualisation, espace disque"),
    # VirtualBox ------------------------------------------------------------------------------------------------
    Probe("vbox.version", "virtualbox", "cmd", "vboxmanage", ("--version",), desc="version"),
    Probe("vbox.list_vms", "virtualbox", "cmd", "vboxmanage", ("list", "vms"), desc="VM enregistrées"),
    Probe("vbox.list_running", "virtualbox", "cmd", "vboxmanage", ("list", "runningvms"), desc="VM en marche"),
    Probe("vbox.extpacks", "virtualbox", "cmd", "vboxmanage", ("list", "extpacks"), desc="Extension Packs"),
    Probe("vbox.showvminfo", "virtualbox", "cmd", "vboxmanage", ("showvminfo", "{vm}", "--machinereadable"),
          per="vbox.list_vms", refs="vbox_uuid", desc="détails de chaque VM"),
    Probe("vbox.snapshot_list", "virtualbox", "cmd", "vboxmanage", ("snapshot", "{vm}", "list"),
          per="vbox.list_vms", refs="vbox_uuid", desc="snapshots de chaque VM"),
    Probe("vbox.guest_ips", "virtualbox", "cmd", "vboxmanage",
          ("guestproperty", "enumerate", "{vm}", "--patterns", "/VirtualBox/GuestInfo/Net/*/V4/IP"),
          per="vbox.list_vms", refs="vbox_uuid", desc="adresses IP annoncées par les additions invité"),
    # ---- Sondes ÉTENDUES (a6 build 3) : lecture seule, données de contexte pour a7 -> 1.0 (aucun provider ne les lit encore) ----
    Probe("vbox.list_hostinfo", "virtualbox", "cmd", "vboxmanage", ("list", "hostinfo"), desc="CPU / mémoire de l'hôte vus par VirtualBox", context=True),
    Probe("vbox.list_systemproperties", "virtualbox", "cmd", "vboxmanage", ("list", "systemproperties"), desc="limites et dossiers par défaut", context=True),
    Probe("vbox.list_hostonlyifs", "virtualbox", "cmd", "vboxmanage", ("list", "hostonlyifs"), desc="réseaux host-only", context=True),
    Probe("vbox.list_bridgedifs", "virtualbox", "cmd", "vboxmanage", ("list", "bridgedifs"), desc="cartes réseau pontables", context=True),
    Probe("vbox.list_natnets", "virtualbox", "cmd", "vboxmanage", ("list", "natnets"), desc="réseaux NAT", context=True),
    Probe("vbox.list_dhcpservers", "virtualbox", "cmd", "vboxmanage", ("list", "dhcpservers"), desc="serveurs DHCP", context=True),
    Probe("vbox.list_intnets", "virtualbox", "cmd", "vboxmanage", ("list", "intnets"), desc="réseaux internes", context=True),
    Probe("vbox.list_hdds", "virtualbox", "cmd", "vboxmanage", ("list", "hdds"), desc="disques virtuels connus", context=True),
    Probe("vbox.list_dvds", "virtualbox", "cmd", "vboxmanage", ("list", "dvds"), desc="images ISO connues", context=True),
    Probe("vbox.snapshot_details", "virtualbox", "cmd", "vboxmanage", ("snapshot", "{vm}", "list", "--details"),
          per="vbox.list_vms", refs="vbox_uuid", desc="arbre de snapshots détaillé", context=True),
    Probe("vbox.guest_os", "virtualbox", "cmd", "vboxmanage", ("guestproperty", "enumerate", "{vm}", "--patterns", "/VirtualBox/GuestInfo/OS/*"),
          per="vbox.list_vms", refs="vbox_uuid", desc="système invité annoncé par les additions", context=True),
    # VMware ----------------------------------------------------------------------------------------------------
    Probe("vmware.list", "vmware", "cmd", "vmrun", ("list",), desc="VM en marche"),
    Probe("vmware.find_vmx", "vmware", "find_vmx", desc="fichiers .vmx dans les dossiers de VM habituels"),
    Probe("vmware.vmx_text", "vmware", "vmx_text", per="vmware.find_vmx", refs="lines",
          desc="clés techniques du .vmx (liste blanche) + présence de .vmss"),
    Probe("vmware.list_snapshots", "vmware", "cmd", "vmrun", ("listSnapshots", "{vm}"),
          per="vmware.find_vmx", refs="lines", desc="snapshots de chaque VM"),
    Probe("vmware.guest_ip", "vmware", "cmd", "vmrun", ("getGuestIPAddress", "{vm}"),
          per="vmware.find_vmx", refs="lines", desc="adresse IP (échoue si la VM est arrêtée : l'échec est lui aussi enregistré)"),
    Probe("vmware.version", "vmware", "cmd", "vmrun", (), desc="version de vmrun (affichée par l'aide)", context=True),
    Probe("vmware.check_tools", "vmware", "cmd", "vmrun", ("checkToolsState", "{vm}"), per="vmware.find_vmx", refs="lines",
          desc="état des VMware Tools (échoue si la VM est arrêtée : l'échec est lui aussi enregistré)", context=True),
    # libvirt / QEMU --------------------------------------------------------------------------------------------
    Probe("libvirt.version", "libvirt", "cmd", "virsh", ("version",), desc="versions libvirt / QEMU"),
    Probe("libvirt.list", "libvirt", "cmd", "virsh", ("list", "--all", "--name"), desc="domaines"),
    Probe("libvirt.dominfo", "libvirt", "cmd", "virsh", ("dominfo", "{vm}"), per="libvirt.list", refs="lines",
          desc="état et ressources"),
    Probe("libvirt.domstate", "libvirt", "cmd", "virsh", ("domstate", "{vm}"), per="libvirt.list", refs="lines"),
    Probe("libvirt.dumpxml", "libvirt", "cmd", "virsh", ("dumpxml", "{vm}"), per="libvirt.list", refs="lines",
          desc="définition complète"),
    Probe("libvirt.snapshot_list", "libvirt", "cmd", "virsh", ("snapshot-list", "{vm}", "--name"),
          per="libvirt.list", refs="lines"),
    Probe("libvirt.snapshot_current", "libvirt", "cmd", "virsh", ("snapshot-current", "{vm}", "--name"),
          per="libvirt.list", refs="lines"),
    Probe("libvirt.domifaddr", "libvirt", "cmd", "virsh", ("domifaddr", "{vm}"), per="libvirt.list", refs="lines"),
    Probe("libvirt.domifaddr_agent", "libvirt", "cmd", "virsh", ("domifaddr", "{vm}", "--source", "agent"),
          per="libvirt.list", refs="lines"),
    Probe("libvirt.uri", "libvirt", "cmd", "virsh", ("uri",), desc="URI de connexion", context=True),
    Probe("libvirt.nodeinfo", "libvirt", "cmd", "virsh", ("nodeinfo",), desc="CPU / mémoire de l'hôte", context=True),
    Probe("libvirt.capabilities", "libvirt", "cmd", "virsh", ("capabilities",), desc="capacités de l'hôte (XML)", context=True),
    Probe("libvirt.domcapabilities", "libvirt", "cmd", "virsh", ("domcapabilities",), desc="machines / firmware disponibles (XML)", context=True),
    Probe("libvirt.list_all", "libvirt", "cmd", "virsh", ("list", "--all"), desc="domaines avec leur état (tableau)", context=True),
    Probe("libvirt.net_list", "libvirt", "cmd", "virsh", ("net-list", "--all", "--name"), desc="réseaux virtuels", context=True),
    Probe("libvirt.net_dumpxml", "libvirt", "cmd", "virsh", ("net-dumpxml", "{vm}"), per="libvirt.net_list", refs="lines",
          desc="définition de chaque réseau", context=True),
    Probe("libvirt.pool_list", "libvirt", "cmd", "virsh", ("pool-list", "--all", "--name"), desc="pools de stockage", context=True),
    Probe("libvirt.pool_dumpxml", "libvirt", "cmd", "virsh", ("pool-dumpxml", "{vm}"), per="libvirt.pool_list", refs="lines",
          desc="définition de chaque pool", context=True),
    Probe("libvirt.domblklist", "libvirt", "cmd", "virsh", ("domblklist", "{vm}"), per="libvirt.list", refs="lines",
          desc="disques de chaque domaine", context=True),
    Probe("libvirt.domiflist", "libvirt", "cmd", "virsh", ("domiflist", "{vm}"), per="libvirt.list", refs="lines",
          desc="interfaces de chaque domaine", context=True),
    Probe("libvirt.snapshot_tree", "libvirt", "cmd", "virsh", ("snapshot-list", "{vm}", "--tree"), per="libvirt.list", refs="lines",
          desc="arbre de snapshots", context=True),
    # Hyper-V (Windows, PowerShell, cmdlets Get-* seulement) -----------------------------------------------------
    Probe("hyperv.vm_list", "hyperv", "ps", desc="VM Hyper-V", context=True,
          script="Get-VM | Select-Object Name,Id,State,Generation,ProcessorCount,MemoryStartup,Path | ConvertTo-Json -Compress"),
    Probe("hyperv.snapshots", "hyperv", "ps", desc="checkpoints", context=True,
          script="Get-VM | Get-VMSnapshot | Select-Object VMName,Name,Id,ParentSnapshotName,CreationTime,SnapshotType | ConvertTo-Json -Compress"),
    Probe("hyperv.adapters", "hyperv", "ps", desc="cartes réseau des VM", context=True,
          script="Get-VM | Get-VMNetworkAdapter | Select-Object VMName,Name,SwitchName,MacAddress,IPAddresses | ConvertTo-Json -Compress"),
    Probe("hyperv.switches", "hyperv", "ps", desc="commutateurs virtuels", context=True,
          script="Get-VMSwitch | Select-Object Name,SwitchType,NetAdapterInterfaceDescription | ConvertTo-Json -Compress"),
    Probe("hyperv.host", "hyperv", "ps", desc="ressources de l'hôte Hyper-V", context=True,
          script="Get-VMHost | Select-Object LogicalProcessorCount,MemoryCapacity,VirtualMachinePath,EnableEnhancedSessionMode | ConvertTo-Json -Compress"),
    # Scénario (scripts scenario.* seulement, jamais dans collect.*) ------------------------------------------------
    Probe("scn.step", "scenario", "scn", desc="étape du scénario sur la VM jetable créée par le kit"),
)
BY_ID = {p.id: p for p in PROBES}
HYPERVISORS = ("virtualbox", "vmware", "libvirt", "hyperv")

# Où chercher chaque outil (en plus du PATH). %VAR% / $VAR : développés par chaque collecteur.
TOOLS = {
    "vboxmanage": {"env": "VBOXMANAGE", "names": ("VBoxManage", "VBoxManage.exe"), "hypervisor": "virtualbox",
                   "windows": (r"%ProgramFiles%\Oracle\VirtualBox\VBoxManage.exe",),
                   "linux": ("/usr/bin/VBoxManage", "/usr/local/bin/VBoxManage"),
                   "macos": ("/usr/local/bin/VBoxManage", "/Applications/VirtualBox.app/Contents/MacOS/VBoxManage")},
    "vmrun": {"env": "VMRUN", "names": ("vmrun", "vmrun.exe"), "hypervisor": "vmware",
              "windows": (r"%ProgramFiles(x86)%\VMware\VMware Workstation\vmrun.exe",
                          r"%ProgramFiles%\VMware\VMware Workstation\vmrun.exe",
                          r"%ProgramFiles(x86)%\VMware\VMware Player\vmrun.exe"),
              "linux": ("/usr/bin/vmrun",),
              "macos": ("/Applications/VMware Fusion.app/Contents/Public/vmrun",)},
    "virsh": {"env": "VIRSH", "names": ("virsh",), "hypervisor": "libvirt",
              "windows": (), "linux": ("/usr/bin/virsh",), "macos": ("/opt/homebrew/bin/virsh", "/usr/local/bin/virsh")},
}
# Dossiers de VM VMware à parcourir (même liste que le provider ; $VMLOOM_VM_DIRS en ajoute)
VMWARE_DIRS = {"windows": (r"%USERPROFILE%\Documents\Virtual Machines",),
               "linux": ("$HOME/vmware", "$HOME/Virtual Machines"),
               "macos": ("$HOME/Virtual Machines.localized", "$HOME/Documents/Virtual Machines.localized")}
DEFAULT_LIBVIRT_URI = "qemu:///system"

# Clés du .vmx conservées (liste blanche, même règle que VMwareProvider._KEEP) ; ERE POSIX, insensible à la casse
VMX_KEEP_ERE = (r"^(guestos|memsize|numvcpus|virtualhw\.version|firmware|displayname|"
                r"ethernet[0-9]+\.(present|connectiontype|virtualdev|addresstype)|"
                r"(scsi|sata|ide|nvme)[0-9]+(:[0-9]+)?\.(present|devicetype|virtualdev|filename)|"
                r"tools\.[a-z0-9_]+|vhv\.enable|mks\.enable3d)[[:space:]]*=")
# Préfixes équivalents pour cmd.exe (findstr /b) : un peu plus large, sans importance (le brut reste privé)
VMX_KEEP_PREFIXES = ("guestOS", "memsize", "numvcpus", "virtualhw.version", "firmware", "displayName", "ethernet",
                     "scsi", "sata", "ide", "nvme", "tools.", "vhv.enable", "mks.enable3d")


def current_os() -> str:
    import sys
    return "windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux")


def probes_for(hypervisors) -> list[Probe]:
    want = (set(hypervisors) & set(HYPERVISORS)) | {"host"}
    return [p for p in PROBES if p.hypervisor in want]


# ---- extracteurs de références (identiques dans les scripts : sed / regex / for /f) ----------------------------------
_VBOX_LINE = re.compile(r'^".*"\s+\{([^}]+)\}\s*$', re.M)


def extract_refs(kind: str, text: str) -> list[str]:
    text = text.replace("\r\n", "\n")
    if kind == "vbox_uuid":
        return _VBOX_LINE.findall(text)[:MAX_VMS]
    if kind == "vmrun_list":
        return [l.strip() for l in text.splitlines() if l.strip() and not l.lower().startswith("total running vms")][:MAX_VMS]
    return [l.strip() for l in text.splitlines() if l.strip()][:MAX_VMS]


# ---- reconnaître une commande des providers -------------------------------------------------------------------------
def _tool_of(cmd: Command) -> str | None:
    base = PurePath(cmd.bin.replace("\\", "/")).name.lower()
    base = base[:-4] if base.endswith(".exe") else base
    return base if base in TOOLS else None


def _strip_prefix(tool: str, args: tuple[str, ...]) -> tuple[tuple[str, ...], str | None]:
    """Retire « -T ws » (vmrun) ou « -c URI » (virsh) ; renvoie (args restants, URI libvirt)."""
    if tool == "vmrun" and len(args) >= 2 and args[0] == "-T":
        return args[2:], None
    if tool == "virsh" and len(args) >= 2 and args[0] == "-c":
        return args[2:], args[1]
    return args, None


def identify(cmd: Command) -> tuple[Probe, str | None] | None:
    """Commande d'un provider -> (probe du catalogue, référence de VM) ; None si ce n'est pas dans le catalogue."""
    tool = _tool_of(cmd)
    if tool is None:
        return None
    args, _uri = _strip_prefix(tool, tuple(cmd.args))
    for p in PROBES:
        if p.kind != "cmd" or p.tool != tool or len(p.args) != len(args):
            continue
        ref, ok = None, True
        for pat, got in zip(p.args, args):
            if pat == "{vm}":
                ref = got
            elif pat != got:
                ok = False
                break
        if ok:
            return p, ref
    return None


def expand(probe: Probe, vm: str | None) -> tuple[str, ...]:
    return tuple(vm if a == "{vm}" else a for a in probe.args)


# ---- Libelles FRANCAIS (ASCII pur : les scripts sont ecrits en ASCII) pour l'affichage de l'avancement ----------------------
# Pas de guillemet double, de $, de \ , de backtick ni de % dans ces textes (ils sont inseres dans sh, PowerShell et .bat).
LABELS_FR = {
    "host.info": "informations sur la machine", "vbox.version": "version de VirtualBox", "vbox.list_vms": "liste des VM VirtualBox",
    "vbox.list_running": "VM VirtualBox en marche", "vbox.extpacks": "packs d'extension", "vbox.showvminfo": "details de la VM",
    "vbox.snapshot_list": "snapshots de la VM", "vbox.guest_ips": "adresses IP de la VM", "vbox.list_hostinfo": "infos de l'hote VirtualBox",
    "vbox.list_systemproperties": "proprietes systeme VirtualBox", "vbox.list_hostonlyifs": "reseaux host-only",
    "vbox.list_bridgedifs": "interfaces pont (bridged)", "vbox.list_natnets": "reseaux NAT", "vbox.list_dhcpservers": "serveurs DHCP",
    "vbox.list_intnets": "reseaux internes", "vbox.list_hdds": "disques virtuels", "vbox.list_dvds": "images ISO / DVD",
    "vbox.snapshot_details": "arbre des snapshots", "vbox.guest_os": "systeme de la VM invitee",
    "vmware.list": "VM VMware en marche", "vmware.find_vmx": "recherche des fichiers .vmx", "vmware.vmx_text": "lecture d'un fichier .vmx",
    "vmware.list_snapshots": "snapshots VMware", "vmware.guest_ip": "adresse IP de la VM invitee", "vmware.version": "version de vmrun",
    "vmware.check_tools": "etat des VMware Tools",
    "libvirt.version": "version de virsh", "libvirt.list": "liste des domaines libvirt", "libvirt.dominfo": "infos du domaine",
    "libvirt.domstate": "etat du domaine", "libvirt.dumpxml": "definition XML du domaine", "libvirt.snapshot_list": "snapshots du domaine",
    "libvirt.snapshot_current": "snapshot courant", "libvirt.domifaddr": "adresse IP (bail DHCP)", "libvirt.domifaddr_agent": "adresse IP (agent invite)",
    "libvirt.uri": "URI de connexion libvirt", "libvirt.nodeinfo": "infos du noeud", "libvirt.capabilities": "capacites de l'hote",
    "libvirt.domcapabilities": "capacites des domaines", "libvirt.list_all": "tous les domaines (eteints compris)", "libvirt.net_list": "reseaux libvirt",
    "libvirt.net_dumpxml": "definition XML du reseau", "libvirt.pool_list": "pools de stockage", "libvirt.pool_dumpxml": "definition XML du pool",
    "libvirt.domblklist": "disques du domaine", "libvirt.domiflist": "interfaces du domaine", "libvirt.snapshot_tree": "arbre des snapshots du domaine",
    "hyperv.vm_list": "liste des VM Hyper-V", "hyperv.snapshots": "points de controle Hyper-V", "hyperv.adapters": "cartes reseau des VM",
    "hyperv.switches": "commutateurs virtuels", "hyperv.host": "infos de l'hote Hyper-V",
}
HYP_NAMES = {"virtualbox": "VirtualBox", "vmware": "VMware", "libvirt": "libvirt/KVM", "hyperv": "Hyper-V"}
SCN_LABELS_FR = {
    "create": "creation de la VM jetable", "configure": "configuration minimale", "start": "demarrage", "pause": "mise en pause",
    "resume": "reprise", "unpause": "reprise", "suspend": "suspension / sauvegarde de l'etat", "snapshot_live": "snapshot a chaud",
    "savestate": "sauvegarde de l'etat", "start_from_saved": "redemarrage depuis l'etat sauvegarde", "poweroff": "extinction",
    "stop": "arret", "snapshot_off": "snapshot a froid", "snapshot_restore": "restauration du snapshot", "snapshot_delete": "suppression du snapshot",
    "managedsave": "sauvegarde de l'etat", "destroy": "arret brutal", "snapshot_revert": "retour au snapshot", "destroy_again": "arret brutal",
    "checkpoint": "point de controle a chaud", "save": "sauvegarde de l'etat", "turnoff": "extinction", "checkpoint_restore": "restauration du point de controle",
    "checkpoint_delete": "suppression du point de controle",
    "cleanup_poweroff": "nettoyage : extinction", "cleanup_unregister": "nettoyage : suppression de la VM jetable",
    "cleanup_stop": "nettoyage : arret", "cleanup_delete": "nettoyage : suppression de la VM jetable",
    "cleanup_destroy": "nettoyage : arret", "cleanup_undefine": "nettoyage : suppression de la VM jetable",
    "cleanup_turnoff": "nettoyage : extinction", "cleanup_remove": "nettoyage : suppression de la VM jetable",
}
STATE_FR = {"poweroff": "eteinte", "running": "en marche", "paused": "en pause", "saved": "sauvegardee", "revert": "restauree"}

# pas d'apostrophe dans les libelles (inseres dans des chaines sh / PowerShell / .bat) : "l'etat" -> "l etat"
LABELS_FR = {k: v.replace("'", " ") for k, v in LABELS_FR.items()}
SCN_LABELS_FR = {k: v.replace("'", " ") for k, v in SCN_LABELS_FR.items()}
