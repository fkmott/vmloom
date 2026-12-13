# vmloom

Un seul serveur MCP pour VirtualBox et VMware (pris en charge en v0.1.1), avec des adaptateurs expérimentaux pour libvirt/QEMU, Hyper-V et Proxmox ; l'IA ne voit que trois méta-outils au lieu de 26 outils distincts, avec un plafond de permissions que seul un humain peut relever et des résultats marqués `verified`, `completed_unverified` ou `planned`.

<!-- mcp-name: io.github.fkmott/vmloom -->

```bash
pip install vmloom
# Ou lancer sans installation persistante (nécessite uv) :
uvx vmloom
```

[Site web](https://fkmott.github.io/vmloom/) · [English](README.md) · [Documentation](docs/fr/demarrage.md) · [Sécurité](SECURITY.md) · [Journal des changements](CHANGELOG.md)

**Périmètre pris en charge en v0.1.1 (inchangé depuis la v0.1.0) : VirtualBox et VMware Workstation/Player.** Les essais sur machine réelle ont été effectués pour la v0.1.0 avec VirtualBox et VMware Workstation ; VMware Player n'a pas été validé séparément. Les adaptateurs libvirt/QEMU, Hyper-V et Proxmox VE sont expérimentaux et ne sont pas couverts par la garantie de prise en charge ou de compatibilité de la v0.1.1.

[![CI](https://github.com/fkmott/vmloom/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fkmott/vmloom/actions/workflows/ci.yml)
[![Version PyPI](https://img.shields.io/pypi/v/vmloom)](https://pypi.org/project/vmloom/)
[![Versions Python](https://img.shields.io/pypi/pyversions/vmloom)](https://pypi.org/project/vmloom/)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)

## Pourquoi vmloom

- **Code Mode.** L'IA ne voit que trois méta-outils (`search`, `get_schema`, `execute`) et écrit un court script qui enchaîne des outils typés (`vm_list`, `vm_start`, `snapshot_take`, `vm_health`, …). Moins de jetons, moins d'allers-retours, un seul endroit pour appliquer les règles.
- **Sûr par défaut.** Trois modes : `read` (défaut) < `exec` < `full`. Le plafond ne se relève que par un humain, dans un terminal, avec une confirmation tapée. Listes blanches et plafonds par VM, limite de modifications par minute, simulation (`--dry-run`) et journal d'audit.
- **Résultats honnêtes.** Chaque action renvoie `verified`, `completed_unverified` ou `planned`. vmloom n'annonce pas un succès qu'il n'a pas confirmé.
- **Problèmes expliqués.** Contrôles de santé (fichiers manquants, état anormal, verrous, espace disque, snapshots oubliés, VM disparues) avec preuve et niveau de confiance ; 26 erreurs connues des hyperviseurs expliquées en clair (`VML-E001` … `VML-E026`).
- **Bilingue.** La ligne de commande et les messages existent en français et en anglais. Les noms d'outils MCP restent en anglais : c'est le contrat stable avec l'IA.
- **Vérifié sur de vraies machines.** `vmloom validate --live` contrôle vmloom sur de vrais hyperviseurs à l'aide d'une VM jetable et produit des rapports anonymisés.

## Périmètre pris en charge en v0.1.1

vmloom est une **première version** : l'interface peut encore évoluer avant la 1.0. La v0.1.1 conserve le périmètre pris en charge défini en v0.1.0 : seuls les deux premiers hyperviseurs ci-dessous sont pris en charge. Les adaptateurs expérimentaux sont indiqués en toute transparence, sans promesse de compatibilité en production.

| Hyperviseur | Outil | Statut v0.1.1 |
|---|---|---|
| VirtualBox | `VBoxManage` | **Pris en charge et vérifié** sous Windows 11 : cycle de vie complet, y compris l'état *aborted* |
| VMware Workstation / Player | `vmrun` | **Pris en charge** ; Workstation vérifié sous Windows 11, Player non validé séparément. Limites : `vmrun` ne détecte pas *en pause* et ne confirme pas une restauration de snapshot |
| libvirt / QEMU | `virsh` | Expérimental ; partiellement vérifié sous Linux, validation live non exécutée |
| Hyper-V | PowerShell | Expérimental ; partiellement vérifié sous Windows 11 Pro, validation live non exécutée |
| Proxmox VE | API REST (jeton) | Expérimental ; non vérifié sur un vrai serveur |

## Installation

Python 3.12+ est requis. Pour l'expérience prise en charge en v0.1.1 (même périmètre qu'en v0.1.0), utilisez VirtualBox ou VMware Workstation/Player.

```bash
pip install vmloom
vmloom installer       # détecte les hyperviseurs, choisit les VM visibles, fixe le plafond, fait un auto-test
vmloom diagnostic      # vérifie l'installation
```

Pour lancer vmloom sans l'installer de façon permanente (nécessite `uv`) :

```bash
uvx vmloom installer
uvx vmloom diagnostic
```

Pour qu'un client MCP lance vmloom via `uvx`, utilisez la configuration manuelle de [`docs/clients.md`](docs/clients.md), plutôt que de coller le chemin d'interpréteur affiché par `uvx vmloom installer`.

> Sur un PC Windows avec contrôle d'application (Smart App Control), le lanceur non signé `vmloom.exe` peut être bloqué. Utilisez `python -m vmloom …`.

## Démarrage rapide

```bash
python -m vmloom lister --provider virtualbox  # choisir explicitement un hyperviseur pris en charge
python -m vmloom infos "virtualbox:Ma VM"
python -m vmloom demarrer "virtualbox:Ma VM" --dry-run  # montre la commande exacte, n'exécute rien
python -m vmloom sante
python -m vmloom client add --target vscode    # connecte votre outil d'IA (voir docs/clients.md)
```

Si vous avez choisi `uvx`, préfixez les commandes CLI avec `uvx vmloom` (par exemple `uvx vmloom lister --provider virtualbox`). Pour connecter un client, suivez la configuration `uvx` de [`docs/clients.md`](docs/clients.md) au lieu d'exécuter `client add` via `uvx`.

Demandez ensuite à votre assistant : *« Liste mes VM et dis-moi lesquelles semblent en mauvais état. »*

## Connecter un outil d'IA

Une commande écrit l'entrée MCP sans toucher au reste du fichier (une sauvegarde datée est conservée) :

| Outil | Commande |
|---|---|
| VS Code / Copilot | `vmloom client add --target vscode` |
| Claude Code | `vmloom client add --target portable`, ou `claude mcp add` |
| Claude Desktop | `vmloom client add --target claude-desktop` |
| Cursor | `vmloom client add --target cursor` |
| Gemini CLI | `vmloom client add --target gemini` |
| Codex | `vmloom client add --target codex` |

Détails, portées et réserves : [`docs/clients.md`](docs/clients.md).

## Développement

Pour travailler depuis un clone :

```bash
git clone https://github.com/fkmott/vmloom.git
cd vmloom
python -m pip install -e ".[dev]"
python -m pytest -q
```

## Permissions en bref

| Mode | Autorisé |
|---|---|
| `read` (défaut) | lister, inspecter, lire les snapshots, santé, journaux |
| `exec` | + démarrer, arrêt propre, pause/reprise, snapshots ; arrêt brutal avec `force` |
| `full` | + opérations destructrices (restauration/suppression de snapshot, confirmation tapée obligatoire) |

`mode:` dans la configuration est un **plafond**. `VMLOOM_MODE` et `--mode` peuvent seulement le baisser. Modèle complet et limites honnêtes : [`SECURITY.md`](SECURITY.md).

## Documentation

- [Démarrage](docs/fr/demarrage.md)
- [Valider vmloom sur vos machines](docs/fr/validation.md) — essais sur machine réelle de la v0.1.0 limités à VirtualBox et VMware
- [Brancher des outils d'IA](docs/clients.md) · [Hyperviseurs](docs/hypervisors.md) · [Code Mode](docs/code-mode.md) (en anglais)
- [Sécurité](SECURITY.md) · [Feuille de route](ROADMAP.md) · [Contribuer](CONTRIBUTING.md)

## Licence

Apache License 2.0 — voir [`LICENSE`](LICENSE) et [`NOTICE`](NOTICE).
