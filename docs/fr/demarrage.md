# Démarrage

*[English version](../getting-started.md)*

## 1. Installer

Python 3.12+ et VirtualBox ou VMware Workstation sont requis. La v0.2.0 prend en charge VirtualBox et VMware Workstation. VMware Player et Fusion sont disponibles comme variantes d'adaptateur, mais n'ont pas été validés séparément et ne sont pas couverts par la garantie de prise en charge. Les adaptateurs libvirt/QEMU, Hyper-V et Proxmox VE restent expérimentaux et ne sont pas couverts par la garantie de prise en charge de la v0.2.0.

```bash
pip install vmloom
vmloom installer       # détecte les hyperviseurs, liste vos VM, choisit celles que l'IA voit
vmloom diagnostic      # confirme hyperviseurs et Code Mode
```

Pour lancer vmloom sans l'installer de façon permanente (nécessite `uv`) :

```bash
uvx vmloom installer
uvx vmloom diagnostic
```

`installer` écrit la configuration, fait un auto-test (serveur MCP et script Code Mode) et affiche le bloc à coller dans votre client MCP. `--yes --plain` pour les scripts.
Il peut aussi détecter des adaptateurs expérimentaux ; leur détection ne les rend pas pris en charge en v0.2.0. Sélectionnez explicitement `virtualbox` ou `vmware` pour piloter des VM.
Si vous avez lancé `installer` avec `uvx`, utilisez la configuration client `uvx` de [Brancher des outils d'IA](../clients.md) au lieu de coller le chemin d'interpréteur affiché.

## 2. Premières commandes (lecture seule, sans risque)

| Commande | Vous devez voir |
|---|---|
| `vmloom lister --provider virtualbox` | VM VirtualBox avec leur état |
| `vmloom infos "virtualbox:Ma VM"` (ou `vmware:Ma VM`) | mémoire, processeurs, cartes réseau, disques |
| `vmloom sante [VM]` | « aucun problème », ou une liste précise |
| `vmloom demarrer "virtualbox:Ma VM" --dry-run` | la commande exacte, **rien n'est lancé** |
| `vmloom guide` | les commandes utiles dans l'ordre, sans risque d'abord |

Mettez des guillemets si le nom contient des espaces. Utilisez `--provider virtualbox` ou `--provider vmware` pour rester dans le périmètre pris en charge en v0.2.0 ; préfixez les noms en double par l'hyperviseur (`virtualbox:Ma VM`).

## 3. Essai guidé sur votre propre VM

```bash
vmloom essai
```

Un test guidé sur **une VM que vous choisissez** : snapshot de sécurité d'abord, puis démarrage, pause, reprise, arrêt, avec confirmation en retapant le nom exact de la VM. Rien n'est supprimé ; la VM finit éteinte ; le snapshot de sécurité reste (supprimez-le dans votre hyperviseur si besoin).

## 4. Laisser une IA l'utiliser

```bash
vmloom client add --target vscode        # ou portable, cursor, claude-desktop, gemini, codex
vmloom permissions --set exec            # vous seul relevez le plafond, dans un terminal
```

Utilisez cet assistant après avoir installé vmloom avec pip : il inscrit l'interpréteur Python courant dans la configuration du client. Avec `uvx`, utilisez la configuration manuelle de [Brancher des outils d'IA](../clients.md). L'assistant crée trois entrées : `vmloom-read`, `vmloom-exec`, `vmloom-full`. Commencez par `vmloom-read`.

## 5. Plans de changement : l'IA propose, vous approuvez

Pour des changements en plusieurs étapes, l'IA prépare un **plan** (étapes typées : snapshot, démarrage, arrêt, attente d'état, vérification…). Vous le relisez et l'approuvez dans un terminal ; l'IA l'applique ensuite pas à pas.

```bash
vmloom plan show <id>
vmloom plan approve <id>          # aucun outil MCP ne peut approuver
```

Chaque étape passe par les permissions, la limite de modifications, l'audit et la vérification d'état ; arrêt au premier échec ; une approbation = une exécution.

## Développement

Pour travailler depuis un clone :

```bash
git clone https://github.com/fkmott/vmloom.git
cd vmloom
python -m pip install -e ".[dev]"
python -m pytest -q
```
