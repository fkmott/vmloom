# Valider vmloom sur de vraies machines

*[English version](../validation.md)*

Les tests unitaires ne confirment pas le comportement d'un hyperviseur sur votre machine. `validate` exécute des vérifications en lecture seule sur les fournisseurs configurés et enregistre un rapport anonymisé. Le mode facultatif `--live` crée aussi une petite VM temporaire pour vérifier les opérations de vmloom.

En **v0.1.1**, le périmètre pris en charge reste **VirtualBox et VMware Workstation/Player**, comme en v0.1.0. Les essais sur machine réelle ont été effectués pour la v0.1.0 avec VirtualBox et VMware Workstation ; VMware Player n'a pas été validé séparément. Les autres fournisseurs restent expérimentaux et n'étendent pas la garantie de prise en charge de la v0.1.1.

## Vérifications en lecture seule

```bash
python -m vmloom validate
python -m vmloom validate --provider virtualbox
```

La commande liste les VM configurées, vérifie leurs informations et instantanés, contrôle leur état de santé et simule les opérations prises en charge sans modifier leur état. Les rapports sont enregistrés dans `vmloom-rapports/valider-<date>/reports/`, ainsi que dans `report.zip`.

Pour vérifier une VM installée et lancer un essai actif facultatif, utilisez `--vm`. Une confirmation est requise et l'instantané de sécurité est conservé :

```bash
python -m vmloom validate --vm "Ma VM"
```

## Vérifications en direct

```bash
python -m vmloom validate --live --provider virtualbox
python -m vmloom validate --live --provider vmware
```

Lancez une seule commande à la fois sur votre machine de test. Après confirmation, vmloom crée une petite VM temporaire avec l'outil du fournisseur sélectionné, puis vérifie la liste, les informations, la santé, les journaux, les instantanés, le démarrage, la pause/reprise, la sauvegarde, le redémarrage depuis l'état sauvegardé, l'arrêt, l'IP invité et les refus de sécurité. La VM temporaire est supprimée à la fin. Avec VirtualBox, l'essai vérifie également la reprise après l'arrêt inattendu du processus de VM. Les observations non prises en charge sont signalées comme avertissements plutôt que comme échecs.

Le rapport ne contient que des résultats anonymisés : aucune sortie brute de commande, association avec les noms réels de VM ou journal d'audit. Après l'essai, vérifiez qu'aucune VM `vmloom-live-…` ne reste dans l'hyperviseur ; si nécessaire, supprimez-la manuellement.
