# Guide d'exploitation

| Commande | Effet |
|---|---|
| `./start.sh` | démarre (idempotent, ne réécrit aucune donnée) |
| `./stop.sh` | arrête tout, **conserve** les volumes |
| `./restart.sh` | arrêt + démarrage |
| `./status.sh` | conteneurs, mémoire, volumes de données |
| `./logs.sh [service]` | journaux (`worker`, `api`…) |
| `./healthcheck.sh` | sonde chaque service (code ≠ 0 si un service CORE est KO) |
| `./reset.sh` | ⚠️ supprime conteneurs **et volumes** après avoir tapé `SUPPRIMER` |

⚠️ `docker compose down -v` et `./reset.sh` suppriment définitivement base, Data Lake, modèles et historiques. `docker compose down` / `./stop.sh` ne les suppriment pas.

**Exécution manuelle** : `docker compose exec worker python -m udip.cli {ingest|prepare|train|forecast|quality|monitor|status} [--force]`, ou `POST /pipeline/run/{flow}` avec l'en-tête `X-API-Key` (`API_KEY` du `.env`).

**Reprise** : lots bruts stockés avant traitement (`processing_status=pending`) ; un lot en échec est retraité jusqu'à 3 fois ; les flows sont protégés par verrou et clé métier ; au redémarrage, le worker rattrape les flows du jour manqués.

**Alertes** : table `meta.alerts`, page *Système*, webhook optionnel `ALERT_WEBHOOK_URL`.

**Versionnement des données (DVC)** : remote MinIO `s3://dvc` ; `dvc repro` exporte le jeu curated puis rejoue le backtest hors ligne (`reports/metrics.json`). DVC s'installe hors image : `pipx install 'dvc[s3]'`.
