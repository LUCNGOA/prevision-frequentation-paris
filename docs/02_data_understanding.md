# 2. Data Understanding

| Source | Fournisseur | Format | Granularité | Historique | Licence |
|---|---|---|---|---|---|
| Comptage vélo (flux 13 mois) | Ville de Paris | CSV (API ODS) | compteur × heure → jour | 13 mois glissants | ODbL |
| Comptage vélo (archives) | Ville de Paris | ZIP/CSV latin-1 ~2 Go/an | compteur × heure | 2016 → année N-1 | ODbL |
| Météo (prévisions archivées + prévision 9 j) | Open-Meteo | JSON | ville × jour | depuis 2022 | CC BY 4.0 |
| Jours fériés | api.gouv.fr | JSON | jour | 20 ans passés / 5 futurs | Licence Ouverte 2.0 |
| Vacances scolaires zone C | Éducation nationale | JSON | période | depuis 2017 | Licence Ouverte 2.0 |
| Événements « Que faire à Paris » | Ville de Paris | JSON | événement | courant/à venir seulement | ODbL |
| Arrondissements, gares IDFM, stations Vélib' | Paris / IDFM / Vélib' | GeoJSON/JSON | point/polygone | référentiel courant | ODbL / LO 2.0 |

Fiche complète (URL, fréquence, acquisition, limites) : table `ref.data_sources`, page *Sources* du dashboard, `src/udip/sources.py`.

**Constats vérifiés le 17/12/2026 :**
- le flux courant ne garde que 13 mois → l'historique long vient des archives annuelles (2024 et 2025 chargées par défaut, `HISTORY_START`) ;
- un même canal physique peut changer d'identifiant entre archive et flux (`100003096-101003096` ↔ `-353242251`) → harmonisation au **niveau site** ;
- au niveau site, archive et flux concordent (810/820 sites-jours identiques sur 01-10/12/2025, écart 0,13 %) **à condition d'agréger par jour de Paris** ; la v0 agrégeait par jour UTC ;
- l'archive contient des nombres au format « 1 049 » (espace insécable) ;
- la source publie avec 2 à 4 jours de retard ;
- `data/meteo.json` de la v0 était une réponse d'erreur d'API (quota) et non une donnée : supprimé.
