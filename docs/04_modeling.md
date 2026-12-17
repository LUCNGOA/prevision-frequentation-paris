# 4. Modeling

**Cible** : fréquentation quotidienne d'un site (somme des canaux), horizon 1 à 7 jours ; un modèle global pour tous les sites, cible normalisée par le niveau moyen du site (appris sur l'entraînement uniquement).

| Modèle | Rôle |
|---|---|
| `naive_lag7` | référence : même jour la semaine précédente |
| `seasonal_mean4` | référence : moyenne des 4 mêmes jours de semaine précédents |
| `mean28` | référence : moyenne des 28 derniers jours disponibles |
| `ridge` | linéaire régularisé (variables standardisées) |
| `random_forest` | forêt aléatoire (150 arbres, profondeur 14 — limites mémoire) |
| `hgb` | HistGradientBoosting (gère les valeurs manquantes nativement) |
| `hgb_no_weather`, `hgb_no_calendar` | ablations, pour mesurer l'apport de chaque famille de variables |

**Validation** : backtest temporel glissant, 4 plis de 28 jours. L'entraînement s'arrête 7 jours avant le début de chaque test (écart d'un horizon, aucune fuite). Tous les modèles sont évalués sur les mêmes cases site × jour.

**Sélection et promotion** (`ml/train.py::decide_promotion`) : le meilleur modèle appris est promu seulement s'il bat la meilleure référence et ne dégrade pas la production de plus de 2 %.

**Incertitude** : intervalle empirique à 80 %, calculé à partir des quantiles 10 % et 90 % du rapport réel/prévu observé en backtest, par type de jour.

**Classification secondaire** : niveau faible/moyen/élevé (terciles du site), dérivé de la régression, avec un taux de bon classement.
