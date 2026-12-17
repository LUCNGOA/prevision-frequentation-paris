# 6. Deployment

- **Une commande** : `./start.sh` (voir `installation_guide.md`).
- **Orchestration** Prefect (worker `serve`) : ingestion 06:00, préparation 06:30, prévision 07:00, entraînement lundi 05:00 (Europe/Paris, `.env`). Retries (2, délais 30 s/120 s), verrou PostgreSQL anti-concurrence, clés métier d'idempotence, **rattrapage** au redémarrage des exécutions du jour manquées.
- **Serving** : prévisions précalculées dans `ml.forecasts`, exposées par l'API FastAPI et le dashboard Streamlit.
- **MLOps** : MLflow (backend PostgreSQL, artefacts MinIO), registre `udip-footfall-7d`, alias `champion`. Le registre PostgreSQL `ml.model_versions` reste la source de vérité si MLflow est arrêté.
- **Promotion** : un nouveau modèle remplace la production seulement s'il bat la meilleure référence et ne dégrade pas la production de plus de 2 % (`decide_promotion`, testée).
- **Monitoring** : Prometheus/Grafana (profil `observability`) ; dérive des données (PSI) distincte de la dégradation de performance (WAPE réalisé vs backtest).
- **CI** : GitHub Actions — lint, tests, reproductibilité v0, audit dépendances, validation Compose, build image.
