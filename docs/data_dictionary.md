# Dictionnaire de données (principales tables)

**ops.daily_footfall** (site × jour) : `footfall` somme des canaux de la source prioritaire ; `n_counters`, `expected_counters` ; `is_complete` ; `is_anomaly`, `anomaly_reason` (`site_drop`, `site_spike`, `network_outage`) ; `is_synthetic`.

**analytics.site_day_features** — variables du modèle J+7 :

| Variable | Définition | Disponible à t-7 |
|---|---|---|
| lag7, lag14, lag21, lag28 | fréquentation 7/14/21/28 jours avant | oui |
| lag1 | veille — **analyse seulement** | non (exclue) |
| mean7 / mean28 | moyennes des jours t-13..t-7 / t-34..t-7 | oui |
| same_dow_mean4 | moyenne des 4 mêmes jours de semaine précédents | oui |
| day_of_week, is_weekend, month, doy_sin, doy_cos | calendrier, saisonnalité | oui |
| is_holiday, is_day_before/after_holiday, is_bridge | fériés officiels, ponts dérivés | oui |
| is_school_holiday | vacances zone C | oui |
| temperature_mean, precipitation_sum, wind_speed_max, humidity_mean, cloud_cover_mean | météo : prévision archivée (passé), prévision émise (futur) ; `weather_kind` | oui |
| n_events_1km | événements en cours à < 1 km | oui, mais **désactivée** par défaut (`USE_EVENTS=false`) : la source n'a pas d'historique |
| dist_center_km, nearest_station_m, n_stations_500m, n_velib_500m, arrondissement | géographie statique | oui |
| level | niveau moyen du site sur la fenêtre d'entraînement (normalisation) | oui |

**ml.forecasts** : `origin_day` (dernier jour observé), `target_day`, `horizon` 1-7, `yhat`, `yhat_lower/upper` (intervalle empirique 80 %), `weather_kind`.

**meta.ingestion_history** : un lot = `batch_id`, source, empreinte SHA-256, objet brut MinIO, statut d'ingestion puis de traitement.
