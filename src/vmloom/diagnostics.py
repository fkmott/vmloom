"""Catalogue d'erreurs connues : un message brut d'hyperviseur -> code, explication, pistes.
Les motifs viennent de messages réels ; ils peuvent varier selon la version : ils guident, ils ne prouvent pas."""
from __future__ import annotations
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    code: str
    pattern: str
    title: tuple[str, str]              # (en, fr)
    why: tuple[str, str]
    fixes: tuple[tuple[str, ...], tuple[str, ...]]

    def text(self, lang: str, key: str):
        i = 1 if lang == "fr" else 0
        return {"title": self.title, "why": self.why, "fixes": self.fixes}[key][i]


def _i(code, pattern, title, why, fixes_en, fixes_fr):
    return Issue(code, pattern, title, why, (tuple(fixes_en), tuple(fixes_fr)))


CATALOG: list[Issue] = [
    _i("VML-E001", r"VERR_VMX_NO_VMX|VERR_VMX_MSR_ALL_VMX_DISABLED|VT-x is disabled|AMD-V is disabled|VERR_SVM_DISABLED|VERR_SVM_NO_SVM",
       ("CPU virtualization is disabled", "La virtualisation du processeur est désactivée"),
       ("The CPU feature (VT-x / AMD-V) is off in the BIOS/UEFI or unavailable.", "La fonction du processeur (VT-x / AMD-V) est coupée dans le BIOS/UEFI ou indisponible."),
       ["Enable Intel VT-x / AMD-V (SVM) in the BIOS/UEFI, then power-cycle the PC.", "If this is itself a VM, enable nested virtualization on the outer hypervisor."],
       ["Activez Intel VT-x / AMD-V (SVM) dans le BIOS/UEFI, puis éteignez complètement le PC.", "Si c'est déjà une VM, activez la virtualisation imbriquée sur l'hyperviseur extérieur."]),
    _i("VML-E002", r"VERR_NEM_VM_CREATE_FAILED|VERR_NEM_MISSING_KERNEL_API|Hyper-V|Windows Hypervisor Platform|NEM mode",
       ("Another hypervisor holds the CPU virtualization (Windows)", "Un autre hyperviseur occupe la virtualisation du processeur (Windows)"),
       ("Hyper-V, WSL2, Windows Sandbox or Memory integrity can conflict with VirtualBox/VMware.", "Hyper-V, WSL2, Windows Sandbox ou l'intégrité de la mémoire peuvent entrer en conflit avec VirtualBox/VMware."),
       ["Check 'Windows Hypervisor Platform' and 'Virtual Machine Platform' features.", "VirtualBox can run on top of Hyper-V (slower). To free the CPU: bcdedit /set hypervisorlaunchtype off (this also disables WSL2/Docker until re-enabled)."],
       ["Vérifiez les fonctionnalités « Plateforme d'hyperviseur Windows » et « Plateforme de machine virtuelle ».", "VirtualBox peut tourner au-dessus de Hyper-V (plus lent). Pour libérer le processeur : bcdedit /set hypervisorlaunchtype off (désactive aussi WSL2/Docker tant que ce n'est pas réactivé)."]),
    _i("VML-E003", r"VERR_VM_DRIVER_NOT_INSTALLED|Kernel driver not (installed|accessible)|vboxdrv|VERR_SUPDRV",
       ("The VirtualBox kernel driver is not loaded", "Le pilote noyau de VirtualBox n'est pas chargé"),
       ("VirtualBox needs its driver to run VMs (often missing after an OS/kernel update or with Secure Boot).", "VirtualBox a besoin de son pilote (souvent absent après une mise à jour du système/noyau ou avec Secure Boot)."),
       ["Windows: repair/reinstall VirtualBox, reboot.", "Linux: sudo modprobe vboxdrv (or rebuild: sudo /sbin/vboxconfig); with Secure Boot, sign the modules."],
       ["Windows : réparez/réinstallez VirtualBox, redémarrez.", "Linux : sudo modprobe vboxdrv (ou reconstruire : sudo /sbin/vboxconfig) ; avec Secure Boot, signez les modules."]),
    _i("VML-E004", r"already locked|is locked for a session|VBOX_E_INVALID_OBJECT_STATE|session is (already )?open",
       ("The VM is locked by another session", "La VM est verrouillée par une autre session"),
       ("The VM window, another tool or a crashed process still holds the VM.", "La fenêtre de la VM, un autre outil ou un processus planté tient encore la VM."),
       ["Close the VM window / other tools using it.", "If nothing is running: restart the VirtualBox service (VBoxSVC) or reboot the host."],
       ["Fermez la fenêtre de la VM ou les autres outils qui l'utilisent.", "Si rien ne tourne : redémarrez le service VirtualBox (VBoxSVC) ou l'hôte."]),
    _i("VML-E005", r"Could not find a registered machine|VBOX_E_OBJECT_NOT_FOUND|failed to get domain|Domain not found",
       ("VM not found in this hypervisor", "VM introuvable dans cet hyperviseur"),
       ("Wrong name, or the VM was unregistered / moved / deleted.", "Nom erroné, ou VM désenregistrée / déplacée / supprimée."),
       ["List VMs (vm_list) and compare with the inventory journal (vm_health).", "Check that the VM files still exist; re-register the VM from its config file if needed."],
       ["Listez les VM (vm_list) et comparez avec le journal d'inventaire (vm_health).", "Vérifiez que les fichiers de la VM existent encore ; réenregistrez la VM depuis son fichier de configuration si besoin."]),
    _i("VML-E006", r"VERR_FILE_NOT_FOUND|VERR_PATH_NOT_FOUND|Could not open the medium|Cannot open (the )?(disk|medium)|Cannot access storage file.*No such file",
       ("A VM disk or file is missing", "Un disque ou un fichier de la VM est introuvable"),
       ("The disk image was moved, renamed, deleted, or its drive is not mounted.", "L'image disque a été déplacée, renommée, supprimée, ou son lecteur n'est pas monté."),
       ["Run vm_health: it lists which file is missing.", "Restore from backup or re-attach the disk at its new location."],
       ["Lancez vm_health : il indique quel fichier manque.", "Restaurez depuis une sauvegarde ou rattachez le disque à son nouvel emplacement."]),
    _i("VML-E007", r"VERR_ACCESS_DENIED|Access is denied|Permission denied|E_ACCESSDENIED",
       ("Access denied to a file or resource", "Accès refusé à un fichier ou à une ressource"),
       ("File permissions, antivirus, or a protected folder.", "Droits sur les fichiers, antivirus, ou dossier protégé."),
       ["Check the owner/permissions of the VM folder and disk files.", "Temporarily exclude the VM folder in the antivirus, then retry."],
       ["Vérifiez le propriétaire et les droits du dossier et des disques de la VM.", "Excluez temporairement le dossier de la VM dans l'antivirus, puis réessayez."]),
    _i("VML-E008", r"Failed to (open|create) the internal network|VERR_INTNET|host-only|Failed to attach the network LUN|VERR_HOSTIF",
       ("A virtual network could not be created", "Un réseau virtuel n'a pas pu être créé"),
       ("A host-only/internal adapter is missing or its driver is broken.", "Une carte host-only/interne est absente ou son pilote est défectueux."),
       ["Recreate the host-only adapter in the hypervisor's network settings.", "Windows: reinstall the VirtualBox networking driver (repair install)."],
       ["Recréez la carte host-only dans les paramètres réseau de l'hyperviseur.", "Windows : réinstallez le pilote réseau de VirtualBox (réparation)."]),
    _i("VML-E009", r"gurumeditation|Guru Meditation|terminated unexpectedly|VERR_VMM|crashed",
       ("The VM crashed", "La VM a planté"),
       ("The hypervisor stopped the VM after a fatal error.", "L'hyperviseur a arrêté la VM après une erreur fatale."),
       ["Read the VM log (vm_logs, errors_only=true).", "Power off, then start again; if it repeats, lower RAM/CPU or check host memory and disk."],
       ["Lisez le journal de la VM (vm_logs, errors_only=true).", "Éteignez puis redémarrez ; si ça se répète, réduisez RAM/CPU ou vérifiez mémoire et disque de l'hôte."]),
    _i("VML-E010", r"\.lck|Failed to lock the file|virtual machine is in use|Unable to open file .*locked|Cannot open the disk .* lock",
       ("Stale lock files (VMware)", "Fichiers de verrou périmés (VMware)"),
       ("After a crash, *.lck folders can remain and block the VM.", "Après un plantage, des dossiers *.lck peuvent rester et bloquer la VM."),
       ["Make sure the VM is really not running anywhere.", "Then remove the *.lck folders in the VM folder (vm_health lists them)."],
       ["Vérifiez que la VM ne tourne vraiment nulle part.", "Puis supprimez les dossiers *.lck du dossier de la VM (vm_health les liste)."]),
    _i("VML-E011", r"VMware Authorization Service|vmware-authd|VMAuthdService|Unable to connect to the (VMware|MKS)",
       ("The VMware authorization service is not running", "Le service d'autorisation VMware ne tourne pas"),
       ("vmrun talks to VMware through this service.", "vmrun passe par ce service pour parler à VMware."),
       ["Windows: start the service 'VMware Authorization Service' (services.msc).", "Linux: sudo systemctl start vmware."],
       ["Windows : démarrez le service « VMware Authorization Service » (services.msc).", "Linux : sudo systemctl start vmware."]),
    _i("VML-E012", r"VMware Tools .*(not|isn't) running|Tools not running|tools are not running",
       ("Guest tools are not running", "Les outils invités ne tournent pas"),
       ("Graceful shutdown and guest operations need VMware Tools / Guest Additions / the QEMU guest agent inside the VM.", "L'arrêt propre et les opérations invitées demandent VMware Tools / Guest Additions / l'agent QEMU dans la VM."),
       ["Install or start the guest tools in the VM.", "Meanwhile use a forced power off (force=true)."],
       ["Installez ou démarrez les outils invités dans la VM.", "En attendant, utilisez un arrêt forcé (force=true)."]),
    _i("VML-E013", r"product type|not supported by this host|Unable to find the VMware product|Error: Cannot open VM",
       ("Wrong VMware product type or VM path", "Mauvais type de produit VMware ou chemin de VM"),
       ("vmrun must use the right -T type (ws / player / fusion).", "vmrun doit utiliser le bon type -T (ws / player / fusion)."),
       ["Set providers.vmware.type in the config (ws, player or fusion).", "Check that the .vmx file exists."],
       ["Réglez providers.vmware.type dans la config (ws, player ou fusion).", "Vérifiez que le fichier .vmx existe."]),
    _i("VML-E014", r"Failed to connect socket to '[^']*libvirt-sock': Permission denied|authentication (failed|unavailable)|polkit",
       ("No permission to use libvirt", "Pas la permission d'utiliser libvirt"),
       ("Your user cannot open the libvirt system socket.", "Votre utilisateur ne peut pas ouvrir le socket système de libvirt."),
       ["Add your user to the 'libvirt' group (sudo usermod -aG libvirt $USER), then log in again.", "Or use uri: qemu:///session for your own VMs."],
       ["Ajoutez votre utilisateur au groupe « libvirt » (sudo usermod -aG libvirt $USER), puis reconnectez-vous.", "Ou utilisez uri: qemu:///session pour vos propres VM."]),
    _i("VML-E015", r"Failed to connect socket to '[^']*': No such file or directory|failed to connect to the hypervisor|Is the daemon running|libvirtd",
       ("The libvirt service is not running", "Le service libvirt ne tourne pas"),
       ("virsh cannot reach libvirtd / virtqemud.", "virsh ne joint pas libvirtd / virtqemud."),
       ["sudo systemctl start libvirtd (or virtqemud.socket on recent systems).", "Check the URI in providers.libvirt.uri."],
       ["sudo systemctl start libvirtd (ou virtqemud.socket sur les systèmes récents).", "Vérifiez l'URI dans providers.libvirt.uri."]),
    _i("VML-E016", r"Requested operation is not valid|Domain is already active|domain is not running|is not active",
       ("The VM is not in the right state for this action", "La VM n'est pas dans le bon état pour cette action"),
       ("The state changed or is different from what was assumed.", "L'état a changé ou diffère de ce qui était supposé."),
       ["Read the current state (vm_info) and retry only if it makes sense."],
       ["Lisez l'état actuel (vm_info) et ne réessayez que si c'est pertinent."]),
    _i("VML-E017", r"/dev/kvm|KVM (is )?(not|disabled)|Could not access KVM kernel module|kvm.*permission",
       ("KVM acceleration is unavailable", "L'accélération KVM est indisponible"),
       ("Virtualization is disabled, the kvm module is missing, or you lack access to /dev/kvm.", "La virtualisation est désactivée, le module kvm manque, ou vous n'avez pas accès à /dev/kvm."),
       ["Enable virtualization in the BIOS; sudo modprobe kvm_intel (or kvm_amd).", "Add your user to the 'kvm' group."],
       ["Activez la virtualisation dans le BIOS ; sudo modprobe kvm_intel (ou kvm_amd).", "Ajoutez votre utilisateur au groupe « kvm »."]),
    _i("VML-E018", r"No space left on device|VERR_DISK_FULL|disk full|not enough (free )?space",
       ("The disk is full", "Le disque est plein"),
       ("The host (or the VM disk) has no free space; hypervisors often pause VMs when this happens.", "L'hôte (ou le disque de la VM) n'a plus d'espace ; les hyperviseurs mettent souvent les VM en pause dans ce cas."),
       ["Free space on the volume that holds the VM files, then resume the VM."],
       ["Libérez de la place sur le volume qui contient les fichiers de la VM, puis reprenez la VM."]),
    _i("VML-E019", r"application control policy|stratégie de contrôle d.application|os error 4551|blocked this file",
       ("Windows application control blocked a program", "Le contrôle d'application de Windows a bloqué un programme"),
       ("Smart App Control / WDAC refuses unsigned programs (e.g. monty.exe).", "Smart App Control / WDAC refuse les programmes non signés (ex. monty.exe)."),
       ["vmloom falls back to its built-in interpreter for Code Mode automatically.", "For other programs, ask an administrator to allow them; do not disable Smart App Control casually (it cannot be turned back on without reinstalling Windows)."],
       ["vmloom bascule seul sur son interpréteur intégré pour le Code Mode.", "Pour d'autres programmes, demandez à un administrateur de les autoriser ; ne désactivez pas Smart App Control à la légère (impossible de le réactiver sans réinstaller Windows)."]),
    _i("VML-E020", r"is not recognized as the name of a cmdlet|Hyper-V module|Hyper-V role|Get-VM'? is not recognized|vmms",
       ("Hyper-V is not installed or not enabled", "Hyper-V n'est pas installé ou pas activé"),
       ("The Hyper-V PowerShell module or role is missing (Windows Home has no Hyper-V).", "Le module ou le rôle Hyper-V est absent (Windows Famille n'a pas Hyper-V)."),
       ["Windows Pro/Enterprise: enable the 'Hyper-V' feature (optional features), then reboot."],
       ["Windows Pro/Entreprise : activez la fonctionnalité « Hyper-V » (fonctionnalités facultatives), puis redémarrez."]),
    _i("VML-E021", r"required permission to complete this task|Hyper-V Administrators|Unauthorized(Access)?Exception",
       ("Not allowed to manage Hyper-V", "Pas le droit de gérer Hyper-V"),
       ("Your account is neither administrator nor member of 'Hyper-V Administrators'.", "Votre compte n'est ni administrateur ni membre du groupe « Administrateurs Hyper-V »."),
       ["Add your user to 'Hyper-V Administrators', sign out and in again (or run vmloom from an elevated terminal)."],
       ["Ajoutez votre utilisateur au groupe « Administrateurs Hyper-V », reconnectez-vous (ou lancez vmloom depuis un terminal élevé)."]),
    _i("VML-E022", r"HTTP 40[13]|authentication failure|invalid PVE ticket|permission check failed",
       ("Proxmox refused the API token", "Proxmox a refusé le jeton d'API"),
       ("Wrong token id/secret, expired token, or the token lacks privileges (check 'Privilege Separation').", "Identifiant/secret erroné, jeton expiré, ou privilèges insuffisants (vérifiez « Séparation des privilèges »)."),
       ["Check providers.proxmox.token_id and the secret in the environment variable (token_env).", "Give the token (or its user) the roles PVEVMUser + PVEAuditor on /vms."],
       ["Vérifiez providers.proxmox.token_id et le secret dans la variable d'environnement (token_env).", "Donnez au jeton (ou à son utilisateur) les rôles PVEVMUser + PVEAuditor sur /vms."]),
    _i("VML-E023", r"fingerprint mismatch|CERTIFICATE_VERIFY_FAILED|cannot reach .*:\d+|self.signed certificate",
       ("Cannot trust or reach the Proxmox server", "Impossible de joindre ou de faire confiance au serveur Proxmox"),
       ("Proxmox uses a self-signed certificate by default, or the host/port is wrong.", "Proxmox utilise par défaut un certificat auto-signé, ou l'hôte/le port est faux."),
       ["Pin the certificate: providers.proxmox.fingerprint = the SHA-256 shown in Proxmox (Datacenter > Node > Certificates).", "Or set ca_file; check url and that port 8006 is reachable."],
       ["Épinglez le certificat : providers.proxmox.fingerprint = l'empreinte SHA-256 affichée dans Proxmox (Datacenter > Nœud > Certificats).", "Ou renseignez ca_file ; vérifiez l'url et que le port 8006 est joignable."]),
    _i("VML-E024", r"REMOTE HOST IDENTIFICATION HAS CHANGED|Host key verification failed",
       ("The guest's SSH host key changed", "La clé SSH de l'invité a changé"),
       ("The VM was rebuilt/reinstalled, or something is impersonating it.", "La VM a été recréée/réinstallée, ou quelque chose se fait passer pour elle."),
       ["If you reinstalled the VM: remove its line from vmloom's known_hosts (data folder), then retry.", "If you did NOT change the VM, do not continue: investigate."],
       ["Si vous avez réinstallé la VM : retirez sa ligne du known_hosts de vmloom (dossier de données), puis réessayez.", "Si vous n'avez PAS modifié la VM, n'allez pas plus loin : enquêtez."]),
    _i("VML-E025", r"Permission denied \(publickey|No supported authentication methods|Too many authentication failures",
       ("SSH key not accepted by the guest", "Clé SSH non acceptée par l'invité"),
       ("The vmloom public key is not installed for that account, or the account does not exist.", "La clé publique de vmloom n'est pas installée pour ce compte, ou le compte n'existe pas."),
       ["Run: vmloom guest prepare \"<VM>\" and follow the steps inside the VM, then vmloom guest check."],
       ["Lancez : vmloom guest prepare \"<VM>\" et suivez les étapes dans la VM, puis vmloom guest check."]),
    _i("VML-E026", r"Connection (refused|timed out)|No route to host|Network is unreachable|Could not resolve hostname",
       ("The guest is not reachable over SSH", "L'invité n'est pas joignable en SSH"),
       ("SSH server not running/installed, firewall, wrong IP, or the VM network is isolated from the host.", "Serveur SSH absent ou arrêté, pare-feu, mauvaise IP, ou réseau de la VM isolé de l'hôte."),
       ["Check the VM is running and has an IP (guest_ip). NAT networks need a port forward or a host-only/bridged adapter.", "Check that openssh-server is installed and active in the guest."],
       ["Vérifiez que la VM tourne et a une IP (guest_ip). Un réseau NAT demande une redirection de port ou une carte host-only/pont.", "Vérifiez qu'openssh-server est installé et actif dans l'invité."]),
]

_COMPILED = [(re.compile(i.pattern, re.I), i) for i in CATALOG]


_GENERIC = {"VML-E007", "VML-E016"}      # codes génériques : écartés si un code plus précis correspond


def find_issues(text: str, limit: int = 3) -> list[Issue]:
    found = [i for rx, i in _COMPILED if rx.search(text or "")]
    if any(i.code not in _GENERIC for i in found):
        found = [i for i in found if i.code not in _GENERIC]
    return found[:limit]


def get_issue(code: str) -> Issue | None:
    code = (code or "").strip().upper()
    return next((i for i in CATALOG if i.code == code), None)


def describe(issue: Issue, lang: str = "en") -> dict:
    return {"code": issue.code, "title": issue.text(lang, "title"), "why": issue.text(lang, "why"),
            "fixes": list(issue.text(lang, "fixes"))}


def hint_line(issues: list[Issue], lang: str = "en") -> str:
    parts = []
    for i in issues:
        fixes = i.text(lang, "fixes")
        parts.append(f"[{i.code}] {i.text(lang, 'title')}" + (f" -> {fixes[0]}" if fixes else ""))
    return " | ".join(parts)
