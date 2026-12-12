"""Textes FR/EN. L'interne reste en anglais ; seul l'humain (CLI, aide, installateur) est bilingue."""
from __future__ import annotations
import locale, os

_EN = {
    # --- erreurs (vues par l'IA : toujours en anglais) ---
    "vm_unknown": 'Unknown VM "{vm}". Use vm_list first.',
    "vm_unknown_cli": 'Unknown VM "{vm}". Run "vmloom list" to see the names (use quotes if the name has spaces).',
    "vm_ambiguous": 'VM "{vm}" exists in several places ({where}); use "provider:name".',
    "state_required": '"{vm}" must be {required} to {action} (current state: {state}).',
    "force_required": 'Action "{action}" is abrupt: pass force=true to confirm.',
    "policy_level": 'Denied: "{tool}" needs level "{need}", effective level for "{vm}" is "{have}". '
                    'A human can raise it with: vmloom permissions --set {need}',
    "policy_vm": 'Denied: VM "{vm}" is not in the allowed list.',
    "policy_rate": "Denied: too many changes (limit {limit} per minute). Wait and retry.",
    "not_supported": 'Provider "{provider}" does not support "{capability}".',
    "provider_unavailable": 'Provider "{provider}" is not available or not enabled.',
    "provider_unknown": 'Unknown provider "{provider}".',
    "no_provider": "No hypervisor provider is available. Run \"vmloom doctor\".",
    "no_snapshots": "No snapshots found.",
    "tool_missing": 'Executable not found: "{bin}". Run "vmloom doctor".',
    "exec_failed": "Command failed (exit {code}): {detail}",
    "mode_exceeds": 'Requested mode "{requested}" exceeds the allowed ceiling "{ceiling}". '
                    'Only a human can raise it: run "vmloom permissions --set {requested}" in a terminal.',
    "val_bad_pattern": "The test pattern must start with \"vmloom-test\" (safety).",
    "mode_invalid": 'Invalid mode "{mode}" (use read, exec or full).',
    "invalid_name": 'Invalid name "{name}": 1-64 characters, letters, digits, space, . _ : ( ) -, and it must not start with "-".',
    "system_policy_invalid": "System policy file is invalid ({path}): {detail}. Refusing to start.",
    # --- CLI : aides ---
    "cli_list": "List virtual machines",
    "cli_info": "Show details of one VM",
    "cli_start": "Start a VM",
    "cli_stop": "Stop a VM (graceful by default)",
    "cli_snapshots": "List the snapshots of a VM",
    "cli_snapshot": "Take a snapshot",
    "cli_doctor": "Check the installation and the configuration",
    "cli_init": "Interactive installer: detect hypervisors, create the configuration",
    "cli_uninstall": "Remove vmloom's configuration files (never touches your VMs)",
    "cli_serve": "Run the MCP server (stdio)",
    "cli_perms": "Show permissions; --set changes the ceiling (raising needs a terminal)",
    "cli_audit": "Show the latest audit entries",
    "opt_dry": "Show the command without running it",
    "opt_force": "Confirm an abrupt action",
    "opt_headless": "Start without a window",
    "opt_set": "New ceiling: read, exec or full",
    "dry_title": "Dry run, nothing was executed:",
    "no_config_hint": 'No configuration yet. Run "vmloom installer" (or "vmloom init").',
    # --- permissions ---
    "perm_show_ceiling": "Ceiling (config): {ceiling}   Effective now: {mode}",
    "perm_system": "System policy: {state}",
    "perm_system_none": "none",
    "perm_system_cap": "{path} (max mode: {max})",
    "perm_need_tty": "Raising permissions needs an interactive terminal. Nothing changed.",
    "perm_exceeds_system": 'The system policy ({path}) caps the mode at "{max}". Nothing changed.',
    "perm_warn": 'You are about to let the AI and the CLI use mode "{mode}": {what}',
    "perm_what_exec": "start, stop, pause and snapshot VMs.",
    "perm_what_full": "everything, including future destructive actions.",
    "perm_confirm": 'Type "{mode}" to confirm',
    "perm_cancelled": "Cancelled. Nothing changed.",
    "perm_done": "Ceiling is now: {mode}",
    "perm_same": "Ceiling already is: {mode}",
    # --- doctor ---
    "doctor_ok": "OK",
    "doctor_ko": "PROBLEM",
    "doctor_warn": "WARN",
    "doctor_skip": "--",
    "doctor_provider_ok": "{name}: {path}{extra}",
    "doctor_provider_missing": "{name}: not found (optional)",
    "doctor_experimental": " (experimental: not validated on real hardware)",
    "doctor_policy_loaded": "system policy: {path} (max mode: {max})",
    "doctor_policy_none": "system policy: none (create {path} to lock limits from an administrator account)",
    "doctor_policy_writable": "system policy is writable by your account: it is not a real lock until write access is restricted",
    # --- installateur ---
    "inst_tagline": "Universal virtualization MCP with Code Mode",
    "inst_step_system": "System",
    "inst_step_hyp": "Hypervisors",
    "inst_step_vms": "Your virtual machines",
    "inst_step_perm": "Permissions",
    "inst_step_conf": "Configuration and self-test",
    "inst_detect": "Detecting hypervisors...",
    "inst_col_hyp": "Hypervisor",
    "inst_col_status": "Status",
    "inst_not_found": "not found",
    "inst_soon": "support coming",
    "inst_detected_soon": "detected (support coming)",
    "inst_vms_found": "{n} found",
    "inst_vms_none": "No VM found (the configuration will still be created).",
    "inst_vms_errors": "Could not read: {names}",
    "inst_col_n": "#",
    "inst_col_prov": "Provider",
    "inst_col_vm": "VM",
    "inst_col_state": "State",
    "inst_ask_lang": "Language",
    "inst_ask_visible": "VMs the AI may see: all or choose?",
    "inst_ask_visible_nums": "Numbers of the VMs the AI may see (e.g. 1,3)",
    "inst_ask_protect": "VMs to protect read-only, even in full mode (numbers, empty = none)",
    "inst_bad_numbers": "Invalid numbers, please try again.",
    "inst_modes_title": "Permission modes",
    "inst_mode_read": "read-only: list and inspect (recommended)",
    "inst_mode_exec": "+ start, graceful stop, pause, snapshots",
    "inst_mode_full": "reserved for destructive actions (none exposed yet)",
    "inst_ask_mode": "Ceiling for the AI and the CLI",
    "inst_overwrite": "Configuration already exists ({path}). Overwrite?",
    "inst_config_written": "Configuration written: {path}",
    "inst_config_kept": "Configuration kept: {path}",
    "inst_selftest_ok": "Self-test passed: MCP server starts, Code Mode runs a script, {n} VM(s) visible",
    "inst_selftest_ko": "Self-test failed: {detail}",
    "inst_snippet_title": "Add this to your MCP client (e.g. VS Code mcp.json)",
    "inst_snippet_saved": "Also saved to: {path}",
    "inst_next_title": "Next steps",
    "inst_next_body": "vmloom doctor                 check everything\nvmloom list                   list your VMs\nvmloom start \"VM\" --dry-run   preview without running\nvmloom permissions --set exec   let the AI act (asks for confirmation)",
    # --- désinstallation ---
    "uninst_nothing": "Nothing to remove.",
    "uninst_list": "These files will be removed (your VMs are never touched):",
    "uninst_audit_kept": "The audit log is kept (use --purge to remove it too).",
    "uninst_confirm": "Remove these files?",
    "uninst_done": "Removed. To remove the program itself: pip uninstall vmloom  (or: uv tool uninstall vmloom)",
}

_FR = {
    "vm_unknown": 'VM inconnue "{vm}". Utilisez d\'abord vm_list.',
    "vm_unknown_cli": 'VM inconnue "{vm}". Lancez "vmloom lister" pour voir les noms (mettez des guillemets si le nom contient des espaces).',
    "vm_ambiguous": 'La VM "{vm}" existe à plusieurs endroits ({where}) ; utilisez "fournisseur:nom".',
    "state_required": '"{vm}" doit être {required} pour {action} (état actuel : {state}).',
    "force_required": 'L\'action "{action}" est brutale : passez force=true pour confirmer.',
    "policy_level": 'Refusé : "{tool}" exige le niveau "{need}", le niveau effectif pour "{vm}" est "{have}". '
                    'Un humain peut le monter avec : vmloom permissions --set {need}',
    "policy_vm": 'Refusé : la VM "{vm}" n\'est pas dans la liste autorisée.',
    "policy_rate": "Refusé : trop de modifications (limite {limit} par minute). Patientez puis réessayez.",
    "not_supported": 'Le fournisseur "{provider}" ne gère pas "{capability}".',
    "provider_unavailable": 'Le fournisseur "{provider}" n\'est pas disponible ou pas activé.',
    "provider_unknown": 'Fournisseur inconnu "{provider}".',
    "no_provider": "Aucun hyperviseur disponible. Lancez \"vmloom diagnostic\".",
    "no_snapshots": "Aucun instantané.",
    "tool_missing": 'Exécutable introuvable : "{bin}". Lancez "vmloom diagnostic".',
    "exec_failed": "Commande échouée (code {code}) : {detail}",
    "mode_exceeds": 'Le mode demandé "{requested}" dépasse le plafond autorisé "{ceiling}". '
                    'Seul un humain peut le monter : lancez "vmloom permissions --set {requested}" dans un terminal.',
    "mode_invalid": 'Mode invalide "{mode}" (utilisez read, exec ou full).',
    "invalid_name": 'Nom invalide "{name}" : 1 à 64 caractères, lettres, chiffres, espace, . _ : ( ) -, sans commencer par "-".',
    "system_policy_invalid": "Le fichier de politique système est invalide ({path}) : {detail}. Démarrage refusé.",
    "cli_list": "Lister les machines virtuelles",
    "cli_info": "Détails d'une VM",
    "cli_start": "Démarrer une VM",
    "cli_stop": "Arrêter une VM (proprement par défaut)",
    "cli_snapshots": "Lister les instantanés d'une VM",
    "cli_snapshot": "Créer un instantané",
    "cli_doctor": "Vérifier l'installation et la configuration",
    "cli_init": "Installateur interactif : détecte les hyperviseurs, crée la configuration",
    "cli_uninstall": "Supprimer les fichiers de configuration de vmloom (ne touche jamais à vos VM)",
    "cli_serve": "Lancer le serveur MCP (stdio)",
    "cli_perms": "Afficher les permissions ; --set change le plafond (le monter exige un terminal)",
    "cli_audit": "Afficher les dernières entrées du journal d'audit",
    "opt_dry": "Afficher la commande sans l'exécuter",
    "opt_force": "Confirmer une action brutale",
    "opt_headless": "Démarrer sans fenêtre",
    "opt_set": "Nouveau plafond : read, exec ou full",
    "dry_title": "Simulation, rien n'a été exécuté :",
    "no_config_hint": 'Aucune configuration. Lancez "vmloom installer" (ou "vmloom init").',
    "perm_show_ceiling": "Plafond (config) : {ceiling}   Effectif maintenant : {mode}",
    "perm_system": "Politique système : {state}",
    "perm_system_none": "aucune",
    "perm_system_cap": "{path} (mode max : {max})",
    "perm_need_tty": "Monter les permissions exige un terminal interactif. Rien n'a changé.",
    "perm_exceeds_system": 'La politique système ({path}) limite le mode à "{max}". Rien n\'a changé.',
    "perm_warn": 'Vous allez autoriser le mode "{mode}" pour l\'IA et la CLI : {what}',
    "perm_what_exec": "démarrer, arrêter, mettre en pause et créer des instantanés de VM.",
    "perm_what_full": "tout, y compris les futures actions destructrices.",
    "perm_confirm": 'Tapez "{mode}" pour confirmer',
    "perm_cancelled": "Annulé. Rien n'a changé.",
    "perm_done": "Le plafond est maintenant : {mode}",
    "perm_same": "Le plafond est déjà : {mode}",
    "doctor_ok": "OK",
    "doctor_ko": "PROBLÈME",
    "doctor_warn": "ATTENTION",
    "doctor_skip": "--",
    "doctor_provider_ok": "{name} : {path}{extra}",
    "doctor_provider_missing": "{name} : introuvable (optionnel)",
    "doctor_experimental": " (expérimental : non validé sur du matériel réel)",
    "doctor_policy_loaded": "politique système : {path} (mode max : {max})",
    "doctor_policy_none": "politique système : aucune (créez {path} pour verrouiller les limites depuis un compte administrateur)",
    "doctor_policy_writable": "la politique système est modifiable par votre compte : ce n'est pas un vrai verrou tant que l'écriture n'est pas restreinte",
    "inst_tagline": "MCP universel de virtualisation avec Code Mode",
    "inst_step_system": "Système",
    "inst_step_hyp": "Hyperviseurs",
    "inst_step_vms": "Vos machines virtuelles",
    "inst_step_perm": "Permissions",
    "inst_step_conf": "Configuration et auto-test",
    "inst_detect": "Détection des hyperviseurs...",
    "inst_col_hyp": "Hyperviseur",
    "inst_col_status": "Statut",
    "inst_not_found": "introuvable",
    "inst_soon": "support à venir",
    "inst_detected_soon": "détecté (support à venir)",
    "inst_vms_found": "{n} trouvée(s)",
    "inst_vms_none": "Aucune VM trouvée (la configuration sera quand même créée).",
    "inst_vms_errors": "Lecture impossible : {names}",
    "inst_col_n": "#",
    "inst_col_prov": "Fournisseur",
    "inst_col_vm": "VM",
    "inst_col_state": "État",
    "inst_ask_lang": "Langue",
    "inst_ask_visible": "VM visibles par l'IA : toutes ou choisir ?",
    "inst_ask_visible_nums": "Numéros des VM visibles par l'IA (ex. 1,3)",
    "inst_ask_protect": "VM à protéger en lecture seule, même en mode full (numéros, vide = aucune)",
    "inst_bad_numbers": "Numéros invalides, réessayez.",
    "inst_modes_title": "Modes de permission",
    "inst_mode_read": "lecture seule : lister et inspecter (recommandé)",
    "inst_mode_exec": "+ démarrer, arrêt propre, pause, instantanés",
    "inst_mode_full": "réservé aux actions destructrices (aucune exposée pour l'instant)",
    "inst_ask_mode": "Plafond pour l'IA et la CLI",
    "inst_overwrite": "La configuration existe déjà ({path}). Écraser ?",
    "inst_config_written": "Configuration écrite : {path}",
    "inst_config_kept": "Configuration conservée : {path}",
    "inst_selftest_ok": "Auto-test réussi : le serveur MCP démarre, le Code Mode exécute un script, {n} VM visible(s)",
    "inst_selftest_ko": "Auto-test échoué : {detail}",
    "inst_snippet_title": "À ajouter dans votre client MCP (ex. mcp.json de VS Code)",
    "inst_snippet_saved": "Aussi enregistré dans : {path}",
    "inst_next_title": "Étapes suivantes",
    "inst_next_body": "vmloom diagnostic              tout vérifier\nvmloom lister                  lister vos VM\nvmloom demarrer \"VM\" --dry-run  simuler sans exécuter\nvmloom permissions --set exec  laisser l'IA agir (demande confirmation)",
    "uninst_nothing": "Rien à supprimer.",
    "uninst_list": "Ces fichiers vont être supprimés (vos VM ne sont jamais touchées) :",
    "uninst_audit_kept": "Le journal d'audit est conservé (--purge pour le supprimer aussi).",
    "uninst_confirm": "Supprimer ces fichiers ?",
    "uninst_done": "Supprimé. Pour retirer le programme lui-même : pip uninstall vmloom  (ou : uv tool uninstall vmloom)",
}

MESSAGES: dict[str, dict[str, str]] = {"en": _EN, "fr": _FR}

# Alias de commandes : nom canonique (anglais) -> alias français
ALIASES: dict[str, list[str]] = {
    "list": ["lister"],
    "info": ["infos"],
    "start": ["demarrer", "démarrer"],
    "stop": ["arreter", "arrêter"],
    "snapshots": ["instantanes", "instantanés"],
    "pause": [], "resume": ["reprendre"], "save": ["sauver"],
    "collect": ["collecter"], "collect-scripts": ["scripts-collecte"], "import": ["importer"],
    "doctor": ["diagnostic"],
    "init": ["installer"],
    "uninstall": ["desinstaller", "désinstaller"],
    "validate": ["valider"],
    "trial": ["essai"],
    "guide": ["aide"],
    "health": ["sante", "santé"],
    "explain": ["expliquer"],
    "logs": ["traces"],
    "serve": ["serveur"],
    "permissions": [],
    "audit": ["journal"],
}

STATE_LABELS = {
    "fr": {"running": "en marche", "poweroff": "éteinte", "paused": "en pause",
           "saved": "sauvegardée", "aborted": "interrompue"},
    "en": {},
}


def detect_lang(explicit: str | None = None) -> str:
    cand = explicit or os.environ.get("VMLOOM_LANG")
    if not cand:
        try:
            cand = (locale.getlocale()[0] or "")[:2]
        except Exception:
            cand = ""
    return "fr" if str(cand).lower().startswith("fr") else "en"


def t(key: str, lang: str = "en", **params) -> str:
    table = MESSAGES.get(lang, MESSAGES["en"])
    text = table.get(key) or MESSAGES["en"].get(key, key)
    try:
        return text.format(**params)
    except Exception:
        return text


def state_label(state: str | None, lang: str) -> str:
    if not state:
        return "?"
    return STATE_LABELS.get(lang, {}).get(state, state)

_EN.update({
    "cli_validate": "Run verification checks on real hypervisors and write an anonymized report",
    "val_phase_live": "Live test: a throwaway VM is created and driven by vmloom itself",
    "val_live_plan": "Throwaway VMs that WILL be created, driven, then deleted: {vms}",
    "val_live_confirm": "Type {word} to continue",
    "val_zip": "One file to send (anonymized): {path}",
    "val_title": "vmloom verification",
    "val_out": "Reports folder: {path}",
    "val_phase_passive": "Read-only checks (nothing is changed)",
    "val_phase_active": "Active checks on throwaway test VMs",
    "val_no_hyp": "No hypervisor found on this machine.",
    "val_plan": "These actions WILL be performed, only on VMs matching \"{pattern}\":",
    "val_plan_line": "  {provider}: {vm} -> start, snapshot, pause/resume, graceful stop (force if needed)",
    "val_confirm": "Run these actions now?",
    "val_no_test_vm": "No VM named \"{pattern}\" for {provider}: create a small throwaway VM with that name to test actions.",
    "val_active_skipped": "Active phase skipped (needs an interactive confirmation or --yes).",
    "val_bad_pattern": "The test pattern must start with \"vmloom-test\" (safety).",
    "val_summary": "Result: {ok} ok, {warn} warning(s), {ko} failure(s), {skip} skipped",
    "val_saved": "Report saved: {path}",
    "val_send": "Send ONLY the folder \"a-envoyer\" (anonymized). The folder \"prive\" maps aliases to your real VM names: do NOT send it.",
    "val_review": "Please read the report before sending it.",
})
_FR.update({
    "cli_validate": "Lancer des vérifications sur de vrais hyperviseurs et écrire un rapport anonymisé",
    "val_phase_live": "Test réel : une VM jetable est créée puis pilotée par vmloom lui-même",
    "val_live_plan": "VM jetables qui VONT être créées, pilotées puis supprimées : {vms}",
    "val_live_confirm": "Tapez {word} pour continuer",
    "val_zip": "Le seul fichier à envoyer (anonymisé) : {path}",
    "val_title": "Vérification vmloom",
    "val_out": "Dossier des rapports : {path}",
    "val_phase_passive": "Vérifications en lecture seule (rien n'est modifié)",
    "val_phase_active": "Vérifications actives sur des VM de test jetables",
    "val_no_hyp": "Aucun hyperviseur trouvé sur cette machine.",
    "val_plan": "Ces actions VONT être exécutées, uniquement sur les VM nommées \"{pattern}\" :",
    "val_plan_line": "  {provider} : {vm} -> démarrer, snapshot, pause/reprise, arrêt propre (forcé si besoin)",
    "val_confirm": "Lancer ces actions maintenant ?",
    "val_no_test_vm": "Aucune VM nommée \"{pattern}\" pour {provider} : créez une petite VM jetable portant ce nom pour tester les actions.",
    "val_active_skipped": "Phase active ignorée (il faut une confirmation interactive ou --yes).",
    "val_bad_pattern": "Le motif de test doit commencer par \"vmloom-test\" (sécurité).",
    "val_summary": "Résultat : {ok} ok, {warn} avertissement(s), {ko} échec(s), {skip} ignoré(s)",
    "val_saved": "Rapport enregistré : {path}",
    "val_send": "N'envoyez QUE le dossier \"a-envoyer\" (anonymisé). Le dossier \"prive\" fait le lien entre les alias et vos vrais noms de VM : ne l'envoyez PAS.",
    "val_review": "Relisez le rapport avant de l'envoyer.",
})

_EN.update({
    "sandbox_unavailable": "Code Mode sandbox 'monty' is unavailable: {detail}",
    "sb_monty": "Code Mode: Monty sandbox",
    "sb_builtin": "Code Mode: built-in script interpreter (Monty is unavailable here)",
    "sb_why": "Reason: {reason}",
    "sb_hint": "Windows application control (Smart App Control / WDAC) can block monty.exe. vmloom keeps working with its built-in interpreter. To skip this test (and any delay) at startup, set  sandbox: builtin  in config.yaml.",
    "inst_selftest_sb": "Code Mode engine: {sandbox}",
})
_FR.update({
    "sandbox_unavailable": "Le bac à sable Code Mode « monty » est indisponible : {detail}",
    "sb_monty": "Code Mode : bac à sable Monty",
    "sb_builtin": "Code Mode : interpréteur de scripts intégré (Monty est indisponible ici)",
    "sb_why": "Raison : {reason}",
    "sb_hint": "Le contrôle d'application de Windows (Smart App Control / WDAC) peut bloquer monty.exe. vmloom continue avec son interpréteur intégré. Pour ne plus faire ce test au démarrage, mettez  sandbox: builtin  dans config.yaml.",
    "inst_selftest_sb": "Moteur du Code Mode : {sandbox}",
})

_EN.update({
    "cli_client": "Create or remove vmloom's entries in an MCP client file (VS Code, portable .mcp.json)",
    "cli_client_add": "Add vmloom-read / vmloom-exec / vmloom-full to the MCP file",
    "cli_client_remove": "Remove only vmloom's entries from the MCP file",
    "opt_target": "vscode, portable (.mcp.json: Claude Code...), cursor, cursor-global, claude-desktop, gemini, gemini-global, codex, codex-global",
    "opt_dir": "Folder of the project (default: current folder)",
    "client_created": "File created: {path}",
    "client_updated": "File updated: {path}",
    "client_backup": "Backup: {path}",
    "client_entries": "Entries: {names}",
    "client_unreadable": "Could not edit {path} safely ({detail}). Nothing was changed: copy the block below by hand.",
    "client_removed": "Removed {names} from {path}",
    "client_nothing": "No vmloom entry found in {path}.",
    "client_modes_note": "Each entry is capped by your config ceiling: an entry above it refuses to start and tells you to run: vmloom permissions --set <mode>.",
    "inst_step_client": "MCP client file",
    "inst_ask_client": "Create the MCP file automatically? vscode = .vscode/mcp.json | portable = .mcp.json | copy = I copy the block myself",
    "inst_ask_dir": "Project folder where to create it",
    "inst_client_confirm": "Add the 3 entries to {path}? (a backup is made if the file exists)",
    "inst_client_skipped": "No file written. Block to copy:",
})
_FR.update({
    "cli_client": "Créer ou retirer les entrées vmloom dans le fichier MCP d'un client (VS Code, .mcp.json portable)",
    "cli_client_add": "Ajouter vmloom-read / vmloom-exec / vmloom-full dans le fichier MCP",
    "cli_client_remove": "Retirer uniquement les entrées vmloom du fichier MCP",
    "opt_target": "vscode, portable (.mcp.json : Claude Code...), cursor, cursor-global, claude-desktop, gemini, gemini-global, codex, codex-global",
    "opt_dir": "Dossier du projet (défaut : dossier courant)",
    "client_created": "Fichier créé : {path}",
    "client_updated": "Fichier mis à jour : {path}",
    "client_backup": "Sauvegarde : {path}",
    "client_entries": "Entrées : {names}",
    "client_unreadable": "Impossible de modifier {path} en sécurité ({detail}). Rien n'a été changé : copiez le bloc ci-dessous à la main.",
    "client_removed": "{names} retiré(s) de {path}",
    "client_nothing": "Aucune entrée vmloom trouvée dans {path}.",
    "client_modes_note": "Chaque entrée est plafonnée par le plafond de votre config : une entrée au-dessus refuse de démarrer et indique : vmloom permissions --set <mode>.",
    "inst_step_client": "Fichier MCP du client",
    "inst_ask_client": "Créer le fichier MCP automatiquement ? vscode = .vscode/mcp.json | portable = .mcp.json | copy = je copie le bloc moi-même",
    "inst_ask_dir": "Dossier du projet où le créer",
    "inst_client_confirm": "Ajouter les 3 entrées dans {path} ? (une sauvegarde est faite si le fichier existe)",
    "inst_client_skipped": "Aucun fichier écrit. Bloc à copier :",
})

_EN.update({"libvirt_bad_uri": 'Invalid libvirt URI "{uri}" (allowed: qemu:///system, qemu:///session, qemu+ssh://user@host/system, test:///default).'})
_FR.update({"libvirt_bad_uri": 'URI libvirt invalide « {uri} » (autorisées : qemu:///system, qemu:///session, qemu+ssh://user@hôte/system, test:///default).'})

_EN.update({
    "log_missing": "Log file not found: {path}",
    "log_unreadable": "Cannot read the log {path}: {detail}",
    "cli_health": "Check VM health: files, state, disk space, snapshots, disappeared VMs",
    "cli_explain": "Explain an error code (VML-E0xx) or an error message",
    "cli_logs": "Show the last lines of a VM's log (bounded)",
    "health_ok": "No problem found in {n} VM(s).",
    "health_summary": "Checked {n} VM(s): {ok} ok, {warn} warning(s), {ko} problem(s), {unknown} unknown",
    "health_gone": "DISAPPEARED",
    "health_new": "New VM since the last check: {names}",
    "explain_none": "No known issue matches. Keep the exact message and the vm_logs output for support.",
    "explain_fixes": "What to try:",
})
_FR.update({
    "log_missing": "Fichier journal introuvable : {path}",
    "log_unreadable": "Impossible de lire le journal {path} : {detail}",
    "cli_health": "Vérifier la santé des VM : fichiers, état, espace disque, snapshots, VM disparues",
    "cli_explain": "Expliquer un code d'erreur (VML-E0xx) ou un message d'erreur",
    "cli_logs": "Afficher les dernières lignes du journal d'une VM (borné)",
    "health_ok": "Aucun problème trouvé sur {n} VM.",
    "health_summary": "{n} VM contrôlée(s) : {ok} ok, {warn} avertissement(s), {ko} problème(s), {unknown} inconnu(s)",
    "health_gone": "DISPARUE",
    "health_new": "Nouvelle(s) VM depuis le dernier contrôle : {names}",
    "explain_none": "Aucun problème connu ne correspond. Gardez le message exact et la sortie de vm_logs pour obtenir de l'aide.",
    "explain_fixes": "À essayer :",
})

_EN.update({"doctor_kvm": "/dev/kvm missing or not accessible (VML-E017): run  vmloom explain VML-E017"})
_FR.update({"doctor_kvm": "/dev/kvm absent ou inaccessible (VML-E017) : lancez  vmloom expliquer VML-E017"})

_EN.update({"proxmox_bad_url": 'Invalid Proxmox url "{url}" (use https://host[:port]).'})
_FR.update({"proxmox_bad_url": 'URL Proxmox invalide « {url} » (utilisez https://hôte[:port]).'})

_EN.update({
    "guest_no_key": "No vmloom SSH key yet ({path}). Run: vmloom guest prepare \"<VM>\"",
    "guest_bad_target": 'Invalid {what}: "{value}".',
    "guest_probe_public": 'Probe target "{target}" is not a lab address (private IP, single-label name or .lan/.local). Set guest.allow_public_probes: true to allow it.',
    "guest_no_ip": 'No IP address found for "{vm}": the VM must be running with guest tools/agent (or give host explicitly).',
    "guest_no_ssh": "The ssh client was not found. Install OpenSSH client (Windows: optional feature; Linux: openssh-client).",
})
_FR.update({
    "guest_no_key": "Pas encore de clé SSH vmloom ({path}). Lancez : vmloom guest prepare \"<VM>\"",
    "guest_bad_target": '{what} invalide : « {value} ».',
    "guest_probe_public": 'La cible « {target} » n\'est pas une adresse de labo (IP privée, nom sans point ou .lan/.local). Mettez guest.allow_public_probes: true pour l\'autoriser.',
    "guest_no_ip": 'Aucune adresse IP trouvée pour « {vm} » : la VM doit tourner avec les outils/agent invités (ou donnez l\'hôte explicitement).',
    "guest_no_ssh": "Le client ssh est introuvable. Installez le client OpenSSH (Windows : fonctionnalité facultative ; Linux : openssh-client).",
})

_EN.update({
    "plan_invalid": "Invalid plan: {detail}",
    "plan_no_dir": "No data folder: plans need a config file location.",
    "plan_bad_id": 'Invalid identifier "{ident}".',
    "plan_unknown": 'Unknown plan "{ident}".',
    "job_unknown": 'Unknown job "{ident}".',
    "plan_not_pending": 'This plan cannot be applied (status: {status}). One approval = one execution: create and approve a new plan.',
    "plan_not_approved": 'Plan {ident} is not approved. A human must run: vmloom plan approve {ident}',
    "plan_tampered": 'Plan {ident} changed after its approval: refused. Create and approve a new plan.',
    "plan_expired": 'The approval of plan {ident} expired. Approve it again.',
    "job_conflict": 'A plan is already running on "{vm}" (job {job}).',
    "job_cancelled": "Cancelled.",
    "plan_step_failed": "{detail}",
    "cli_plan": "Change plans: the AI prepares, you approve, vmloom applies step by step",
    "plan_approve_warn": 'You are about to approve plan {ident} on "{vm}" ({provider}): {title}',
    "plan_approve_confirm": "Type the plan id to approve",
    "plan_approved": "Approved. It can now be applied once (valid {ttl} s).",
})
_FR.update({
    "plan_invalid": "Plan invalide : {detail}",
    "plan_no_dir": "Pas de dossier de données : les plans ont besoin d'un emplacement de configuration.",
    "plan_bad_id": 'Identifiant invalide « {ident} ».',
    "plan_unknown": 'Plan inconnu « {ident} ».',
    "job_unknown": 'Tâche inconnue « {ident} ».',
    "plan_not_pending": "Ce plan ne peut pas être appliqué (statut : {status}). Une approbation = une exécution : créez et approuvez un nouveau plan.",
    "plan_not_approved": "Le plan {ident} n'est pas approuvé. Un humain doit lancer : vmloom plan approve {ident}",
    "plan_tampered": "Le plan {ident} a changé après son approbation : refusé. Créez et approuvez un nouveau plan.",
    "plan_expired": "L'approbation du plan {ident} a expiré. Approuvez-le à nouveau.",
    "job_conflict": 'Un plan tourne déjà sur « {vm} » (tâche {job}).',
    "job_cancelled": "Annulé.",
    "plan_step_failed": "{detail}",
    "cli_plan": "Plans de changement : l'IA prépare, vous approuvez, vmloom applique pas à pas",
    "plan_approve_warn": 'Vous allez approuver le plan {ident} sur « {vm} » ({provider}) : {title}',
    "plan_approve_confirm": "Tapez l'identifiant du plan pour approuver",
    "plan_approved": "Approuvé. Il peut maintenant être appliqué une fois (valable {ttl} s).",
})

_EN.update({
    "val_vm_not_off": 'VM "{vm}" is {state}: power it off first (the safety snapshot needs it).',
    "val_type_name": 'Type the exact VM name "{vm}" to confirm',
    "val_chosen_note": "Safety: a snapshot is taken FIRST, nothing is deleted, the VM ends powered off.",
    "val_snapshot_note": 'A safety snapshot "{snap}" was left on "{vm}". Delete it in the hypervisor if you do not need it (vmloom never deletes).',
    "cli_trial": "Guided safe test on YOUR OWN VM: snapshot first, then start/pause/resume/stop, left powered off",
    "cli_guide": "Practical guide: which commands to run, in which order, without risk first",
    "cli_skills": "VS Code Copilot skills (/vm-*) that tell the AI how to use vmloom",
    "cli_skills_install": "Write the /vm-* skills into .github/skills (workspace) or ~/.copilot/skills (personal)",
    "pick_vm": "Pick a VM (number)",
    "pick_none": "No powered-off VM found: shut one down first (the test starts it).",
    "skills_done": "Skills written to {dir}: {written}",
    "skills_skipped": "Already present (kept): {skipped}  (use --force to replace)",
    "skills_use": "In VS Code Copilot chat, type / to see them (e.g. /vm-diagnose).",
})
_FR.update({
    "val_vm_not_off": 'La VM « {vm} » est {state} : éteignez-la d\'abord (le snapshot de sécurité l\'exige).',
    "val_type_name": 'Tapez le nom exact de la VM « {vm} » pour confirmer',
    "val_chosen_note": "Sécurité : un snapshot est pris EN PREMIER, rien n'est supprimé, la VM finit éteinte.",
    "val_snapshot_note": 'Un snapshot de sécurité « {snap} » est resté sur « {vm} ». Supprimez-le dans l\'hyperviseur si inutile (vmloom ne supprime jamais).',
    "cli_trial": "Test guidé et sûr sur VOTRE VM : snapshot d'abord, puis démarrer/pause/reprise/arrêt, laissée éteinte",
    "cli_guide": "Guide pratique : quelles commandes lancer, dans quel ordre, sans risque d'abord",
    "cli_skills": "Skills VS Code Copilot (/vm-*) qui expliquent à l'IA comment utiliser vmloom",
    "cli_skills_install": "Écrire les skills /vm-* dans .github/skills (projet) ou ~/.copilot/skills (personnel)",
    "pick_vm": "Choisissez une VM (numéro)",
    "pick_none": "Aucune VM éteinte trouvée : éteignez-en une d'abord (l'essai la démarre).",
    "skills_done": "Skills écrits dans {dir} : {written}",
    "skills_skipped": "Déjà présents (conservés) : {skipped}  (--force pour remplacer)",
    "skills_use": "Dans le chat VS Code Copilot, tapez / pour les voir (ex. /vm-diagnose).",
})

_EN.update({"sb_builtin_chosen": "Code Mode: built-in script interpreter (chosen: sandbox=builtin)"})
_FR.update({"sb_builtin_chosen": "Code Mode : interpréteur de scripts intégré (choisi : sandbox=builtin)"})

_EN.update({"health_incomplete": "Could not check: {names} did not answer (see above). {n} VM(s) checked elsewhere."})
_FR.update({"health_incomplete": "Contrôle incomplet : {names} n'a pas répondu (voir plus haut). {n} VM contrôlée(s) ailleurs."})
_EN["inst_next_body"] = "vmloom guide                  which commands to run, in which order\nvmloom doctor                 check everything\nvmloom trial                  safe guided test on YOUR VM\nvmloom skills install         /vm-* commands for VS Code Copilot\nvmloom permissions --set exec   let the AI act (asks for confirmation)"
_FR["inst_next_body"] = "vmloom guide                  quelles commandes lancer, dans quel ordre\nvmloom diagnostic             tout vérifier\nvmloom essai                  test guidé et sûr sur VOTRE VM\nvmloom skills installer       commandes /vm-* pour VS Code Copilot\nvmloom permissions --set exec   laisser l'IA agir (demande confirmation)"


_EN.update({
    "snapshot_unknown": 'Snapshot "{name}" does not exist on "{vm}". List them first (vmloom snapshot list).',
    "confirm_required": '"{action}" destroys data: pass confirm="{vm}" (the exact VM name) to proceed, or dry_run=true to preview.',
})
_FR.update({
    "snapshot_unknown": 'Le snapshot « {name} » n\'existe pas sur « {vm} ». Listez-les d\'abord (vmloom instantane lister).',
    "confirm_required": '« {action} » détruit des données : passez confirm="{vm}" (le nom exact de la VM) pour continuer, ou dry_run=true pour simuler.',
})


_EN.update({
    "cli_pause": "Pause a running VM", "cli_resume": "Resume a paused VM", "cli_save": "Save the VM state to disk and stop it (resume with start)",
    "cli_snapshot": "Snapshots: list, take, restore, delete", "cli_snapshot_list": "List the snapshots of a VM",
    "cli_snapshot_take": "Take a snapshot (the VM must be powered off for VirtualBox)",
    "cli_snapshot_restore": "DESTRUCTIVE: roll a powered-off VM back to a snapshot (needs mode full)",
    "cli_snapshot_delete": "DESTRUCTIVE: delete one snapshot of a powered-off VM (needs mode full)",
    "opt_yes_destructive": "Skip the typed confirmation (scripts only)",
    "snap_restore_warn": 'Restoring snapshot "{name}" on "{vm}" WILL LOSE everything done in the VM since then.',
    "snap_delete_warn": 'Deleting snapshot "{name}" on "{vm}" cannot be undone.',
    "confirm_type_vm": 'Type the exact VM name "{vm}" to confirm',
    "confirm_need_tty": "A typed confirmation needs a terminal. In a script, add --yes (and mode full).",
})
_FR.update({
    "cli_pause": "Mettre une VM en marche en pause", "cli_resume": "Reprendre une VM en pause",
    "cli_save": "Enregistrer l'état de la VM sur disque et l'arrêter (reprise avec start)",
    "cli_snapshot": "Instantanés : lister, prendre, restaurer, supprimer", "cli_snapshot_list": "Lister les instantanés d'une VM",
    "cli_snapshot_take": "Prendre un instantané (VM éteinte pour VirtualBox)",
    "cli_snapshot_restore": "DESTRUCTIF : ramener une VM éteinte à un instantané (mode full requis)",
    "cli_snapshot_delete": "DESTRUCTIF : supprimer un instantané d'une VM éteinte (mode full requis)",
    "opt_yes_destructive": "Sauter la confirmation tapée (scripts seulement)",
    "snap_restore_warn": 'Restaurer l\'instantané « {name} » sur « {vm} » FAIT PERDRE tout ce qui a été fait dans la VM depuis.',
    "snap_delete_warn": 'Supprimer l\'instantané « {name} » sur « {vm} » est irréversible.',
    "confirm_type_vm": 'Tapez le nom exact de la VM « {vm} » pour confirmer',
    "confirm_need_tty": "Une confirmation tapée demande un terminal. Dans un script, ajoutez --yes (et le mode full).",
})


_EN.update({
    "cli_collect": "Collect REAL data (read-only) from this PC's hypervisors into one folder",
    "cli_collect_scripts": "Write the collector scripts (sh, PowerShell, .bat) for a PC without Python",
    "cli_import": "Import a collected folder: anonymised report, fixtures, compatibility data",
    "opt_collect_out": "Folder where the collection folder is created", "opt_import_folder": "Folder produced by collect / collect.sh / collect.ps1",
    "opt_delete_raw": "Delete the raw (private) folder after a successful import", "opt_yes": "Do not ask for confirmation",
    "collect_plan": "vmloom will ONLY READ the following (nothing is started, stopped or modified):",
    "collect_confirm": "Collect now?", "collect_bad_only": "Unknown hypervisor: {bad}. Choose among: {ok}",
    "collect_done": "Collection finished: {folder}\n  {n} commands ({failed} failed), found: {found}\n  Keep this folder PRIVATE, then run:  vmloom import \"{folder}\"",
    "collect_scripts_done": "Collector scripts written to {out}. Copy the folder to the target PC and run collect.bat (Windows) or sh collect.sh (Linux/macOS) - read-only. Easiest: tout.bat / sh tout.sh runs the collection then the scenario in one go. Or separately: scenario.bat / sh scenario.sh creates and deletes its OWN throwaway VM to capture every VM state (asks for confirmation).",
    "import_delete_warn": 'The raw folder "{folder}" will be DELETED (the anonymised report is kept).',
    "import_done": "Import finished: {out}\n  {n} commands, {failed} failed",
    "import_misses": "  ! {n} command(s) the analyzers wanted were not collected (see rapport.md)",
    "import_send": "Send only the content of: {shared}", "import_raw_deleted": "Raw folder deleted.",
    "bundle_invalid": "This is not a valid collection folder ({detail}).",
    "bundle_schema": "Collection format v{found} is not supported (this vmloom reads v{expected}).",
})
_FR.update({
    "cli_collect": "Collecter des données RÉELLES (lecture seule) des hyperviseurs de ce PC dans un dossier",
    "cli_collect_scripts": "Écrire les scripts de collecte (sh, PowerShell, .bat) pour un PC sans Python",
    "cli_import": "Importer un dossier collecté : rapport anonymisé, fixtures, données de compatibilité",
    "opt_collect_out": "Dossier où créer le dossier de collecte", "opt_import_folder": "Dossier produit par collect / collect.sh / collect.ps1",
    "opt_delete_raw": "Supprimer le dossier brut (privé) après un import réussi", "opt_yes": "Ne pas demander de confirmation",
    "collect_plan": "vmloom va UNIQUEMENT LIRE ce qui suit (rien n'est démarré, arrêté ni modifié) :",
    "collect_confirm": "Collecter maintenant ?", "collect_bad_only": "Hyperviseur inconnu : {bad}. Au choix : {ok}",
    "collect_done": "Collecte terminée : {folder}\n  {n} commandes ({failed} en échec), trouvé : {found}\n  Gardez ce dossier PRIVÉ, puis lancez :  vmloom importer \"{folder}\"",
    "collect_scripts_done": "Scripts de collecte écrits dans {out}. Copiez le dossier sur le PC cible et lancez collect.bat (Windows) ou sh collect.sh (Linux/macOS) - lecture seule. Le plus simple : tout.bat / sh tout.sh lance la collecte puis le scénario en une fois. Ou séparément : scenario.bat / sh scenario.sh crée puis supprime SA PROPRE VM jetable pour capturer tous les états de VM (demande confirmation).",
    "import_delete_warn": 'Le dossier brut « {folder} » va être SUPPRIMÉ (le rapport anonymisé est conservé).',
    "import_done": "Import terminé : {out}\n  {n} commandes, {failed} en échec",
    "import_misses": "  ! {n} commande(s) voulue(s) par les analyseurs n'ont pas été collectées (voir rapport.md)",
    "import_send": "N'envoyez que le contenu de : {shared}", "import_raw_deleted": "Dossier brut supprimé.",
    "bundle_invalid": "Ce n'est pas un dossier de collecte valide ({detail}).",
    "bundle_schema": "Le format de collecte v{found} n'est pas géré (ce vmloom lit la v{expected}).",
})

_EN.update({"import_no_bundle": "No collection folder (manifest.ini) found in {folder}",
            "import_batch_done": "Batch import: {n} collection(s) imported, {skipped} already imported (use --again to redo)",
            "import_batch_zip": "SEND THIS ONE FILE: {zip}",
            "import_batch_private": "Private (never send): {folder}",
            "import_batch_nothing": "Nothing new to import (all collections already imported with this build; use --again).",
            "import_batch_raw": "--delete-raw works on one collection folder at a time, not on a folder of collections.",
            "import_cover_limit": "Known limit - {h}: {names} (cannot be observed with this hypervisor's tools)",
            "import_cover_opp": "Optional - {h}: {names} only if met naturally (cannot be simulated)",
            "import_cover_hyp": "To collect next - hypervisors not seen: {names}",
            "import_cover_states": "To collect next - {h}: VM states not seen yet: {names}"})
_FR.update({"import_no_bundle": "Aucun dossier de collecte (manifest.ini) trouvé dans {folder}",
            "import_batch_done": "Import groupé : {n} collecte(s) importée(s), {skipped} déjà importée(s) (--again pour refaire)",
            "import_batch_zip": "ENVOYEZ CE SEUL FICHIER : {zip}",
            "import_batch_private": "Privé (ne jamais envoyer) : {folder}",
            "import_batch_nothing": "Rien de nouveau à importer (tout est déjà importé avec ce build ; utilisez --again).",
            "import_batch_raw": "--delete-raw ne marche que sur un dossier de collecte à la fois, pas sur un dossier de collectes.",
            "import_cover_limit": "Limite connue - {h} : {names} (non observable avec les outils de cet hyperviseur)",
            "import_cover_opp": "Facultatif - {h} : {names} seulement si rencontré naturellement (non simulable)",
            "import_cover_hyp": "À collecter ensuite - hyperviseurs pas encore vus : {names}",
            "import_cover_states": "À collecter ensuite - {h} : états de VM pas encore vus : {names}"})
