# 5. Evaluation

Résultats **réellement calculés** par la plateforme le 17/12/2026 (exécution `train --force`, données réelles) :
- données : 2024-01-01 → 2026-12-14 (archives 2024-2025 + flux courant), 77 sites éligibles ;
- backtest : 4 plis × 28 jours, 7 773 cases site × jour communes à tous les modèles.

| Modèle | WAPE | MAE (passages/j) | Biais |
|---|---|---|---|
| **hgb (promu)** | **11,99 %** | **380** | -2,3 % |
| random_forest | 12,54 % | 398 | -2,6 % |
| ridge | 14,37 % | 456 | -4,4 % |
| naive_lag7 (référence) | 14,91 % | 473 | -1,5 % |
| hgb_no_calendar (ablation) | 15,06 % | 478 | -4,3 % |
| seasonal_mean4 (référence) | 18,93 % | 600 | -3,1 % |
| mean28 (référence) | 23,67 % | 750 | -3,4 % |

**Lecture.**
- Le gradient boosting réduit l'erreur d'environ 20 % par rapport à la meilleure référence (WAPE 14,91 → 11,99).
- L'ablation sans calendrier remonte à 15,06 % : les jours fériés, ponts et vacances portent l'essentiel du gain.
- `hgb_no_weather` = `hgb` dans cette exécution : l'historique météo n'a pas pu être chargé, car Open-Meteo renvoyait HTTP 429 *Too many concurrent requests* le 17/12. L'apport de la météo n'est donc **pas mesuré** ici. Il sera mesuré automatiquement après une ingestion météo réussie (flow de 06:00, puis réentraînement hebdomadaire).
- Biais légèrement négatif : le modèle sous-estime un peu.

Les détails par site, par mois, par type de jour et par pli, l'importance des variables et les prédictions du backtest sont disponibles dans le dashboard (page *Machine Learning*) et via `GET /model-performance`.

**Comparaison avec la v0** : la v0 annonçait une WAPE de 15,90 % sur l'instantané figé, reproduite à l'identique par `legacy/reproduce.sh`. Elle n'est pas directement comparable : autre période, jour UTC, nettoyage non causal. La nouvelle évaluation est plus stricte (écart d'horizon, mêmes cases pour tous les modèles).

**Limites** : comptages vélo ≠ audience ; les événements n'ont pas d'historique (variable désactivée) ; la météo historique provient de prévisions archivées.
