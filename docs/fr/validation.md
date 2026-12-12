# Valider vmloom sur de vraies machines

*[English version](../validation.md)*

Les tests unitaires ne disent pas si un hyperviseur se comporte comme vmloom l'attend. vmloom fournit donc deux moyens de le vérifier sur de vraies machines et de transformer ce qu'il observe en tests de non-régression. Les deux sont **facultatifs**, ne s'exécutent que sur une machine dont le propriétaire est d'accord, et produisent des rapports **anonymisés**.

Pour la version **v0.1.0**, le périmètre de validation pris en charge se limite à **VirtualBox et VMware Workstation/Player**. Les autres fournisseurs sont expérimentaux ; leur test est facultatif et n'étend pas la garantie de prise en charge de v0.1.0.

| | Kit de collecte | `vmloom validate --live` |
|---|---|---|
| Python nécessaire | non (sh, PowerShell ou .bat) | oui (vmloom installé) |
| Ce qui s'exécute | les commandes en lecture seule des éditeurs, puis un scénario sur une VM jetable | les fonctions de vmloom sur une VM jetable |
| Répond à | « que renvoie vraiment cet hyperviseur ? » | « vmloom fait-il la bonne chose avec ? » |
| À utiliser sur | tout PC, y compris celui d'un tiers | vos propres machines de test |

Les deux ne touchent **que** une VM jetable qu'ils créent eux-mêmes (`vmloom-scn-…` ou `vmloom-live-…`, sans disque, quelques Mo) et la suppriment à la fin. Aucune VM existante n'est modifiée.

## A. Kit de collecte (sans Python sur le PC cible)

Construire le kit : `python tools/build_collect_kit.py` (ou `vmloom collecter-scripts`). Il ne contient que des scripts qui utilisent les shells du système et les outils signés des éditeurs ; il fonctionne donc sur les PC avec contrôle d'application Windows.

Sur le PC cible, décompressez le kit (ne lancez rien depuis le zip), puis :

- **Windows** : clic droit sur `tout.bat` → *Exécuter en tant qu'administrateur* (nécessaire pour Hyper-V).
- **Linux/macOS** : `sudo sh tout.sh`.

`tout` lance la collecte en lecture seule puis le scénario (tapez `SCENARIO` une fois pour confirmer). L'avancement s'affiche étape par étape, en français.

Sur votre machine, importez tout ce qui a été collecté :

```bash
python -m vmloom importer "<dossier du kit>/collectes"
```

Dans `imports/`, vous obtenez **`envoi-<date>.zip`** (anonymisé : le seul fichier à partager) et **`prive-<date>/`** (correspondance alias → vrais noms : à ne jamais partager). L'import est incrémental : les collectes déjà importées sont ignorées (`--again` pour refaire). Il rejoue chaque commande enregistrée dans les vrais providers, compare l'état attendu et l'état observé à chaque étape du scénario, et indique les hyperviseurs et états de VM encore jamais vus.

Le kit de collecte est généraliste et peut inclure des fournisseurs expérimentaux. Pour valider uniquement le périmètre pris en charge en v0.1.0 (VirtualBox et VMware), utilisez les commandes `--provider` explicites de la section B.

## B. `vmloom validate --live`

```bash
python -m vmloom valider --live --provider virtualbox  # tapez ESSAI pour confirmer
python -m vmloom valider --live --provider vmware      # lancer séparément pour VMware
```

Lancez une seule commande à la fois sur votre machine de test. vmloom crée une VM jetable avec l'outil de l'hyperviseur sélectionné, puis la pilote avec **ses propres** fonctions : liste, infos, santé, journaux, snapshot, démarrage, pause/reprise, sauvegarde d'état, redémarrage depuis « saved », arrêt, restauration et suppression de snapshot, IP invité, ainsi que les refus de sécurité. Sur VirtualBox, il arrête de force le processus de la VM jetable pour vérifier que vmloom indique `aborted` et sait la redémarrer. Si l'hyperviseur répond autre chose, c'est un avertissement enregistré, pas un échec.

Les fournisseurs expérimentaux peuvent être évalués séparément avec leur option `--provider`, mais leurs résultats ne constituent pas une preuve de prise en charge en v0.1.0.

Résultat : `vmloom-rapports/valider-<date>/envoi.zip` (à partager) et un dossier `prive` (à garder).

Pour contrôler la détection d'IP sur une VM installée : `python -m vmloom valider --vm "Ma VM"`, VM éteinte (un snapshot de sécurité est pris d'abord).

## Après un passage

Vérifiez qu'aucune VM `vmloom-scn-…` ou `vmloom-live-…` ne reste dans votre hyperviseur ; sinon supprimez-la à la main et signalez-le. Ne publiez jamais un dossier `prive` ni `correspondance.json`.
