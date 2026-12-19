"""VS Code Copilot skills (/vm-*): recipes that tell AI which vmloom tools to chain and which rules to follow.
Format documented by VS Code: .github/skills/<name>/SKILL.md (name = directory name, description, argument-hint)."""
from __future__ import annotations
from pathlib import Path

RULES = {
    "en": "Rules: use vmloom through Code Mode (search -> get_schema -> execute, one script chaining call_tool). Read first. "
          "Never claim success unless a result says status=verified; report completed_unverified honestly. "
          "Never ask for or type passwords. If a call is denied, tell the human which level is needed (vmloom permissions --set <mode>); "
          "do not retry blindly. Show evidence, not guesses.",
    "fr": "Règles : utilisez vmloom via le Code Mode (search -> get_schema -> execute, un script qui enchaîne call_tool). Lisez d'abord. "
          "N'annoncez jamais un succès sans status=verified ; dites honnêtement completed_unverified. "
          "Ne demandez ni ne tapez jamais de mot de passe. Si un appel est refusé, dites à l'humain quel niveau il faut (vmloom permissions --set <mode>) ; "
          "ne réessayez pas à l'aveugle. Montrez des preuves, pas des suppositions.",
}

SKILLS = [
    {"name": "vm-list", "hint": "[hyperviseur]",
     "desc": {"en": "List the VMs of every connected hypervisor with their state. Use for inventory questions.",
              "fr": "Lister les VM de tous les hyperviseurs connectés avec leur état. À utiliser pour les questions d'inventaire."},
     "body": {"en": "1. Call vm_list (optionally provider=<arg>).\n2. Present a table: provider, name, state.\n3. Mention any entry in `errors` with its hint (explain_error).",
              "fr": "1. Appelez vm_list (éventuellement provider=<arg>).\n2. Présentez un tableau : hyperviseur, nom, état.\n3. Signalez toute entrée de `errors` avec son hint (explain_error)."}},
    {"name": "vm-diagnose", "hint": "[nom-de-la-VM] [symptôme]",
     "desc": {"en": "Diagnose VMs read-only: abnormal states, missing files, stale locks, low disk, vanished or stopped VMs, with evidence and confidence.",
              "fr": "Diagnostiquer les VM en lecture seule : états anormaux, fichiers manquants, verrous, disque plein, VM disparues ou arrêtées, avec preuves et confiance."},
     "body": {"en": "1. One script: vm_health (all VMs, or the VM given).\n2. For each problem: vm_logs(errors_only=true) and explain_error on any code.\n3. Report per VM: finding, evidence, confidence, next steps. Change NOTHING.\n4. Offer /vm-change-plan only if a fix needs an action.",
              "fr": "1. Un script : vm_health (toutes les VM, ou celle donnée).\n2. Pour chaque problème : vm_logs(errors_only=true) et explain_error sur chaque code.\n3. Rapport par VM : constat, preuve, confiance, pistes. Ne modifiez RIEN.\n4. Proposez /vm-change-plan seulement si la correction demande une action."}},
    {"name": "vm-power", "hint": "<nom-de-la-VM> start|stop",
     "desc": {"en": "Start or stop a VM safely: preview, graceful first, then verify the resulting state.",
              "fr": "Démarrer ou arrêter une VM en sécurité : aperçu, arrêt propre d'abord, puis vérification de l'état obtenu."},
     "body": {"en": "1. vm_info to read the current state.\n2. Call the action with dry_run=true and show the command.\n3. Run it for real (stop = vm_shutdown, never vm_poweroff unless the human asks and force=true).\n4. Report status: verified / completed_unverified (then re-read with vm_info).",
              "fr": "1. vm_info pour lire l'état actuel.\n2. Appelez l'action avec dry_run=true et montrez la commande.\n3. Exécutez-la (arrêt = vm_shutdown, jamais vm_poweroff sauf demande explicite de l'humain avec force=true).\n4. Rapportez le status : verified / completed_unverified (puis relisez avec vm_info)."}},
    {"name": "vm-snapshot", "hint": "<nom-de-la-VM> <nom-du-snapshot>",
     "desc": {"en": "Take a safety snapshot before a change and confirm it exists.",
              "fr": "Créer un snapshot de sécurité avant un changement et confirmer qu'il existe."},
     "body": {"en": "1. snapshot_list to see what exists.\n2. VirtualBox needs the VM powered off: if it runs, say so and stop.\n3. snapshot_take, then expect status=verified.",
              "fr": "1. snapshot_list pour voir l'existant.\n2. VirtualBox exige la VM éteinte : si elle tourne, dites-le et arrêtez-vous.\n3. snapshot_take, puis attendez status=verified."}},
    {"name": "vm-change-plan", "hint": "<nom-de-la-VM> <objectif>",
     "desc": {"en": "Prepare a change plan (snapshot, change, wait, verify) that a human approves, then apply it step by step.",
              "fr": "Préparer un plan de changement (snapshot, changement, attente, vérification) qu'un humain approuve, puis l'appliquer pas à pas."},
     "body": {"en": "1. Read the VM state (vm_info, vm_health).\n2. plan_create with typed steps: snapshot first, then the change, then wait_state/verify_state. Linux service start/stop/restart steps require exec; service enable/disable and apt package installation require full. Guest entries must be explicitly allowlisted; package plans include a sealed apt simulation. Use on_failure=restore_power. For multiple VMs, pass vm as a list and add the exact listed VM name (provider:name when needed) to every VM-specific step.\n3. Tell the human to run in a terminal: vmloom plan show <id> then vmloom plan approve <id>. You CANNOT approve.\n4. After approval: plan_apply (background=true for long plans) and poll job_status.\n5. Report each step's result; stop at the first failure.",
              "fr": "1. Lisez l'état des VM (vm_info, vm_health).\n2. plan_create avec des étapes typées : snapshot d'abord, puis le changement, puis wait_state/verify_state. Le démarrage/arrêt/redémarrage d'un service Linux demande exec ; enable/disable et l'installation apt demandent full. Les services et paquets doivent être explicitement autorisés ; les plans de paquet scellent une simulation apt. Utilisez on_failure=restore_power. Pour plusieurs VM, passez vm sous forme de liste et indiquez la VM exacte (provider:name si nécessaire) dans chaque étape qui la concerne.\n3. Dites à l'humain de lancer dans un terminal : vmloom plan show <id> puis vmloom plan approve <id>. Vous NE POUVEZ PAS approuver.\n4. Après approbation : plan_apply (background=true pour les plans longs) et interrogez job_status.\n5. Rapportez le résultat de chaque étape ; arrêt au premier échec."}},
    {"name": "vm-inspect", "hint": "<nom-de-la-VM>",
     "desc": {"en": "Look inside a running Linux VM read-only (IPv4/IPv6, interfaces, routes, DNS, disks, failed services, listening ports).",
              "fr": "Regarder à l'intérieur d'une VM Linux en marche, en lecture seule (IPv4/IPv6, interfaces, routes, DNS, disques, services en échec, ports)."},
     "body": {"en": "1. guest_ip, then guest_inspect.\n2. If it fails with a key/SSH error: the VM is not prepared. Call guest_prepare and give the human the steps (they run them inside the VM). Do not try to log in another way.\n3. Summarize facts; flag failed services and unexpected listening ports.",
              "fr": "1. guest_ip, puis guest_inspect.\n2. Si ça échoue sur la clé/SSH : la VM n'est pas préparée. Appelez guest_prepare et donnez les étapes à l'humain (il les lance dans la VM). N'essayez aucune autre connexion.\n3. Résumez les faits ; signalez les services en échec et les ports inattendus."}},
    {"name": "vm-verify-services", "hint": "<VM-client> <service>…",
     "desc": {"en": "Verify services from a client VM with lab-only network probes (dns, tcp, http, ping) and report OK/KO.",
              "fr": "Vérifier des services depuis une VM cliente avec des sondes réseau de labo (dns, tcp, http, ping) et rapporter OK/KO."},
     "body": {"en": "1. One script looping guest_probe over the targets (kind dns/tcp/http/ping).\n2. Targets are restricted to lab addresses by default; a human must explicitly enable guest.allow_public_probes to permit public targets.\n3. Table: target, kind, OK/KO, detail. Stop-and-report on the first critical KO.",
              "fr": "1. Un script qui boucle guest_probe sur les cibles (kind dns/tcp/http/ping).\n2. Par défaut, les cibles sont limitées au labo ; seul un humain peut autoriser les cibles publiques avec guest.allow_public_probes.\n3. Tableau : cible, type, OK/KO, détail. Arrêtez-vous et signalez au premier KO critique."}},
    {"name": "vm-explain-error", "hint": "<message d'erreur ou code VML-E0xx>",
     "desc": {"en": "Explain a hypervisor error message or a VML-E code with causes and fixes.",
              "fr": "Expliquer un message d'erreur d'hyperviseur ou un code VML-E avec causes et pistes."},
     "body": {"en": "1. explain_error(query=<the exact message or code>).\n2. Give cause and fixes in order; say clearly when nothing matches and ask for vm_logs output.",
              "fr": "1. explain_error(query=<le message exact ou le code>).\n2. Donnez la cause et les pistes dans l'ordre ; dites clairement si rien ne correspond et demandez la sortie de vm_logs."}},
]


def render(skill: dict, lang: str) -> str:
    lang = "fr" if lang == "fr" else "en"
    desc = skill["desc"][lang].replace("'", "’")
    return (f"---\nname: {skill['name']}\ndescription: '{desc}'\nargument-hint: '{skill['hint']}'\nuser-invocable: true\n---\n"
            f"# /{skill['name']}\n\n{skill['body'][lang]}\n\n{RULES[lang]}\n")


def install(base: Path, lang: str = "fr", force: bool = False) -> dict:
    """Write .github/skills/<name>/SKILL.md under `base`; never replace an existing skill without --force."""
    written, skipped = [], []
    for sk in SKILLS:
        d = base / sk["name"]
        f = d / "SKILL.md"
        if f.exists() and not force:
            skipped.append(sk["name"])
            continue
        d.mkdir(parents=True, exist_ok=True)
        f.write_text(render(sk, lang), encoding="utf-8")
        written.append(sk["name"])
    return {"dir": str(base), "written": written, "skipped": skipped}
