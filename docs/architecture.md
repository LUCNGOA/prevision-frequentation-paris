# Architecture

```
Sources publiques ──► connecteurs (retries, quotas, empreinte) ──► MinIO raw/ (immuable)
                                                                     │ parse + contrats
                                                                     ▼
                                    MinIO processed/ ◄──────── PostgreSQL ref · ops
                                                                     │ nettoyage causal, qualité
                                                                     ▼
                         MinIO curated/ ◄── analytics.site_day_features ──► backtest / MLflow
                                                                     │            │
                                                                     ▼            ▼
                                                 FastAPI ◄── ml.forecasts ◄── modèle production
                                                 Streamlit, Prometheus/Grafana
```

**Services (docker-compose.yml)**

| Profil | Service | Image | Limite RAM |
|---|---|---|---|
| core | postgres | postgres:16-alpine | 512 Mo |
| core | minio | pgsty/minio (fork communautaire, voir décisions) | 384 Mo |
| core | prefect-server | udip-app | 640 Mo |
| core | worker (flows planifiés) | udip-app | 1,5 Go |
| core | api | udip-app | 384 Mo |
| core | dashboard | udip-app | 512 Mo |
| mlops | mlflow | udip-app | 512 Mo |
| observability | prometheus, grafana | prom/prometheus, grafana-oss | 256 Mo chacun |

Une seule image applicative (`udip-app`) pour 5 services : une construction, une couche de dépendances partagée.

**Data Lake vs Data Warehouse vs base relationnelle.** Le *Data Lake* (MinIO) stocke des fichiers bruts ou préparés quel que soit leur format, à bas coût, sans schéma imposé à l'écriture. Le *Data Warehouse* (ici les schémas `analytics`/`ml` de PostgreSQL) stocke des données structurées, modélisées pour l'analyse. La *base relationnelle* (PostgreSQL) garantit intégrité (clés, contraintes) et transactions. *Données brutes* = telles que reçues (rejouables) ; *données préparées* = nettoyées, harmonisées, conformes à un contrat.

**Schémas PostgreSQL** : `ref` (sources, sites, compteurs, arrondissements, calendrier, géographie), `ops` (comptages, footfall, météo, événements, stations), `analytics` (features, vues), `ml` (runs, versions, backtests, importance, prévisions, monitoring), `meta` (migrations, ingestion, exécutions, tâches, qualité, checkpoints, alertes). Migrations versionnées : `migrations/*.sql` (somme de contrôle vérifiée).
