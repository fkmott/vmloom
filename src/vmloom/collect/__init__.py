"""Kit de collecte unifié : récolter des données RÉELLES (lecture seule) sur un PC, puis les rejouer chez le créateur.

catalog  -> la liste des commandes de lecture (source unique : collecteur Python, scripts générés et rejeu)
bundle   -> format de dossier v1 (écrit par n'importe quel collecteur, lu par `vmloom import`)
runner   -> collecteur Python (Linux/macOS/Windows avec Python signé)
scripts  -> générateurs sh / PowerShell / .bat (aucun programme non signé lancé sur le PC cible)
replay   -> ReplayExecutor : rejoue les sorties enregistrées dans les VRAIS providers
importer -> `vmloom import` : rapport anonymisé, fixtures, éléments de matrice de compatibilité
"""
