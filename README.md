# Urban Data Intelligence Platform (UDIP)

Plateforme Data de bout en bout pour **prévoir à 7 jours la fréquentation quotidienne de sites urbains parisiens** : ingestion de sources publiques, Data Lake, entrepôt PostgreSQL, qualité des données, Machine Learning suivi, orchestration, API, dashboard et monitoring.

## QUICK START

```bash
git clone https://github.com/LUCNGOA/prevision-frequentation-paris.git
cd prevision-frequentation-paris
./start.sh
```

**Seul prérequis** : Docker Desktop (Compose v2) avec ~5 Go de mémoire. Le premier démarrage télécharge les données et entraîne les modèles (5 à 15 min). Les démarrages suivants prennent moins d'une minute et ne dupliquent aucune donnée.

| Service | URL |
|---|---|
| Dashboard (9 pages) | http://localhost:8501 |
| API (Swagger) | http://localhost:8000/docs |
| Prefect (orchestration) | http://localhost:4200 |
| MinIO (Data Lake) | http://localhost:9001 |
| MLflow (profil `mlops`) | http://localhost:5050 |
| Grafana (profil `observability`) | http://localhost:3000 |

Les identifiants sont générés dans `.env` au premier lancement.

- **Exploitation** : `./stop.sh` · `./restart.sh` · `./status.sh` · `./logs.sh [service]` · `./healthcheck.sh` · `./reset.sh` (⚠️ efface les données).
- **Options** : `./start.sh --core` (minimum), `--all` (+ Prometheus/Grafana), `--demo` (hors ligne, données **synthétiques** signalées partout).

## Ce que fait la plateforme

```
Comptages vélo Paris (flux + archives 2024-2025) · Open-Meteo · jours fériés · vacances zone C · événements · géographie
      │  connecteurs : retries, quotas, cache, lots horodatés, empreinte, ingestion incrémentale
      ▼
MinIO raw/ (immuable) → contrats de données → PostgreSQL (ref/ops) → nettoyage causal + 7 contrôles qualité
      ▼
analytics.site_day_features → backtest temporel (naïf, moyenne saisonnière, Ridge, Random Forest, HGB)
      ▼
MLflow + registre PostgreSQL (champion jamais remplacé par un modèle moins bon) → ml.forecasts J+1..J+7
      ▼
FastAPI · Streamlit · Prometheus/Grafana        — orchestré par Prefect : 06:00 ingestion, 06:30 préparation, 07:00 prévision, lundi entraînement
```

## Ce qu'il faut savoir (honnêteté méthodologique)

- **Aucune donnée JCDecaux.** La fréquentation est approximée par les **comptages vélo** de la Ville de Paris : c'est un flux de mobilité, pas un nombre de piétons ni une audience.
- **Pas de fuite temporelle.** Pour prévoir J+7, le modèle n'utilise que des données disponibles au jour de la prévision (retards ≥ 7 j, `lag1` exclu, backtest avec écart d'un horizon entre entraînement et test, nettoyage causal).
- **Météo.** Pour le passé, on utilise des prévisions archivées et non les observations, pour reproduire les conditions réelles de la prévision.
- **Résultats** : uniquement ceux calculés par la plateforme, visibles dans le dashboard (page *Machine Learning*) et via `GET /model-performance`. Voir `docs/05_evaluation.md`.

## Documentation

CRISP-DM : [`docs/01_business_understanding.md`](docs/01_business_understanding.md) → [`06_deployment.md`](docs/06_deployment.md). Voir aussi [architecture](docs/architecture.md), [dictionnaire de données](docs/data_dictionary.md), [décisions techniques](docs/technical_decisions.md), [installation](docs/installation_guide.md) et [exploitation](docs/operations_guide.md).

## Développement

```bash
docker run --rm -v "$PWD":/app -w /app udip-app:dev pytest     # tests unitaires (hors ligne)
docker run --rm -v "$PWD":/app -w /app udip-app:dev ruff check src tests
bash legacy/reproduce.sh                                          # reproduit les résultats de la v0
```

Structure : `src/udip/` (package), `migrations/` (SQL versionné), `tests/` (unit, integration, e2e), `docker/` (Prometheus, Grafana, Postgres), `legacy/` (v0 du projet, conservée et reproductible), `outputs/` (supports de présentation de la v0).
