"""Scénario automatique : fait passer UNE VM JETABLE, créée par le kit lui-même, par les états running / paused / saved / poweroff
et par des snapshots, en enregistrant après chaque étape ce que voient les commandes de lecture du catalogue.

Règles de sécurité (vérifiées par des tests) :
- scripts SÉPARÉS de collect.* (qui restent strictement en lecture seule) : scenario.sh / scenario.ps1 / scenario.bat ;
- aucune VM existante n'est touchée : chaque commande qui modifie vise uniquement la VM `vmloom-scn-<hex>` créée par le script
  (la création échoue si le nom existe : tout s'arrête alors) ;
- confirmation explicite (taper SCENARIO), sauf VMLOOM_SCN_YES=1 ;
- nettoyage garanti (trap / try-finally) : la VM jetable est arrêtée puis supprimée ;
- uniquement des outils d'éditeurs (VBoxManage, vmrun, virsh, qemu-img) ou des cmdlets Hyper-V ; rien de non signé.

Le dossier produit est un dossier v1 normal avec une 6e colonne « phase » dans index.tsv.
Phase = <préfixe>-<NN>-<état attendu>   (préfixes : vbox, vmw, lv, hv).
"""
from __future__ import annotations
from dataclasses import dataclass

from .. import __version__
from .catalog import BY_ID, DEFAULT_LIBVIRT_URI, HYP_NAMES, SCN_LABELS_FR, STATE_FR, TOOLS
from .scripts import _ps_args, _sh_run, ps_head, sh_find_tool_line, sh_head

PREFIXES = {"vbox": "virtualbox", "vmw": "vmware", "lv": "libvirt", "hv": "hyperv"}
KNOWN_STATES = ("poweroff", "running", "paused", "saved")
SCN_NAME = "vmloom-scn-"


@dataclass(frozen=True)
class SStep:
    label: str
    state: str                 # état attendu après l'étape (« revert » = pas de comparaison automatique)
    wait: int                  # secondes d'attente avant de relire
    args: tuple[str, ...] = ()  # arguments ({N} = nom de la VM jetable, {VMX} = son fichier .vmx)
    fn: str = ""               # sinon : fonction shell / PowerShell spéciale (création)


# ---- les étapes (une seule description pour sh et PowerShell) ---------------------------------------------------------
VBOX_STEPS = (
    SStep("create", "poweroff", 1, ("createvm", "--name", "{N}", "--ostype", "Other", "--register")),
    SStep("configure", "poweroff", 1, ("modifyvm", "{N}", "--memory", "32", "--vram", "4", "--boot1", "none", "--boot2", "none",
                                       "--boot3", "none", "--boot4", "none")),
    SStep("start", "running", 6, ("startvm", "{N}", "--type", "headless")),
    SStep("pause", "paused", 2, ("controlvm", "{N}", "pause")),
    SStep("resume", "running", 3, ("controlvm", "{N}", "resume")),
    SStep("snapshot_live", "running", 3, ("snapshot", "{N}", "take", "scn-live")),
    SStep("savestate", "saved", 3, ("controlvm", "{N}", "savestate")),
    SStep("start_from_saved", "running", 6, ("startvm", "{N}", "--type", "headless")),
    SStep("poweroff", "poweroff", 4, ("controlvm", "{N}", "poweroff")),
    SStep("snapshot_off", "poweroff", 2, ("snapshot", "{N}", "take", "scn-off")),
    SStep("snapshot_restore", "saved", 3, ("snapshot", "{N}", "restore", "scn-live")),   # snapshot pris VM allumee -> la VM revient en "saved" (valide sur VirtualBox 7.2)
    SStep("snapshot_delete", "saved", 3, ("snapshot", "{N}", "delete", "scn-off")),
)
VBOX_CLEANUP = (SStep("cleanup_poweroff", "poweroff", 2, ("controlvm", "{N}", "poweroff")),
                SStep("cleanup_unregister", "poweroff", 0, ("unregistervm", "{N}", "--delete")))
VBOX_READS = (("vbox.list_vms", True), ("vbox.list_running", True), ("vbox.showvminfo", False),
              ("vbox.snapshot_list", False), ("vbox.guest_ips", False))

VMW_STEPS = (
    SStep("create", "poweroff", 0, fn="scn_vmware_create"),
    SStep("start", "running", 10, ("start", "{VMX}", "nogui")),
    SStep("pause", "paused", 3, ("pause", "{VMX}")),
    SStep("unpause", "running", 3, ("unpause", "{VMX}")),
    SStep("snapshot_live", "running", 4, ("snapshot", "{VMX}", "scn-live")),
    SStep("suspend", "saved", 6, ("suspend", "{VMX}", "hard")),
    SStep("start_from_saved", "running", 10, ("start", "{VMX}", "nogui")),
    SStep("stop", "poweroff", 5, ("stop", "{VMX}", "hard")),
    SStep("snapshot_off", "poweroff", 3, ("snapshot", "{VMX}", "scn-off")),
    SStep("snapshot_restore", "revert", 4, ("revertToSnapshot", "{VMX}", "scn-live")),
    SStep("snapshot_delete", "revert", 3, ("deleteSnapshot", "{VMX}", "scn-off")),
)
VMW_CLEANUP = (SStep("cleanup_stop", "poweroff", 3, ("stop", "{VMX}", "hard")),
               SStep("cleanup_delete", "poweroff", 0, ("deleteVM", "{VMX}")))
VMW_READS = (("vmware.list", True), ("vmware.list_snapshots", False), ("vmware.guest_ip", False))

LV_STEPS = (
    SStep("create", "poweroff", 1, fn="scn_libvirt_define"),
    SStep("start", "running", 5, ("start", "{N}")),
    SStep("suspend", "paused", 2, ("suspend", "{N}")),
    SStep("resume", "running", 2, ("resume", "{N}")),
    SStep("snapshot_live", "running", 3, ("snapshot-create-as", "{N}", "scn-live")),
    SStep("managedsave", "saved", 4, ("managedsave", "{N}")),
    SStep("start_from_saved", "running", 5, ("start", "{N}")),
    SStep("destroy", "poweroff", 3, ("destroy", "{N}")),
    SStep("snapshot_off", "poweroff", 2, ("snapshot-create-as", "{N}", "scn-off")),
    SStep("snapshot_revert", "revert", 4, ("snapshot-revert", "{N}", "scn-live")),
    SStep("destroy_again", "poweroff", 3, ("destroy", "{N}")),
    SStep("snapshot_delete", "poweroff", 2, ("snapshot-delete", "{N}", "scn-off")),
)
LV_CLEANUP = (SStep("cleanup_destroy", "poweroff", 2, ("destroy", "{N}")),
              SStep("cleanup_undefine", "poweroff", 0, ("undefine", "{N}", "--managed-save", "--snapshots-metadata")))
LV_READS = (("libvirt.list", True), ("libvirt.dominfo", False), ("libvirt.domstate", False), ("libvirt.dumpxml", False),
            ("libvirt.snapshot_list", False), ("libvirt.snapshot_current", False), ("libvirt.domifaddr", False),
            ("libvirt.domifaddr_agent", False))

# Hyper-V (PowerShell seulement ; pas de relecture par les providers : la sortie de chaque étape contient l'état)
HV_STEPS = (
    ("create", "poweroff", 1, "New-VM -Name $Scn -MemoryStartupBytes 32MB -Generation 1 -NoVHD | Out-Null"),
    ("start", "running", 5, "Start-VM -Name $Scn"),
    ("suspend", "paused", 2, "Suspend-VM -Name $Scn"),
    ("resume", "running", 2, "Resume-VM -Name $Scn"),
    ("checkpoint", "running", 4, "Checkpoint-VM -Name $Scn -SnapshotName scn-live"),
    ("save", "saved", 4, "Save-VM -Name $Scn"),
    ("start_from_saved", "running", 5, "Start-VM -Name $Scn"),
    ("turnoff", "poweroff", 3, "Stop-VM -Name $Scn -TurnOff -Force"),
    ("checkpoint_restore", "revert", 4, "Restore-VMSnapshot -VMName $Scn -Name scn-live -Confirm:$false"),
    ("checkpoint_delete", "revert", 3, "Remove-VMSnapshot -VMName $Scn -Name scn-live -Confirm:$false"),
)
HV_CLEANUP = (("cleanup_turnoff", "poweroff", 2, "Stop-VM -Name $Scn -TurnOff -Force -ErrorAction SilentlyContinue"),
              ("cleanup_remove", "poweroff", 0, "Remove-VM -Name $Scn -Force"))


def _sh_word(a: str) -> str:
    a = a.replace("{N}", '"$SCN"').replace("{VMX}", '"$VMX"')
    return a if a.startswith('"') else _q(a)


def _q(a: str) -> str:
    import shlex
    return shlex.quote(a)


def _sh_cmd(tool_var: str, tool: str, st: SStep) -> str:
    words = " ".join(_sh_word(a) for a in st.args)
    if tool == "vmrun":
        return f'"{tool_var}" -T ws {words}'
    if tool == "virsh":
        return f'"{tool_var}" -c "$URI" {words}'
    return f'"{tool_var}" {words}'


# =====================================================================================================================
# sh
# =====================================================================================================================
_SH_SCN_FUNCS = r'''
# ---- scenario machinery ---------------------------------------------------------------------------------------------
SUFFIX=$(printf '%x%x' "$(date +%s)" "$$")
SCN="vmloom-scn-$SUFFIX"; VMX=""; SCNDIR=""
ONLY=${VMLOOM_SCN_ONLY:-virtualbox,vmware,libvirt}
TMO2=""; command -v timeout >/dev/null 2>&1 && TMO2="timeout 240"
ABORT=0; CREATED=0; PH_N=0; PH_T=0; PFX=""; CUR=""; HYPN=""
NOWAIT=${VMLOOM_SCN_NOWAIT:-0}            # tests only: skip the waiting times
slabel() { case "$1" in
@SLABELS@
  *) echo "$1";; esac; }
stlabel() { case "$1" in
@STATES@
  *) echo "$1";; esac; }
step_report() { if [ "$RC" = 0 ]; then R=OK; else R="ECHEC (code $RC)"; fi
  printf '  [%s/%s] %s : %s ... %s (etat attendu : %s)\n' "$PH_N" "$PH_T" "$HYPN" "$(slabel "$LABEL")" "$R" "$(stlabel "$ST")"; }
step_after() {
  step_report
  if [ "$LABEL" = create ]; then if [ "$RC" = 0 ]; then CREATED=1; else ABORT=1; say "     !! creation impossible : scenario $HYPN abandonne (rien n a ete cree)"; return 0; fi; fi
  [ "$NOWAIT" = 1 ] && W=0
  [ "$W" -gt 0 ] && { say "     (attente de $W s pour laisser l etat se stabiliser)"; sleep "$W"; }
  QUIET=1; "reads_$CUR"; QUIET=0
}
step() { LABEL=$1; ST=$2; W=$3; shift 3
  [ "$ABORT" = 1 ] && return 0
  PH_N=$((PH_N + 1)); PHASE=$(printf '%s-%02d-%s' "$PFX" "$PH_N" "$ST")
  PROBE=scn.step; PARAM="$CUR:$LABEL"; begin; $TMO2 "$@" </dev/null >"$LAST" 2>"$ERR"; RC=$?; QUIET=1; finish; QUIET=0; step_after; }
stepf() { LABEL=$1; ST=$2; W=$3; shift 3
  [ "$ABORT" = 1 ] && return 0
  PH_N=$((PH_N + 1)); PHASE=$(printf '%s-%02d-%s' "$PFX" "$PH_N" "$ST")
  PROBE=scn.step; PARAM="$CUR:$LABEL"; begin; "$@" </dev/null >"$LAST" 2>"$ERR"; RC=$?; QUIET=1; finish; QUIET=0; step_after; }
stepc() { LABEL=$1; W=$2; shift 2     # cleanup: never reads, never skipped
  PHASE="$PFX-99-cleanup"; PROBE=scn.step; PARAM="$CUR:$LABEL"; begin; $TMO2 "$@" </dev/null >"$LAST" 2>"$ERR"; RC=$?; QUIET=1; finish; QUIET=0
  if [ "$RC" = 0 ]; then R=OK; else R="code $RC (normal si deja arrete)"; fi
  printf '  [nettoyage] %s : %s ... %s\n' "$HYPN" "$(slabel "$LABEL")" "$R"
  [ "$NOWAIT" = 1 ] && W=0
  [ "$W" -gt 0 ] && sleep "$W"; return 0; }
'''

_SH_CONSENT = r'''
if [ "${VMLOOM_SCN_YES:-}" != 1 ]; then
  cat <<EOF
vmloom SCENARIO (@VERSION@)
Ce script cree UNE machine virtuelle jetable nommee $SCN (sans disque, quelques Mo), la demarre, la met en pause,
sauvegarde son etat, prend des snapshots, puis la SUPPRIME. Il ne touche a aucune VM existante.
A lancer seulement sur un PC dont le proprietaire est d accord. Hyperviseurs essayes : $ONLY
EOF
  printf 'Tapez SCENARIO pour continuer : '; read ans
  [ "$ans" = SCENARIO ] || { echo "annule"; rm -r -f "$OUT"; exit 3; }
fi
'''


def _sh_reads(fn: str, reads, ref: str, ref_var: str) -> list[str]:
    out = [f"{fn}() {{", f'  ref="{ref_var}"']
    var = {"vboxmanage": "$VBOX", "vmrun": "$VMRUN", "virsh": "$VIRSH"}
    for pid, keep in reads:
        p = BY_ID[pid]
        k = {True: '"$SCN"', False: ""}.get(keep, '"$VMX"' if keep == "{VMX}" else "") if isinstance(keep, (bool, str)) else ""
        if pid == "vbox.list_vms":
            out += ['  KEEP="$SCN"', _sh_run(p, "  ", '""', var), '  KEEP=""', '  UUID=$(sed -n \'s/^".*"[[:space:]]*{\\([^}]*\\)}.*$/\\1/p\' "$LAST" | head -n 1)',
                    '  [ -n "$UUID" ] || return 0', '  ref="$UUID"']
            continue
        if k:
            out += [f"  KEEP={k}", _sh_run(p, "  ", '"$ref"' if "{vm}" in " ".join(p.args) else '""', var), '  KEEP=""']
        else:
            out.append(_sh_run(p, "  ", '"$ref"' if "{vm}" in " ".join(p.args) else '""', var))
        if pid == "vmware.list":                              # find_vmx / vmx_text : le seul .vmx de la VM jetable
            out += ['  runf vmware.find_vmx "" echo "$VMX"', '  runf vmware.vmx_text "$VMX" vmx_text "$VMX"']
    out += ["}", ""]
    return out


def gen_scenario_sh(libvirt_uri: str = DEFAULT_LIBVIRT_URI) -> str:
    slabels = "\n".join(f'  {k}) echo "{v}";;' for k, v in SCN_LABELS_FR.items())
    states = "\n".join(f'  {k}) echo "{v}";;' for k, v in STATE_FR.items())
    head = (sh_head(libvirt_uri)
            .replace("- READ ONLY.", "- SCENARIO (creates and DELETES its own throwaway VM; never touches an existing VM).")
            .replace("# Runs only READ commands of the hypervisor tools (VBoxManage, vmrun, virsh) and basic OS tools. Nothing is modified.",
                     "# Runs write commands ONLY on a throwaway VM it creates itself (vmloom-scn-<hex>). Asks for confirmation first.")
            .replace('OUT="$BASE/vmloom-collect-$STAMP"', 'OUT="$BASE/vmloom-collect-$STAMP-scenario"'))
    L = [head, _SH_SCN_FUNCS.replace("@SLABELS@", slabels).replace("@STATES@", states), _SH_CONSENT.replace("@VERSION@", __version__),
         'say "vmloom : SCENARIO - seule la VM jetable creee par ce script sera modifiee."', 'runf host.info "" host_info', ""]
    for tl in ("vboxmanage", "vmrun", "virsh"):
        L.append(sh_find_tool_line(tl))
    L.append('QEMUIMG=$(find_tool qemu-img)')
    L += ["", r'''scn_vmware_create() {
  SCNDIR="$OUT/scn-vmware"; mkdir -p "$SCNDIR" || return 1
  VMX="$SCNDIR/$SCN.vmx"
  { echo '.encoding = "UTF-8"'; echo 'config.version = "8"'; echo 'virtualHW.version = "10"'; echo "displayName = \"$SCN\""
    echo 'guestOS = "other"'; echo 'memsize = "32"'; echo 'numvcpus = "1"'; echo 'firmware = "bios"'; } > "$VMX"
}
scn_libvirt_define() {
  [ "$(uname -m)" = x86_64 ] || { echo "scenario for libvirt needs an x86_64 host" >&2; return 1; }
  SCNDIR=$(mktemp -d /var/tmp/vmloom-scn.XXXXXX) || return 1
  chmod 755 "$SCNDIR"
  DISKXML=""
  if [ -n "$QEMUIMG" ] && "$QEMUIMG" create -f qcow2 "$SCNDIR/disk.qcow2" 1M >/dev/null 2>&1; then
    DISKXML="<disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='$SCNDIR/disk.qcow2'/><target dev='vda' bus='virtio'/></disk>"
  fi
  if [ -e /dev/kvm ]; then DT=kvm; else DT=qemu; fi
  printf "<domain type='%s'><name>%s</name><memory unit='MiB'>64</memory><vcpu>1</vcpu><os><type arch='x86_64' machine='pc'>hvm</type><boot dev='hd'/></os><devices>%s</devices></domain>\n" "$DT" "$SCN" "$DISKXML" > "$SCNDIR/dom.xml"
  "$VIRSH" -c "$URI" define "$SCNDIR/dom.xml"
}
''']
    L += _sh_reads("reads_virtualbox", VBOX_READS, "$UUID", "")
    L += _sh_reads("reads_vmware", VMW_READS, "$VMX", "$VMX")
    L += _sh_reads("reads_libvirt", LV_READS, "$SCN", "$SCN")
    L.append(r'''cleanup_current() {
  [ "$CREATED" = 1 ] || return 0
  CREATED=0
  case "$CUR" in''')
    L.append("    virtualbox)")
    L += [f"      stepc {s.label} {s.wait} {_sh_cmd('$VBOX', 'vboxmanage', s)}" for s in VBOX_CLEANUP]
    L.append("      ;;")
    L.append("    vmware)")
    L += [f"      stepc {s.label} {s.wait} {_sh_cmd('$VMRUN', 'vmrun', s)}" for s in VMW_CLEANUP]
    L.append('      case "$SCNDIR" in "$OUT"/scn-vmware) rm -r -f "$SCNDIR";; esac')
    L.append("      ;;")
    L.append("    libvirt)")
    L += [f"      stepc {s.label} {s.wait} {_sh_cmd('$VIRSH', 'virsh', s)}" for s in LV_CLEANUP]
    L.append('      case "$SCNDIR" in /var/tmp/vmloom-scn.*) rm -r -f "$SCNDIR";; esac')
    L.append("      ;;")
    L += ["  esac", "}", "trap cleanup_current EXIT", "trap 'exit 130' INT TERM", ""]

    def section(name, pfx, tool_var, steps, tool, check):
        L.append(f'case ",$ONLY," in *,{name},*) if {check}; then')
        L.append(f'  CUR={name}; PFX={pfx}; ABORT=0; CREATED=0; PH_N=0; PH_T={len(steps)}; HYPN="{HYP_NAMES[name]}"')
        L.append(f'  say "== Scenario {HYP_NAMES[name]} : VM jetable $SCN ({len(steps)} etapes)"')
        for s in steps:
            if s.fn:
                L.append(f"  stepf {s.label} {s.state} {s.wait} {s.fn}")
            else:
                L.append(f"  step {s.label} {s.state} {s.wait} {_sh_cmd(tool_var, tool, s)}")
        L.append("  cleanup_current")
        L.append(f'else say "-- {HYP_NAMES[name]} : outil non detecte, scenario ignore"; fi;; esac')
    section("virtualbox", "vbox", "$VBOX", VBOX_STEPS, "vboxmanage", '[ -n "$VBOX" ]')
    section("vmware", "vmw", "$VMRUN", VMW_STEPS, "vmrun", '[ -n "$VMRUN" ]')
    section("libvirt", "lv", "$VIRSH", LV_STEPS, "virsh", '[ -n "$VIRSH" ]')
    L += ["", 'PHASE=""', "FINISHED=$(date +%Y-%m-%dT%H:%M:%S)",
          '{ echo "schema=1"; echo "collector=sh"; echo "collector_version=%s"; echo "started=$STARTED"; echo "finished=$FINISHED";' % __version__,
          '  echo "host_os=$(uname -s)"; echo "mode=scenario"; echo "scenario=yes"; echo "scenario_vm=$SCN"; echo "libvirt_uri=$URI";',
          '  [ -n "${VBOX:-}" ] && echo "tool.vboxmanage=$VBOX"; [ -n "${VMRUN:-}" ] && echo "tool.vmrun=$VMRUN"; [ -n "${VIRSH:-}" ] && echo "tool.virsh=$VIRSH";',
          '  true; } > "$OUT/manifest.ini"',
          'echo "Termine : $SEQ commandes ; seule la VM jetable $SCN a ete touchee, elle a ete supprimee."',
          'echo "Resultats dans : $OUT"',
          'echo "Etape suivante : gardez ce dossier prive ; sur le PC de vmloom : python -m vmloom import <dossier collectes>"']
    return "\n".join(L) + "\n"


# =====================================================================================================================
# PowerShell
# =====================================================================================================================
_PS_SCN_FUNCS = r'''
$script:Abort = $false; $script:Created = $false; $script:PhN = 0; $script:PhT = 0; $script:Pfx = ''; $script:HypName = ''
$SlabelsFr = @{
@SLABELS@
}
$StatesFr = @{
@STATES@
}
$Scn = 'vmloom-scn-' + ('{0:x}' -f (Get-Random -Maximum 16777215)) + ('{0:x}' -f (Get-Random -Maximum 65535))
$VmxFile = ''
$Only = if ($env:VMLOOM_SCN_ONLY) { $env:VMLOOM_SCN_ONLY } else { 'virtualbox,vmware,hyperv' }
if ($env:VMLOOM_SCN_YES -ne '1') {
  Write-Host ('vmloom SCENARIO (@VERSION@)')
  Write-Host ('Ce script cree UNE machine virtuelle jetable nommee ' + $Scn + ' (sans disque, quelques Mo), la demarre, la met en pause,')
  Write-Host 'sauvegarde son etat, prend des snapshots, puis la SUPPRIME. Il ne touche a aucune VM existante.'
  Write-Host ('A lancer seulement sur un PC dont le proprietaire est d accord. Hyperviseurs essayes : ' + $Only)
  $ans = Read-Host 'Tapez SCENARIO pour continuer'
  if ($ans -ne 'SCENARIO') { Write-Host 'annule'; exit 3 }
}
function Step([string]$label, [string]$state, [int]$wait, [scriptblock]$act, [scriptblock]$reads) {
  if ($script:Abort) { return }
  $script:PhN++
  $script:Phase = ('{0}-{1:D2}-{2}' -f $script:Pfx, $script:PhN, $state)
  $script:Quiet = $true
  $r = & $act
  $lab = if ($SlabelsFr.ContainsKey($label)) { $SlabelsFr[$label] } else { $label }
  $stl = if ($StatesFr.ContainsKey($state)) { $StatesFr[$state] } else { $state }
  $line = ('  [' + $script:PhN + '/' + $script:PhT + '] ' + $script:HypName + ' : ' + $lab + ' ... ')
  if ($r.rc -eq 0) { Write-Host ($line + 'OK (etat attendu : ' + $stl + ')') -ForegroundColor Green }
  else { Write-Host ($line + 'ECHEC (code ' + $r.rc + ') (etat attendu : ' + $stl + ')') -ForegroundColor Yellow }
  if ($label -eq 'create') { if ($r.rc -eq 0) { $script:Created = $true } else { $script:Abort = $true; Write-Host ('     !! creation impossible : scenario ' + $script:HypName + ' abandonne (rien n a ete cree)') -ForegroundColor Yellow; return } }
  if ($wait -gt 0) { Write-Host ('     (attente de ' + $wait + ' s pour laisser l etat se stabiliser)'); Start-Sleep -Seconds $wait }
  if ($reads) { & $reads }
}
function Step-Cleanup([string]$label, [int]$wait, [scriptblock]$act) {
  $script:Phase = ($script:Pfx + '-99-cleanup')
  $script:Quiet = $true
  $rc = & $act
  $lab = if ($SlabelsFr.ContainsKey($label)) { $SlabelsFr[$label] } else { $label }
  if ($rc.rc -eq 0) { Write-Host ('  [nettoyage] ' + $script:HypName + ' : ' + $lab + ' ... OK') -ForegroundColor Green }
  else { Write-Host ('  [nettoyage] ' + $script:HypName + ' : ' + $lab + ' ... code ' + $rc.rc + ' (normal si deja arrete)') -ForegroundColor Yellow }
  if ($wait -gt 0) { Start-Sleep -Seconds $wait }
}
'''


def _ps_tool_args(st: SStep, tool: str) -> str:
    items = []
    if tool == "vmrun":
        items += ["'-T'", "'ws'"]
    for a in st.args:
        items.append("$Scn" if a == "{N}" else "$VmxFile" if a == "{VMX}" else "'" + a.replace("'", "''") + "'")
    return "@(" + ", ".join(items) + ")"


def _ps_reads(fn: str, reads, tool: str, ref_expr: str) -> list[str]:
    out = [f"function {fn} {{"]
    for pid, keep in reads:
        p = BY_ID[pid]
        extra = ["'-T'", "'ws'"] if p.tool == "vmrun" else []
        if pid == "vbox.list_vms":
            out += [f"  $r = Run-Tool '{pid}' '' $Tools['vboxmanage'] {_ps_args(p)} $Scn",
                    "  $m = [regex]::Match($r.out, '\\{([^}]+)\\}'); if (-not $m.Success) { return }",
                    "  $ref = $m.Groups[1].Value"]
            continue
        kp = " $Scn" if keep is True else (" $VmxFile" if keep == "{VMX}" else "")
        param = "$ref" if "{vm}" in " ".join(p.args) else "''"
        out.append(f"  [void](Run-Tool '{pid}' {param} $Tools['{p.tool}'] {_ps_args(p, extra)}{kp})")
        if pid == "vbox.list_running":
            pass
    out.append("}")
    return out


def gen_scenario_ps1() -> str:
    L = [ps_head().replace("- READ ONLY.", "- SCENARIO (creates and DELETES its own throwaway VM; never touches an existing VM).")
         .replace("# Runs only READ commands of the hypervisor tools (VBoxManage.exe, vmrun.exe) and built-in Windows queries. Nothing is modified.",
                  "# Runs write commands ONLY on a throwaway VM it creates itself (vmloom-scn-<hex>). Asks for confirmation first.")
         .replace("'vmloom-collect-' + (Get-Date -Format 'yyyyMMdd-HHmmss')", "'vmloom-collect-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-scenario'"),
         "Write-Host 'vmloom : SCENARIO - seule la VM jetable creee par ce script sera modifiee.'",
         _PS_SCN_FUNCS.replace("@VERSION@", __version__)
         .replace("@SLABELS@", "\n".join(f'  "{k}" = "{v}"' for k, v in SCN_LABELS_FR.items()))
         .replace("@STATES@", "\n".join(f'  "{k}" = "{v}"' for k, v in STATE_FR.items())),
         "$hi = Run-Block 'host.info' '' { Host-Info }",
         "$IsAdmin = ($hi.out -match 'is_admin=True')",
         "$HvState = if ($hi.out -match 'hyperv_feature=(\\S+)') { $Matches[1] } else { 'inconnu' }"]
    for tl in ("vboxmanage", "vmrun"):
        sp = TOOLS[tl]
        names = ", ".join(f"'{n}'" for n in sp["names"])
        paths = ", ".join("'" + x + "'" for x in sp["windows"])
        L.append(f"$Tools['{tl}'] = Find-Tool '{sp['env']}' @({names}) @({paths})")
    L += _ps_reads("Reads-Vbox", VBOX_READS, "vboxmanage", "")
    L += ["function Reads-Vmware {",
          "  [void](Run-Tool 'vmware.list' '' $Tools['vmrun'] @('-T', 'ws', 'list') $Scn)",
          "  [void](Run-Block 'vmware.find_vmx' '' { $VmxFile })",
          "  [void](Run-Block 'vmware.vmx_text' $VmxFile { Vmx-Text $VmxFile })",
          "  $ref = $VmxFile",
          "  [void](Run-Tool 'vmware.list_snapshots' $ref $Tools['vmrun'] @('-T', 'ws', 'listSnapshots', $ref))",
          "  [void](Run-Tool 'vmware.guest_ip' $ref $Tools['vmrun'] @('-T', 'ws', 'getGuestIPAddress', $ref))",
          "}"]

    def tool_step(s: SStep, tool: str, key: str, hyp: str, reads: str) -> str:
        a = _ps_tool_args(s, tool)
        return (f"    Step '{s.label}' '{s.state}' {s.wait} {{ Run-Tool 'scn.step' '{hyp}:{s.label}' $Tools['{key}'] {a} }} {{ {reads} }}")

    def cleanup_steps(steps, tool, key, hyp):
        return [f"    Step-Cleanup '{s.label}' {s.wait} {{ Run-Tool 'scn.step' '{hyp}:{s.label}' $Tools['{key}'] {_ps_tool_args(s, tool)} }}" for s in steps]

    L += ["", "function Scn-Vbox {", f"  $script:Pfx = 'vbox'; $script:PhN = 0; $script:PhT = {len(VBOX_STEPS)}; $script:HypName = 'VirtualBox'; $script:Abort = $false; $script:Created = $false",
          "  Write-Host ('== Scenario VirtualBox : VM jetable ' + $Scn + ' (" + str(len(VBOX_STEPS)) + " etapes)') -ForegroundColor Cyan", "  try {"]
    L += [tool_step(s, "vboxmanage", "vboxmanage", "virtualbox", "Reads-Vbox") for s in VBOX_STEPS]
    L += ["  } finally {", "    if ($script:Created) {"] + cleanup_steps(VBOX_CLEANUP, "vboxmanage", "vboxmanage", "virtualbox") + ["    }", "  }", "}", ""]

    L += ["function Scn-Vmware {", f"  $script:Pfx = 'vmw'; $script:PhN = 0; $script:PhT = {len(VMW_STEPS)}; $script:HypName = 'VMware'; $script:Abort = $false; $script:Created = $false",
          "  Write-Host ('== Scenario VMware : VM jetable ' + $Scn + ' (" + str(len(VMW_STEPS)) + " etapes)') -ForegroundColor Cyan", "  try {"]
    create = ("    Step 'create' 'poweroff' 0 { Run-Block 'scn.step' 'vmware:create' { $d = Join-Path $Root 'scn-vmware'; "
              "New-Item -ItemType Directory -Force -Path $d | Out-Null; $script:VmxFile = Join-Path $d ($Scn + '.vmx'); "
              "$lines = @('.encoding = \"UTF-8\"', 'config.version = \"8\"', 'virtualHW.version = \"10\"', ('displayName = \"' + $Scn + '\"'), "
              "'guestOS = \"other\"', 'memsize = \"32\"', 'numvcpus = \"1\"', 'firmware = \"bios\"'); "
              "[IO.File]::WriteAllLines($script:VmxFile, $lines) } } { Reads-Vmware }")
    L.append(create)
    L += [tool_step(s, "vmrun", "vmrun", "vmware", "Reads-Vmware") for s in VMW_STEPS[1:]]
    L += ["  } finally {", "    if ($script:Created) {"] + cleanup_steps(VMW_CLEANUP, "vmrun", "vmrun", "vmware")
    L += ["      $d = Join-Path $Root 'scn-vmware'; if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }", "    }", "  }", "}", ""]

    L += ["function Scn-Hyperv {",
          f"  $script:Pfx = 'hv'; $script:PhN = 0; $script:PhT = {len(HV_STEPS)}; $script:HypName = 'Hyper-V'; $script:Abort = $false; $script:Created = $false",
          "  $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)",
          "  if (-not $admin) { Write-Host '-- Hyper-V : scenario ignore (il faut une PowerShell ADMINISTRATEUR : relancez tout.bat par clic droit > Executer en tant qu administrateur)' -ForegroundColor Yellow; return }",
          f"  Write-Host ('== Scenario Hyper-V : VM jetable ' + $Scn + ' ({len(HV_STEPS)} etapes)') -ForegroundColor Cyan",
          "  try {"]
    for label, state, wait, cmd in HV_STEPS:
        L.append(f"    Step '{label}' '{state}' {wait} {{ Run-Block 'scn.step' 'hyperv:{label}' {{ $ErrorActionPreference = 'Stop'; {cmd}; (Get-VM -Name $Scn).State }} }} $null")
    L += ["  } finally {", "    if ($script:Created) {"]
    for label, state, wait, cmd in HV_CLEANUP:
        L.append(f"      Step-Cleanup '{label}' {wait} {{ Run-Block 'scn.step' 'hyperv:{label}' {{ {cmd} }} }}")
    L += ["    }", "  }", "}", ""]

    L += ["if ($Only -match 'virtualbox') { if ($Tools['vboxmanage']) { Scn-Vbox } else { Write-Host '-- VirtualBox : non detecte sur cette machine, scenario ignore' -ForegroundColor DarkGray } }",
          "if ($Only -match 'vmware') { if ($Tools['vmrun']) { Scn-Vmware } else { Write-Host '-- VMware : vmrun non detecte sur cette machine, scenario ignore' -ForegroundColor DarkGray } }",
          "if ($Only -match 'hyperv') { if (Get-Command New-VM -ErrorAction SilentlyContinue) { Scn-Hyperv } else { Write-Host ('-- Hyper-V : scenario ignore (cmdlets Hyper-V absents ; fonctionnalite Windows Hyper-V : ' + $HvState + ')') -ForegroundColor DarkGray } }",
          "$script:Quiet = $false",
          "$script:Phase = ''",
          "$Finished = Get-Date -Format 'yyyy-MM-ddTHH:mm:ss'",
          "$man = @('schema=1', 'collector=ps1', 'collector_version=%s', \"started=$Started\", \"finished=$Finished\", 'host_os=windows', 'mode=scenario', 'scenario=yes', \"scenario_vm=$Scn\")" % __version__,
          "foreach ($k in $Tools.Keys) { if ($Tools[$k]) { $man += ('tool.' + $k + '=' + $Tools[$k]) } }",
          "[IO.File]::WriteAllText((Join-Path $Root 'index.tsv'), (($Index -join \"`n\") + \"`n\"), $Utf8)",
          "[IO.File]::WriteAllText((Join-Path $Root 'manifest.ini'), (($man -join \"`n\") + \"`n\"), $Utf8)",
          "Write-Host ('Termine : ' + $script:Seq + ' commandes ; seule la VM jetable ' + $Scn + ' a ete touchee, elle a ete supprimee.') -ForegroundColor Green",
          "Write-Host ('Resultats dans : ' + $Root)",
          "Write-Host 'Etape suivante : gardez ce dossier prive ; sur le PC de vmloom : python -m vmloom import <dossier collectes>'"]
    return "\n".join(L) + "\n"


def gen_scenario_bat() -> str:
    return "\r\n".join([
        "@echo off",
        f"rem vmloom scenario launcher {__version__}: runs scenario.ps1 (PowerShell is required; asks for confirmation).",
        'set "HERE=%~dp0"',
        'where powershell >nul 2>nul',
        'if errorlevel 1 ( echo PowerShell introuvable : le scenario en a besoin. & goto end )',
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%scenario.ps1" -OutDir "%HERE%collectes"',
        ':end',
        'echo.',
        'pause',
        ""]) + "\r\n"


def gen_all_bat() -> str:
    """tout.bat : collecte (lecture seule) PUIS scenario, en un double-clic. Une seule confirmation (celle du scenario).
    Aucun message fixe sur l'administrateur ou Hyper-V : c'est PowerShell qui le detecte et l'affiche (collect.ps1 / scenario.ps1)."""
    return "\r\n".join([
        "@echo off",
        f"rem vmloom all-in-one launcher {__version__}: read-only collection, then the throwaway-VM scenario (asks to type SCENARIO).",
        'set "HERE=%~dp0"',
        'set "OUTD=%HERE%collectes"',
        'echo.',
        'echo vmloom - collecte complete : etape 1 (lecture seule) puis etape 2 (scenario sur une VM jetable)',
        'echo Dossier de resultats : %OUTD%',
        'where powershell >nul 2>nul',
        'if errorlevel 1 ( echo PowerShell introuvable : collecteur de secours seulement, pas de scenario. & call "%HERE%collect-basic.bat" "%OUTD%" & goto end )',
        'echo.',
        'echo ===== ETAPE 1/2 : collecte en lecture seule =====',
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%collect.ps1" -OutDir "%OUTD%"',
        'if errorlevel 1 ( echo Le collecteur PowerShell n a pas abouti : essai du collecteur de secours... & call "%HERE%collect-basic.bat" "%OUTD%" )',
        'echo.',
        'echo ===== ETAPE 2/2 : scenario (VM jetable, supprimee a la fin) =====',
        'powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%scenario.ps1" -OutDir "%OUTD%"',
        ':end',
        'echo.',
        'echo ===== TERMINE =====',
        'echo Dossiers presents dans %OUTD% (les plus recents en premier) :',
        'if exist "%OUTD%" ( dir /b /ad /o-d "%OUTD%" ) else ( echo   AUCUN : le dossier n existe pas - regardez les messages ci-dessus ^(Dossier de sortie / ATTENTION^) )',
        'echo.',
        'echo Rapportez le dossier "collectes" entier, puis sur le PC de vmloom :  python -m vmloom import "<chemin>\\collectes"',
        'pause',
        ""]) + "\r\n"


def gen_all_sh() -> str:
    return f"""#!/bin/sh
# vmloom all-in-one {__version__}: read-only collection, then the throwaway-VM scenario (asks to type SCENARIO).
# Linux/macOS. For system libvirt run it with sudo:  sudo sh tout.sh
HERE=$(cd "$(dirname "$0")" && pwd)
BASE=${{1:-$HERE/collectes}}
echo "vmloom - collecte complete : etape 1 (lecture seule) puis etape 2 (scenario sur une VM jetable)"
echo "Dossier de resultats : $BASE"
echo
echo "===== ETAPE 1/2 : collecte en lecture seule ====="
sh "$HERE/collect.sh" "$BASE" || echo "la collecte s est terminee avec une erreur (on continue)"
echo
echo "===== ETAPE 2/2 : scenario (VM jetable, supprimee a la fin) ====="
sh "$HERE/scenario.sh" "$BASE"
echo
echo "===== TERMINE ====="
echo "Dossiers presents dans $BASE (les plus recents en dernier) :"
ls -1 "$BASE" 2>/dev/null || echo "  AUCUN : le dossier n existe pas - regardez les messages ci-dessus"
echo
echo 'Rapportez le dossier "collectes" entier, puis sur le PC de vmloom :  python -m vmloom import <chemin>/collectes'
"""
