# Décisions techniques

| Décision | Raison |
|---|---|
| Mac 8 Go / Docker 5 Go : 3 profils (`core`, `mlops`, `observability`), limites mémoire par service, une seule image applicative | stabilité ; `start.sh` choisit le profil selon la mémoire disponible |
| MinIO : image communautaire `pgsty/minio` (version figée), validée par le propriétaire du projet | l'image officielle `minio/minio` n'est plus publiée ; même API S3 ; remplaçable via `MINIO_IMAGE` |
| Pas d'Elasticsearch ni de Loki | coût mémoire ; journaux via `./logs.sh` et tables `meta.*` |
| Qualité : module léger maison plutôt que Great Expectations | ≈ 250 Mo de dépendances évités ; 7 dimensions couvertes, résultats en base |
| Pas de cAdvisor | métriques de processus exposées par `prometheus_client` |
| MLflow optionnel ; registre PostgreSQL = source de vérité | la plateforme fonctionne en profil `core` ; `MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false` (processus de jobs inutiles, mémoire) |
| Modèle sérialisé en cloudpickle dans MLflow, joblib dans MinIO `models/` | le format skops par défaut refuse les types numpy des estimateurs |
| DVC hors image (`requirements/dvc.in`) | conflits de dépendances boto3 avec MLflow/MinIO |
| Port MLflow 5050, PostgreSQL 5433 | 5000 pris par AirPlay (macOS) ; 5432 souvent déjà utilisé |
| Harmonisation au niveau site, priorité archive > flux > instantané | identifiants de canaux instables entre archive et flux |
| Agrégation par jour de Paris | la v0 agrégeait par jour UTC (décalage d'une à deux heures) |
| Météo historique = prévisions archivées | reproduit l'information réellement disponible au moment de prévoir |
| Requêtes Open-Meteo par fenêtres de 6 mois | une requête de 3 ans expire côté serveur |
| Idempotence : clé métier par flow + verrou consultatif PostgreSQL ; `--force` trace une relance distincte | redémarrages et rattrapages sans doublons |
