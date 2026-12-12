"""Guide pratique (`vmloom guide`) : quoi lancer, dans quel but, sans risque d'abord."""
GUIDE = {
"fr": """\
GUIDE vmloom : par où commencer

1) VOIR (aucun risque, lecture seule)
   vmloom lister                 vos VM, tous hyperviseurs confondus
   vmloom info "MA VM"           configuration d'une VM
   vmloom sante                  problèmes : fichier manquant, état anormal, VM disparue, disque plein, verrous
   vmloom traces "MA VM" --errors  fin du journal de la VM (erreurs seulement)
   vmloom expliquer VML-E014     comprendre un code d'erreur (ou collez un message brut)

2) ESSAYER SANS RISQUE sur VOTRE VM (pas besoin d'une VM spéciale)
   vmloom essai                  choisit une VM ÉTEINTE, fait un snapshot de sécurité, puis teste
                                 démarrer / pause / reprise / arrêt, et la remet éteinte.
                                 Vous tapez le nom de la VM pour confirmer. Rien n'est supprimé.
   vmloom start "MA VM" --dry-run  montre la commande exacte sans rien lancer

3) AGIR (demande le niveau exec ; le plafond se monte par vous, dans un terminal)
   vmloom permissions --set exec
   vmloom demarrer "MA VM"       puis  vmloom arreter "MA VM"   (aussi : pause, reprendre, sauvegarder)
   vmloom instantane take|restore|delete "MA VM" NOM   (restaurer/supprimer : niveau full + confirmation)
   vmloom plan ...               plans de changement : l'IA prépare, VOUS approuvez, vmloom applique

4) REGARDER DEDANS (VM Linux)
   vmloom guest prepare "MA VM"  crée la clé et vous donne les étapes à faire DANS la VM (compte sans sudo)
   vmloom guest check "MA VM"    vérifie la connexion et résume l'intérieur de la VM

5) AVEC L'IA (VS Code Copilot)
   vmloom installer              ajoute vmloom-read / vmloom-exec / vmloom-full dans .vscode/mcp.json
   vmloom client ajouter --target cursor | claude-desktop | portable   (autres clients IA)
   vmloom skills installer       ajoute /vm-diagnose, /vm-list, /vm-change-plan... dans .github/skills
   Phrases à dire : « Fais un diagnostic de mes VM »  ·  « Que se passe-t-il dans ma VM de test ? »
   « Prépare un plan pour redémarrer Debian avec un snapshot avant » (vous approuverez)

6) EN CAS DE PROBLÈME
   vmloom diagnostic             vérifie l'installation  ·  vmloom valider  produit un rapport anonymisé
""",
"en": """\
vmloom GUIDE: where to start

1) LOOK (no risk, read-only)
   vmloom list                   your VMs, all hypervisors
   vmloom info "MY VM"           a VM's configuration
   vmloom health                 problems: missing file, abnormal state, vanished VM, full disk, locks
   vmloom logs "MY VM" --errors  tail of the VM log (errors only)
   vmloom explain VML-E014       understand an error code (or paste a raw message)

2) TRY IT SAFELY on YOUR OWN VM (no special VM needed)
   vmloom trial                  picks a POWERED-OFF VM, takes a safety snapshot, then tests
                                 start / pause / resume / stop, and leaves it powered off.
                                 You type the VM name to confirm. Nothing is deleted.
   vmloom start "MY VM" --dry-run  shows the exact command without running it

3) ACT (needs level exec; only YOU raise the ceiling, in a terminal)
   vmloom permissions --set exec
   vmloom start "MY VM"          then  vmloom stop "MY VM"   (also: pause, resume, save)
   vmloom snapshot take|restore|delete "MY VM" NAME   (restore/delete: full level + confirmation)
   vmloom plan ...               change plans: the AI prepares, YOU approve, vmloom applies

4) LOOK INSIDE (Linux VM)
   vmloom guest prepare "MY VM"  creates the key and gives you the steps to run INSIDE the VM (no-sudo account)
   vmloom guest check "MY VM"    checks the connection and summarizes the VM's inside

5) WITH THE AI (VS Code Copilot)
   vmloom init                   adds vmloom-read / vmloom-exec / vmloom-full to .vscode/mcp.json
   vmloom client add --target cursor | claude-desktop | portable   (other AI clients)
   vmloom skills install         adds /vm-diagnose, /vm-list, /vm-change-plan... to .github/skills
   Things to say: "Diagnose my VMs"  ·  "What is happening in my test VM?"
   "Prepare a plan to restart Debian with a snapshot first" (you will approve)

6) WHEN SOMETHING BREAKS
   vmloom doctor                 checks the installation  ·  vmloom validate  produces an anonymized report
""",
}
