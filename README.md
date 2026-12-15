# Prévoir la fréquentation d'un réseau de sites urbains (démo JCDecaux)

Projet personnel de Luc Aimé Ngoa Menye – prévoir à 7 jours la fréquentation de 79 sites parisiens,
les regrouper par usage, et surveiller la dérive du modèle.

## Objectif
Aider une régie d'affichage extérieur à planifier ses campagnes : combien de passants par site, la semaine prochaine ?

## Données
- Open data Paris « Comptage vélo – données compteurs » (opendata.paris.fr), passages quotidiens.
- 113 compteurs → 79 sites exploitables, du 16/11/2025 au 13/12/2026 (13 mois).
- Les compteurs vélo servent de **substitut** à l'audience réelle (que JCDecaux possède et pas moi).
- 6 jours de panne générale supprimés (22/08, 23/09, 04/10, 25/10, 11/12, 12/12 2026).

## Méthode
1. `src/prepare.py` : nettoyage, regroupement des compteurs par site.
2. `src/explore.py` : profils, références simples (« même jour la semaine dernière »…).
3. `src/forecast_lib.py` + `src/model.py` : gradient boosting (HistGradientBoosting), perte absolue,
   variables connues 7 jours avant (retards 7/14/21/28 j, moyennes, jour de semaine, jours fériés, saison).
4. `src/step5.py` : regroupement KMeans (3 groupes), analyse des biais, réentraînement mensuel, alerte de dérive.

## Résultats (test = 60 derniers jours, 79 sites)
| Méthode | Erreur (WAPE) |
|---|---|
| **Modèle complet** | **15,9 %** |
| Modèle sans calendrier | 16,7 % |
| Moyenne des 4 mêmes jours précédents | 17,5 % |
| Même jour la semaine dernière | 17,7 % |
| Moyenne des 28 derniers jours | 22,5 % |

- Jours fériés : 54,8 % → 27,7 % d'erreur. Week-ends : 32,4 % → 25,5 %. Semaine : 15,8 % → 14,9 %.
- Le modèle bat la référence sur 58 sites sur 79.
- Variables les plus utiles : valeur du même jour la semaine précédente, jour de semaine, jours fériés.

## Limites (à dire clairement)
- Seulement 13 mois de données : biais saisonniers (≈ +18 % en août, ≈ −11 % en septembre en test glissant).
- Pas de météo (API gratuite refusée : limite quotidienne).
- Compteurs vélo ≠ audience JCDecaux.
- Alerte de dérive (1,5 × l'erreur normale) trop sensible avec si peu d'historique.

## Pour la suite
Ajouter la météo, 2+ ans d'historique, les événements (grèves, salons), vérifier les pannes de compteurs.

## Reproduire
```
pip install pandas numpy scikit-learn holidays matplotlib requests
python src/download.py
PYTHONPATH=src python src/explore.py
PYTHONPATH=src python src/model.py
PYTHONPATH=src python src/step5.py
```
