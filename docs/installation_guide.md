# Guide d'installation

**Prérequis** : Git et Docker Desktop (Compose v2). Rien d'autre (ni Python, ni PostgreSQL…).
Recommandé : 5 Go de mémoire alloués à Docker, 5 Go de disque libre.

```bash
git clone https://github.com/LUCNGOA/prevision-frequentation-paris.git
cd prevision-frequentation-paris
./start.sh            # profils choisis selon la mémoire ; --core / --mlops / --all pour forcer
```

`start.sh` vérifie Docker/Compose/mémoire/disque/ports, crée `.env` (secrets aléatoires), construit l'image, démarre l'infrastructure, attend les healthchecks, applique les migrations, crée les buckets, exécute le pipeline (premier lancement : téléchargement + entraînement, 5 à 15 min), démarre API et dashboard puis affiche les URLs.

Hors ligne / démonstration : `./start.sh --demo` (données **synthétiques** clairement signalées).

**Ports** (127.0.0.1) : dashboard 8501, API 8000, Prefect 4200, MinIO 9000/9001, PostgreSQL 5433, MLflow 5050 (5000 est pris par AirPlay sur macOS), Grafana 3000, Prometheus 9090 — modifiables dans `.env`.

**Limites matérielles (Mac 8 Go)** : ne pas lancer d'autres applications lourdes pendant le premier entraînement ; avec moins de 2,4 Go disponibles pour Docker, `start.sh` choisit le profil `core` seul.
