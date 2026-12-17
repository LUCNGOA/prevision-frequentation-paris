# Guide complet de maîtrise technique — Urban Data Intelligence Platform (UDIP v1)

**Référence analysée :** branche main, commit a33f184c9aea01b0c40b90a76cd7bac37bd2caa8.  
**Objectif :** comprendre le fonctionnement réel du dépôt, de la collecte des données à leur restitution dans Streamlit, et pouvoir défendre les choix techniques en entretien.

> Ce guide distingue les fonctionnalités présentes dans le code des services effectivement démarrés et des données effectivement disponibles. Les résultats peuvent varier selon les dernières ingestions.

## Comment étudier ce guide

Pour chaque composant, sache répondre à quatre questions : quelle est sa responsabilité, quelles données reçoit-il, quel résultat produit-il, et comment vérifier son fonctionnement ? Les chemins sont relatifs à la racine du dépôt.

# 1. Problème métier et périmètre

UDIP prévoit à sept jours un indicateur quotidien de fréquentation pour des sites urbains parisiens. La cible provient des comptages vélo de la Ville de Paris, agrégés au niveau du site. Le problème ML est une régression supervisée sur des observations site × jour.

**Valeur potentielle pour JCDecaux :** démontrer une chaîne de données reproductible permettant d'anticiper des variations de flux urbains, de comparer des profils de lieux et de préparer des analyses de planification.

**Limite essentielle :** le dépôt ne contient pas de données JCDecaux. Les comptages vélo sont un proxy de mobilité. Ils ne mesurent ni les piétons, ni les personnes exposées à un mobilier, ni une audience publicitaire. Toute transposition à un usage métier exigerait de valider le proxy ou de disposer de données de fréquentation adaptées.

Autres limites à connaître :
- Les données sont quotidiennes : les profils horaires ne sont pas modélisés.
- La publication des comptages présente un retard de l'ordre de 2 à 4 jours ; l'origine de prévision est le dernier jour observé disponible.
- La couverture des sites varie selon les compteurs actifs et la complétude.
- L'agenda événementiel ne constitue pas un historique rétroactif exhaustif.
- Les prévisions météo archivées ne sont pas nécessairement identiques aux prévisions qui auraient réellement été disponibles à J+7.
- L'état des sources varie selon les exécutions. La capture du Dashboard partagée le 17/12/2026 affichait 9 sources réelles OK sur 12 et un contrôle qualité en échec.

**Pitch possible :** « J'ai construit une plateforme de prévision de flux urbains à sept jours à partir de données ouvertes. Les comptages vélo servent de proxy de mobilité, pas de mesure de piétons ou d'audience publicitaire. Le projet démontre une chaîne Data reproductible ; une application JCDecaux nécessiterait de valider le proxy avec des données métier adaptées. »

# 2. Architecture générale

~~~mermaid
flowchart LR
 A["Sources publiques<br/>mobilité, météo, calendrier,<br/>événements, géographie"] --> B["Connecteurs Python"]
 B --> C["MinIO raw immuable"]
 C --> D["Parsing et contrats"]
 D --> E["MinIO processed / Parquet"]
 D --> F["PostgreSQL ref / ops"]
 F --> G["Nettoyage et qualité"]
 G --> H["Features site × jour"]
 H --> I["Scikit-learn / backtest"]
 I --> J["MLflow + registre SQL"]
 J --> K["Prévisions ml.forecasts"]
 K --> L["FastAPI"]
 F --> L
 F --> M["Streamlit, 9 pages"]
 L --> M
 N["Prefect server + worker"] -.-> B
 N -.-> G
 N -.-> I
 O["Prometheus"] --> P["Grafana"]
 L -.-> O
~~~

Le Dashboard ne lit pas les notebooks. Il utilise les fonctions de lecture de src/udip/repository.py, qui interrogent PostgreSQL ; certaines pages interrogent également MinIO, Prefect ou Prometheus. FastAPI utilise le même repository pour exposer les données.

| Technologie | Rôle concret | Fichiers principaux |
|---|---|---|
| Python | Connecteurs, transformations, ML, API, interface et orchestration | src/udip/ |
| Pandas / NumPy | Parsing, nettoyage, agrégations, features et calculs numériques | connectors/, transform/, features.py, ml/ |
| PostgreSQL | Données structurées, relations, historique d'exécution, métriques et prévisions | migrations/, db.py |
| SQLAlchemy / psycopg2 | Connexions, transactions, requêtes paramétrées, upserts | db.py |
| MinIO | Stockage objet raw, processed, curated et artefacts | lake.py |
| Docker Compose | Services, réseaux, ports, volumes et healthchecks | docker-compose.yml |
| scikit-learn | Ridge, Random Forest, HGB, prétraitement et permutation importance | ml/models.py, ml/train.py |
| MLflow | Tracking des expériences et versions/artefacts de modèles | ml/tracking.py |
| Prefect | Flows, tâches, retries et planification | orchestration/flows.py, orchestration/serve.py |
| FastAPI | Endpoints HTTP/JSON et documentation Swagger | api/main.py |
| Streamlit | Interface multipage | dashboard/app.py, dashboard/views/ |
| Prometheus / Grafana | Collecte et visualisation des métriques | metrics_exporter.py, docker/prometheus/, docker/grafana/ |
| DVC | Export versionné et backtest hors ligne | dvc.yaml, .dvc/config |
| GitHub Actions | Lint, tests et validations automatisées | .github/workflows/ci.yml |

## Pourquoi MinIO et PostgreSQL ?

MinIO est un stockage objet : il conserve les réponses source et les fichiers analytiques. PostgreSQL est une base relationnelle : il organise les lignes en tables contraintes et permet jointures, filtres et agrégations SQL. Les deux sont complémentaires.

## Docker Compose

Le profil CORE comprend PostgreSQL, MinIO, Prefect server, worker, API et Dashboard. Le profil mlops ajoute MLflow ; le profil observability ajoute Prometheus et Grafana. Les services communiquent sur le réseau Compose par leurs noms de service. Les ports hôtes sont liés à 127.0.0.1. Les volumes nommés conservent les données entre les redémarrages ; une commande de reset ou docker compose down -v peut les effacer.

# 3. Parcours d'une donnée : comptage vélo

1. **Acquisition :** MobilityConnector.fetch() dans src/udip/connectors/mobility.py interroge l'API Open Data de Paris. Les métadonnées des compteurs sont récupérées en JSON ; le flux quotidien est agrégé par compteur et jour local en CSV.
2. **Réponse :** le connecteur retourne des FetchResult contenant le dataset, le payload, le format, le type MIME et les paramètres de requête.
3. **Stockage brut :** ingestion.ingest() appelle store_batch(). Le contenu est haché en SHA-256. Un contenu identique peut être marqué no_new_data. Sinon, le payload est stocké dans MinIO raw avec un chemin unique par source, dataset, date et batch.
4. **Traçabilité :** meta.ingestion_history conserve source, dataset, statut, clé objet, empreinte, volume, nombre de lignes, paramètres et statut de traitement.
5. **Parsing :** process_pending() relit le raw, appelle connector.parse(), applique les contrats de src/udip/contracts.py et construit des DataFrames.
6. **Processed :** les DataFrames harmonisés sont écrits en Parquet dans MinIO processed.
7. **Chargement SQL :** le connecteur appelle load(). Pour la mobilité, load_mobility() alimente ref.sites, ref.counters et ops.counter_daily par upsert.
8. **Harmonisation :** src/udip/transform/mobility.py construit ops.daily_footfall au niveau site × jour, avec complétude et détection d'anomalies.
9. **Features :** features.build_and_persist() assemble retards, calendrier, météo, géographie et événements, puis écrit analytics.site_day_features et un export Parquet dans curated.
10. **Modèle :** ml/train.py entraîne et compare les modèles ; ml/forecast.py produit les prévisions enregistrées dans ml.forecasts.
11. **Restitution :** repository.py lit PostgreSQL ; FastAPI expose des endpoints et Streamlit affiche les résultats.

## Connecteurs et formats

Les connecteurs partagent une interface dans src/udip/connectors/base.py : fetch, parse et load. Les familles comprennent mobilité, météo, calendrier, événements, géographie et connecteurs hors ligne. Les métadonnées descriptives des sources sont dans src/udip/sources.py ; les contrats sont dans src/udip/contracts.py ; les appels HTTP communs sont dans src/udip/http.py.

Les archives mobilité sont volumineuses : parse_archive_zip() lit le CSV par chunks de 250 000 lignes pour limiter la mémoire. Le code documente des identifiants de canaux qui peuvent changer entre archive et flux courant. La consolidation se fait au niveau site ; la priorité de source est archive > flux courant > instantané.

## Fiabilité et reprise

- Les objets raw sont immuables et identifiés par batch UUID et empreinte SHA-256.
- Les chargements SQL utilisent des clés uniques et des upserts.
- Les lots en attente ou échoués peuvent être retraités, avec un maximum de tentatives de traitement.
- Prefect ajoute des retries au niveau des tâches.
- Les clés métier et verrous consultatifs PostgreSQL évitent des exécutions concurrentes ou répétées.

Retry signifie retenter après une erreur transitoire. Idempotence signifie qu'une répétition ne crée pas de doublons ni d'effet métier incorrect. Un checkpoint mémorise un point d'avancement.

# 4. PostgreSQL et MinIO

La migration principale est migrations/001_init.sql ; les vues sont dans migrations/002_views.sql.

| Schéma SQL | Rôle | Tables représentatives |
|---|---|---|
| ref | Référentiels | data_sources, sites, counters, geographic_features, calendar_days, arrondissements |
| meta | Traçabilité, exécutions, qualité | ingestion_history, pipeline_runs, task_runs, data_quality_results, checkpoints, alerts |
| ops | Données opérationnelles | counter_daily, daily_footfall, weather, events, transport_stations |
| analytics | Features analytiques | site_day_features |
| ml | Entraînement, modèles, métriques, prévisions | training_runs, model_versions, backtest_metrics, backtest_predictions, feature_importance, forecasts, monitoring |

Relations importantes :
- ref.counters.site_id référence ref.sites.site_id.
- ops.counter_daily a une clé composite counter_id + day.
- ops.daily_footfall et analytics.site_day_features ont une clé composite site_id + day.
- ml.forecasts référence une version de modèle et un site, et identifie l'origine et la date cible.

Exemple de requête d'agrégation utilisée dans le même esprit que repository.network_daily():

~~~sql
SELECT f.day, SUM(f.footfall) AS total, COUNT(*) AS n_sites
FROM ops.daily_footfall f
JOIN ref.sites s USING (site_id)
WHERE s.is_eligible AND f.is_complete AND NOT f.is_anomaly
GROUP BY f.day
ORDER BY f.day;
~~~

La vue analytics.v_site_daily joint fréquentation, référentiel, géographie, calendrier et météo. meta.v_source_status expose l'état des sources ; meta.v_latest_quality expose les derniers contrôles ; ml.v_latest_forecasts expose les prévisions les plus récentes du modèle en production.

db.migrate() applique les migrations une seule fois, enregistre leur checksum SHA-256 et utilise un verrou consultatif pour éviter deux migrations simultanées. Une migration déjà appliquée ne doit pas être modifiée : il faut en créer une nouvelle.

## Zones MinIO

Le module src/udip/lake.py déclare les buckets raw, processed, curated, models, mlflow et dvc.
- raw : réponses sources d'origine, immuables.
- processed : tables parsées/harmonisées, souvent Parquet.
- curated : jeu analytique site × jour et features.
- models : artefacts sérialisés.
- mlflow et dvc : emplacements d'artefacts associés.

Les métadonnées d'objet peuvent inclure source, batch, date d'ingestion, version de traitement et empreinte. PostgreSQL est destiné aux requêtes relationnelles ; MinIO conserve les objets et leur provenance.

# 5. Notebook historique et code de production

Le dépôt contient le notebook historique legacy/notebooks/synthese.ipynb. Les anciens scripts et données de la v0 sont conservés dans legacy/ ; legacy/reproduce.sh sert à reproduire cette version historique.

Ne dis pas que ce notebook alimente directement le Dashboard v1. Le moteur v1 est le package src/udip/. La séparation est la suivante :
- Notebook legacy : trace du travail exploratoire et de la première version.
- Modules Python v1 : connecteurs, transformations, features, modèles, API et interface réutilisables.
- Prefect : déclenche les étapes applicatives via les flows.
- Streamlit : lit les résultats persistés et les restitue.

Un notebook sert à explorer, visualiser et tester des hypothèses. Une logique stabilisée doit devenir une fonction ou un module testable, appelé par le pipeline. Dans cette version, Streamlit ne dépend pas de l'exécution du notebook.

# 6. Les neuf pages Streamlit

## Mécanisme partagé

src/udip/dashboard/app.py déclare la navigation multipage. src/udip/dashboard/common.py fournit cached(), safe(), le formatage et l'avertissement de données synthétiques. cached() appelle dynamiquement une fonction de src/udip/repository.py et conserve le résultat 60 secondes. Les vues utilisent Streamlit et Plotly.

## Page 1 — Executive overview

Fichier : dashboard/views/p1_overview.py. Indicateurs : sites modélisés, sources réelles OK, dernière ingestion, dernière prévision, état général, historique, WAPE, volume prévu, qualité et exécutions échouées. Graphique : réseau observé, moyenne mobile 7 jours et prévisions agrégées.

Sources : repository.overview(), service_health(), network_daily(), forecasts() et alerts(). Le WAPE affiché vient de ml.model_versions.backtest_wape ; il n'est pas recalculé par le graphique. Le nombre de sites vient de ref.sites avec is_eligible=true.

## Page 2 — Sources de données

Fichier : dashboard/views/p2_sources.py. Affiche fournisseur, format, dernier statut, dernier succès, lots, échecs, volumes, enregistrements et caractère synthétique. Les fiches donnent URL, granularité, fréquence, licence, historique, méthode et limites.

Sources : repository.source_status() joint meta.v_source_status et ref.data_sources ; repository.ingestion_history() lit meta.ingestion_history.

## Page 3 — Data engineering

Fichier : dashboard/views/p3_engineering.py. Affiche le schéma du pipeline, les objets MinIO, le nombre de lignes des tables SQL, des aperçus de données, les jours écartés, les contrôles qualité et les traitements.

Sources : lake.zone_summary(), requêtes db.read_df(), repository.data_quality() et repository.pipeline_runs().

## Page 4 — Analyse exploratoire

Fichier : dashboard/views/p4_eda.py. Affiche tendance par site, saisonnalités hebdomadaire et annuelle, analyses météo si suffisamment de données, corrélations, carte géographique et anomalies.

Sources : repository.network_daily(), repository.sites(), analytics.site_day_features, ops.daily_footfall et ref.sites. Une corrélation n'est pas une causalité ; le nombre de sites mesurés varie dans le temps.

## Page 5 — Machine learning

Fichier : dashboard/views/p5_ml.py. Affiche comparaison des modèles, WAPE, biais, nombre de lignes évaluées, performances par type de jour, pli, mois et site, importance par permutation et analyse d'erreurs.

Sources : repository.backtest_metrics(), model_versions(), backtest_predictions() et feature_importance(), alimentées par les tables ml correspondantes. Il faut regarder le nombre n des sous-groupes, en particulier les jours fériés.

## Page 6 — Prévisions

Fichier : dashboard/views/p6_forecast.py. L'utilisateur choisit un site et voit l'origine, le total prévu sur sept jours, les sept derniers jours observés, le modèle, l'historique, les jours écartés et les intervalles.

Sources : repository.forecasts(), sites(), historical() et backtest_predictions(). Les intervalles sont empiriques : quantiles 10 % et 90 % des ratios réel/prévu du backtest, pas une garantie probabiliste.

## Page 7 — MLOps

Fichier : dashboard/views/p7_mlops.py. Présente les versions, statuts candidate/production/rejected/archived, informations d'entraînement et tracking MLflow si disponible. PostgreSQL conserve le registre interne ; le code d'entraînement tolère l'indisponibilité de MLflow.

## Page 8 — Pipelines

Fichier : dashboard/views/p8_pipelines.py. Présente exécutions, statuts, déclencheurs, durées, clés d'idempotence, étapes et prochains horaires.

Sources : meta.pipeline_runs, meta.task_runs et API Prefect via repository.prefect_schedule(). Le suivi persistant SQL et l'interface Prefect sont deux vues complémentaires.

## Page 9 — Système & monitoring

Fichier : dashboard/views/p9_system.py. Présente santé des services, mémoire/CPU si Prometheus est disponible, alertes, fraîcheur, drift PSI et performance réalisée.

Sources : repository.service_health(), Prometheus /api/v1/query, meta.v_source_status, ops.daily_footfall et ml.monitoring. Si Prometheus est absent, la page affiche un repli informatif sur la mémoire du processus Dashboard. Une configuration Grafana présente dans le dépôt ne prouve pas que le profil observability est actuellement démarré.

## Tracer un KPI : exemple du WAPE

1. p1_overview.py appelle safe("overview").
2. dashboard/common.py passe par repository.overview().
3. repository.overview() exécute SELECT backtest_wape FROM ml.model_versions WHERE status='production'.
4. ml/train.py a enregistré la version et les métriques du candidat.
5. ml/metrics.py calcule WAPE pendant le backtest.
6. Streamlit formate la valeur avec fmt_pct() et l'affiche via st.metric().

C'est le parcours à savoir refaire pour chaque indicateur.

# 7. Machine Learning

## Formulation

- Type : régression supervisée.
- Granularité : site × jour.
- Cible : y, fréquentation quotidienne nettoyée.
- Horizon : 7 jours.
- Population : sites éligibles dans ref.sites.
- Les jours incomplets ou anormaux sont exclus de la cible d'entraînement.

## Features — src/udip/features.py

| Famille | Variables | Signification |
|---|---|---|
| Retards | lag7, lag14, lag21, lag28 | Fréquentation du même site 7/14/21/28 jours avant |
| Fenêtres | mean7, mean28, same_dow_mean4 | Moyennes passées, décalées de 7 jours |
| Calendrier | jour semaine, week-end, férié, veille/lendemain, pont, vacances | Informations connues à l'avance |
| Saisonnalité | doy_sin, doy_cos, month | Encodage annuel cyclique et mois |
| Météo | température, pluie, vent, humidité, nuages | Prévision disponible à l'origine |
| Géographie | distance centre, distance station, nombre de stations | Contexte spatial |
| Événements | n_events_1km | Événements dans un rayon de 1 km si activés et disponibles |

lag1 est calculé pour l'analyse mais exclu du modèle : il n'est pas disponible pour tous les jours d'un horizon J+1 à J+7. Pour prévoir t, les features temporelles ne doivent utiliser que des données connues à t-7. Les moyennes mobiles sont donc décalées de sept jours. La météo historique utilise des prévisions archivées et la prévision future utilise une capture météo disponible à la date d'origine, pas l'observation du jour cible.

## Modèles — src/udip/ml/models.py

Le catalogue comprend :
- naive_lag7 : même jour de la semaine précédente.
- seasonal_mean4 : moyenne des quatre mêmes jours de semaine précédents.
- mean28 : moyenne de la fenêtre passée de 28 jours décalée.
- Ridge : régression linéaire régularisée, mise à l'échelle numérique et one-hot du jour.
- Random Forest : ensemble d'arbres avec imputation médiane.
- HistGradientBoostingRegressor (HGB) : gradient boosting histogramme, loss absolute_error.
- Ablations HGB : variantes désactivant des familles de variables.

Les modèles appris utilisent un niveau moyen par site calculé sur la fenêtre d'entraînement. Les variables de volume sont normalisées par ce niveau ; les prédictions sont remises à l'échelle du site. Cela permet à un modèle partagé d'apprendre sur des sites de volumes différents.

## Backtest temporel — src/udip/ml/backtest.py

Le backtest à origine glissante crée plusieurs plis temporels. Pour chaque pli, les cibles d'entraînement s'arrêtent au moins sept jours avant le début du test. Tous les modèles sont évalués sur les mêmes observations site × jour. Le bilan de finalisation rapportait quatre fenêtres de 28 jours ; vérifier la configuration effective avant de citer ce paramètre comme valeur courante.

## Métriques — src/udip/ml/metrics.py

WAPE = somme(|prévu − réel|) / somme(réel) × 100.  
MAE = moyenne(|prévu − réel|).  
RMSE = racine de la moyenne des erreurs au carré.  
Biais (%) = somme(prévu − réel) / somme(réel) × 100.

Le WAPE global pondère davantage les gros volumes. Un WAPE de 12 % ne signifie pas que chaque site a une erreur de 12 %. Il faut examiner les résultats par site, période et type de jour.

Résultats communiqués dans le bilan de finalisation :

| Modèle | WAPE |
|---|---:|
| HGB production | 11,99 % |
| Random Forest | 12,54 % |
| Baseline naïve | 14,91 % |
| HGB sans calendrier (libellé du bilan) | 15,06 % |

Le Dashboard arrondit HGB à 12,0 %. Le gain relatif face à la baseline naïve est environ 19,6 %. Attention : le catalogue nomme l'ablation hgb_no_calendar et sa configuration désactive aussi météo et géographie. Ne pas attribuer tout l'écart au seul calendrier sans vérifier la configuration exacte de l'expérience.

## Promotion

Dans src/udip/ml/train.py, le candidat doit battre la meilleure baseline et ne pas dépasser la performance du champion au-delà de la tolérance configurée. L'artefact est sauvegardé dans MinIO ; métriques, prédictions et versions sont écrites dans PostgreSQL. Un candidat moins bon est rejeté et le champion reste en production.

# 8. MLOps, Prefect et monitoring

MLflow journalise paramètres, métriques et artefacts. Le backend de métadonnées est configuré sur PostgreSQL et le stockage des artefacts sur MinIO dans le profil mlops. Le code d'entraînement intercepte une erreur de tracking : PostgreSQL reste la source de vérité interne.

Prefect orchestre les flows ingestion, préparation, prévision, entraînement et pipeline complet. Les tâches d'ingestion ont deux retries avec délais 30 et 120 secondes. Les erreurs d'une source sont isolées pour que les autres puissent continuer. Le suivi des flows et tasks est également persisté dans PostgreSQL par orchestration/runlog.py.

Le planning nominal documenté dans le README est ingestion à 06:00, préparation à 06:30, prévision à 07:00 et entraînement hebdomadaire le lundi ; les horaires sont configurables dans .env.

Le monitoring stocke les contrôles dans ml.monitoring. Le PSI compare des distributions récentes à une référence. La performance réelle est calculée lorsque les valeurs cibles deviennent disponibles. Une dérive de données n'implique pas automatiquement une baisse de performance : c'est un signal à investiguer.

FastAPI expose /metrics avec compteurs de requêtes et histogrammes de latence. Prometheus collecte les métriques et Grafana les visualise.

# 9. FastAPI, Streamlit et Docker

FastAPI est implémenté dans src/udip/api/main.py et documenté automatiquement dans /docs et /redoc.

Endpoints présents :
- GET /health : santé de PostgreSQL et services.
- GET /sites et GET /sites/{site_id} : référentiel.
- GET /historical-data : historique filtrable.
- GET /forecasts : prévisions.
- GET /model-performance : versions et métriques.
- GET /data-quality : contrôles qualité.
- GET /pipeline-status : exécutions, sources, planning, alertes.
- GET /overview : indicateurs synthétiques.
- POST /pipeline/run/{flow} : déclenchement Prefect protégé par X-API-Key.
- GET /metrics : métriques Prometheus.

Exemple : GET http://localhost:8000/forecasts?site_id=IDENTIFIANT_SITE. La réponse comprend version de modèle, origine, description de l'intervalle et lignes de prévision.

Streamlit lit les résultats persistés ; il ne réentraîne pas le modèle à chaque affichage. Le cache partagé dure 60 secondes.

Compose définit les services, ports, volumes, dépendances et healthchecks. Les scripts racine incluent start.sh, stop.sh, status.sh, logs.sh et healthcheck.sh. Le README indique Dashboard 8501, API 8000, Prefect 4200, console MinIO 9001, MLflow 5050 si profil actif et Grafana 3000 si profil actif. Ne pas utiliser reset.sh pendant une démonstration sans sauvegarde : ce script efface les données.

# 10. Tests et qualité

Tests présents :
- tests/unit/test_api.py : API.
- tests/unit/test_contracts_and_parsers.py : contrats et parseurs.
- tests/unit/test_http.py : HTTP.
- tests/unit/test_transform_features_ml.py : transformations, features et ML.
- tests/conftest.py : fixtures.
- tests/e2e/clean_clone.sh : scénario de démarrage depuis un clone propre.

La configuration pytest exclut par défaut les marqueurs integration et e2e. Le bilan de finalisation rapportait 42 tests unitaires réussis, Ruff sans erreur et un scénario end-to-end depuis un clone propre. Il précisait qu'il n'y avait pas de suite pytest dédiée de tests d'intégration. La CI est définie dans .github/workflows/ci.yml ; le bilan de fusion rapportait quatre vérifications réussies (lint, tests, reproduction v0, validation/construction Docker).

Les contrôles qualité couvrent fraîcheur, complétude, unicité, cohérence, validité, intégrité référentielle et volume. Les résultats sont stockés dans meta.data_quality_results et exposés par meta.v_latest_quality.

# 11. Index des fichiers à maîtriser

| Fichier | Responsabilité |
|---|---|
| src/udip/sources.py | Catalogue des sources, licences et limites |
| src/udip/connectors/base.py | Interface commune des connecteurs |
| src/udip/connectors/mobility.py | Acquisition/parsing comptages vélo |
| src/udip/connectors/weather.py | Météo archivée et prévisions |
| src/udip/contracts.py | Contrats de données |
| src/udip/http.py | Client HTTP commun |
| src/udip/ingestion.py | Lots, hash, raw, parsing, reprise |
| src/udip/lake.py | Buckets et objets MinIO |
| src/udip/db.py | PostgreSQL, migrations, upserts |
| src/udip/transform/mobility.py | Compteur-jour vers site-jour |
| src/udip/transform/geography.py | Enrichissement géographique |
| src/udip/quality.py | Contrôles qualité |
| src/udip/features.py | Features site-jour |
| src/udip/ml/models.py | Catalogue et estimateurs |
| src/udip/ml/backtest.py | Backtest temporel |
| src/udip/ml/metrics.py | Métriques |
| src/udip/ml/train.py | Entraînement, sélection, promotion |
| src/udip/ml/forecast.py | Génération des prévisions |
| src/udip/ml/tracking.py | MLflow |
| src/udip/ml/monitoring.py | Drift et performance |
| src/udip/pipeline.py | Étapes applicatives |
| src/udip/orchestration/flows.py | Flows Prefect |
| src/udip/repository.py | Requêtes de lecture partagées |
| src/udip/api/main.py | Routes FastAPI |
| src/udip/dashboard/app.py | Navigation Streamlit |
| src/udip/dashboard/common.py | Cache et fonctions communes |
| src/udip/dashboard/views/p1_*.py à p9_*.py | Neuf pages du Dashboard |
| migrations/001_init.sql | Tables, contraintes et index |
| migrations/002_views.sql | Vues analytiques |
| docker-compose.yml | Services, profils, ports et volumes |
| .github/workflows/ci.yml | CI |
| dvc.yaml | Export et backtest reproductible |
| legacy/ | Version historique v0 |

# 12. Questions d'entretien à travailler

## Débutant

1. **Quel problème résout UDIP ?** Prévoir à sept jours un indicateur quotidien de flux urbain pour plusieurs sites.
2. **Pourquoi parler de proxy ?** Les comptages vélo mesurent une partie de la mobilité, pas les piétons ni l'audience publicitaire.
3. **Quelle est la cible ?** La fréquentation quotidienne nettoyée, au niveau site × jour.
4. **À quoi sert Pandas ?** Parser, transformer, joindre et agréger les données tabulaires.
5. **À quoi sert PostgreSQL ?** Stocker des données structurées et les interroger en SQL.
6. **À quoi sert MinIO ?** Conserver les réponses brutes et les fichiers objets transformés.
7. **Qu'est-ce qu'une feature ?** Une variable explicative, par exemple lag7 ou is_holiday.
8. **Pourquoi Docker Compose ?** Démarrer les services et leurs dépendances de façon reproductible.
9. **Qu'est-ce que le WAPE ?** Erreur absolue agrégée divisée par le volume réel.
10. **Qu'est-ce qu'un backtest ?** Une simulation historique de prévisions respectant l'ordre temporel.

## Intermédiaire

11. **Pourquoi raw est immuable ?** Pour préserver la réponse originale et pouvoir reconstruire les transformations.
12. **Comment éviter les doublons ?** Hash SHA-256, clés uniques et upserts SQL.
13. **Pourquoi plusieurs schémas SQL ?** Séparer référentiels, opérations, analytique, métadonnées et ML.
14. **Différence entre compteur et site ?** Un site peut agréger plusieurs canaux ; le modèle travaille au niveau site.
15. **Pourquoi des contrats de données ?** Vérifier les schémas attendus avant chargement.
16. **Pourquoi Parquet ?** Format colonne compact adapté aux données analytiques.
17. **Pourquoi un split temporel ?** Pour ne pas entraîner sur le futur.
18. **Pourquoi une baseline naïve ?** Pour vérifier que le modèle apporte une vraie amélioration.
19. **Pourquoi HGB ?** Il a obtenu le meilleur WAPE parmi les candidats comparés dans ce protocole.
20. **Pourquoi conserver un champion ?** Éviter de remplacer un modèle de production par un candidat moins bon.
21. **Pourquoi MLflow ?** Tracer paramètres, métriques et artefacts.
22. **Pourquoi Prefect ?** Planifier, orchestrer, suivre et retenter les tâches.
23. **Pourquoi FastAPI ?** Exposer les données et prévisions via des endpoints HTTP documentés.
24. **Pourquoi Streamlit ?** Construire une interface de suivi en Python.
25. **Que fait le cache Streamlit ?** Évite de refaire les mêmes lectures trop fréquemment ; ici 60 secondes.

## Avancé

26. **Comment éviter le leakage à J+7 ?** Retards et moyennes décalés d'au moins sept jours ; lag1 exclu du modèle.
27. **Pourquoi météo archivée ?** Pour simuler une information météo prévisionnelle plutôt qu'une observation parfaite.
28. **Limite de cette météo ?** Elle peut être optimiste par rapport à une prévision réellement disponible à J+7.
29. **Pourquoi normaliser par site ?** Réduire les écarts d'échelle entre sites.
30. **Comment remettre à l'échelle ?** Multiplier la prédiction normalisée par le niveau moyen du site calculé sur l'entraînement.
31. **Comment fonctionne la promotion ?** Battre la meilleure baseline et respecter la tolérance face au champion.
32. **Que se passe-t-il si MLflow tombe ?** Le tracking échoue mais les informations internes restent dans PostgreSQL.
33. **Que signifie idempotent ?** Répéter une opération ne crée pas de doublons ni d'effet métier incorrect.
34. **Pourquoi un verrou SQL ?** Éviter deux exécutions concurrentes d'une opération critique.
35. **Différence drift/performance ?** Drift = changement de distribution ; performance = erreur mesurée quand le réel est connu.
36. **Pourquoi WAPE peut masquer des écarts ?** Les gros volumes pèsent plus ; il faut aussi analyser par site.
37. **Que signifie biais positif ?** Le modèle surestime globalement.
38. **Pourquoi exclure les jours incomplets ?** Une panne capteur peut ressembler à une chute de fréquentation.
39. **Pourquoi ne pas utiliser toutes les données ?** Respecter la disponibilité temporelle et séparer entraînement/évaluation.
40. **Pourquoi intervalle empirique ?** Il vient des quantiles d'erreurs du backtest et n'est pas une garantie.

## Expert / Tech Lead

41. **Comment transférer la méthode à JCDecaux ?** Valider une cible métier et intégrer des données de fréquentation/exposition adaptées.
42. **Risque métier principal ?** Confondre flux vélo et audience publicitaire.
43. **Comment valider un proxy ?** Le comparer à une mesure de référence sur sites et périodes représentatifs.
44. **Comment améliorer le backtest ?** Plus de fenêtres couvrant saisons et événements, analyse par horizon et site.
45. **Pourquoi pas de split aléatoire ?** Il peut introduire des informations futures dans l'entraînement.
46. **Que faire si une source tombe ?** Journaliser, isoler, retenter et laisser les autres connecteurs poursuivre.
47. **Comment éviter qu'une source moins fiable écrase une autre ?** Priorité archive > flux courant > instantané.
48. **Pourquoi l'historique d'ingestion ?** Provenance, fraîcheur, volume, erreurs et reprise.
49. **Limites du stockage brut ?** Coût, rétention, droits d'accès, gouvernance et licences.
50. **Comment gérer un changement de schéma API ?** Contrats, tests de parseurs, conservation raw et versionnement du traitement.
51. **Comment mesurer la qualité ?** Fraîcheur, complétude, unicité, cohérence, validité, intégrité et volume.
52. **Pourquoi SQL et Pandas ?** SQL pour jointures/agrégations proches du stockage ; Pandas pour transformations et features.
53. **Pourquoi une couche repository ?** Mutualiser les lectures entre API et Dashboard.
54. **Comment sécuriser l'API ?** Validation, clé API pour écriture, CORS limité et secrets hors du code.
55. **Limites de Docker local ?** Reproductible pour démo, mais pas une architecture haute disponibilité ou production publique.
56. **Comment passer à l'échelle ?** Services managés, dimensionnement, parallélisation, sauvegardes, sécurité et observabilité.
57. **Pourquoi ne pas entraîner à chaque affichage ?** L'entraînement est planifié ; l'interface lit des résultats persistés.
58. **Que faire si le candidat est moins bon ?** Le rejeter et conserver le champion.
59. **Comment investiguer une baisse ?** Vérifier fraîcheur, qualité, couverture, distributions, biais par site et événements absents.
60. **Corrélation vs causalité ?** Une association statistique ne prouve pas une relation causale.
61. **Limite événementielle ?** Historique rétroactif incomplet et couverture partielle des événements.
62. **Risque de changement de compteur ?** Identifiants de canaux différents ; consolider au niveau site et tracer la source.
63. **Pourquoi quotidien ?** Cohérent avec la cible et le calendrier, mais les variations horaires sont perdues.
64. **Pourquoi données synthétiques ?** Tests et démo hors ligne, avec bannière pour ne pas les faire passer pour des données réelles.
65. **Que manque-t-il avant production métier ?** Validation du proxy, SLA, sécurité, sauvegardes, tests d'intégration, gouvernance et validation métier.

# 13. Présentation du projet

## Pitch de deux minutes

« J'ai développé Urban Data Intelligence Platform, une plateforme Data de bout en bout qui prévoit à sept jours un indicateur de fréquentation de sites urbains parisiens. Le projet collecte des données ouvertes, principalement les comptages vélo de la Ville de Paris, et les enrichit avec le calendrier, la géographie, la météo et des événements lorsque ces données sont disponibles.

Les connecteurs Python acquièrent les données ; MinIO conserve les réponses brutes et les fichiers transformés ; PostgreSQL stocke les données harmonisées, les features, les métriques et les prévisions. Le pipeline prépare les variables et compare plusieurs modèles avec un backtest temporel. Les résultats sont exposés par FastAPI et visualisés dans Streamlit. Prefect orchestre les traitements et la plateforme comprend des contrôles qualité et du monitoring.

Le meilleur résultat communiqué est un WAPE de 11,99 %, contre 14,91 % pour la baseline naïve. La limite principale est que les comptages vélo sont un proxy de mobilité, pas une mesure de piétons ou d'audience publicitaire. Pour un cas JCDecaux, il faudrait valider ce proxy ou utiliser des données métier adaptées. »

## Démonstration de cinq minutes

1. Executive overview : objectif, sites, fraîcheur, WAPE et courbe.
2. Sources : fournisseurs, formats, limites et historique d'ingestion.
3. Data engineering : raw/processed/curated, PostgreSQL, qualité et traitements.
4. EDA : saisonnalité, variations et limites des corrélations.
5. Machine learning : modèles, baselines, WAPE, biais et importance.
6. Prévisions : choix d'un site, origine, horizon et intervalle.
7. MLOps : versions, promotion et tracking.
8. Pipelines : planification, retries et idempotence.
9. Monitoring : santé, fraîcheur et drift.

## Transparence sur l'assistance IA

Il est acceptable de dire qu'un assistant IA a aidé à accélérer la structuration ou certaines implémentations. Distingue clairement le code suggéré, les choix que tu as compris et validés, les tests réellement exécutés et les points non vérifiés.

Réponse possible : « J'ai utilisé un assistant IA comme outil de productivité pour accélérer certaines tâches de développement. Je ne considère pas que cela remplace la compréhension : je reprends l'architecture, je vérifie les flux, j'exécute les tests et je travaille à maîtriser les décisions et leurs limites. Je peux vous montrer le chemin d'une donnée dans le code et expliquer les arbitrages. »

Ne prétends pas avoir écrit personnellement chaque ligne si ce n'est pas le cas.

# 14. Plan de maîtrise personnelle

Travaille avec le Dashboard ouvert et remonte les données :
1. Page 1 : chaque KPI vers repository.py et PostgreSQL.
2. Page 2 : une source à travers fetch → raw → parse → processed → load.
3. Page 3 : MinIO, tables et qualité.
4. Page 4 : graphiques, saisonnalité et corrélation.
5. Page 5 : cible, features, backtest, WAPE et sélection.
6. Page 6 : prévision d'un site vers ml.forecasts et API.
7. Page 7 : version, artefact et champion.
8. Page 8 : exécution Prefect et tâches.
9. Page 9 : santé, métriques, drift et performance.

Pour chaque étape, ouvre le fichier indiqué, identifie la fonction, puis explique le mécanisme sans lire le document. Si tu ne peux pas expliquer une décision, note la question et reviens au code.

## Points à ne pas sur-vendre

- Pas de données JCDecaux et pas de mesure directe de l'audience publicitaire.
- Météo et événements : fonctionnalités présentes, mais leur apport dépend des données réellement ingérées.
- Grafana/Prometheus : profil optionnel ; vérifier qu'il est démarré avant la démo.
- Le bilan de finalisation rapportait 42 tests unitaires, Ruff sans erreur, un scénario end-to-end depuis un clone propre et une CI GitHub verte ; pas de suite pytest d'intégration dédiée.
- Les résultats ne garantissent pas la même performance sur d'autres villes, sites ou périodes.
- Le notebook conservé est dans legacy/ ; il ne pilote pas le Dashboard v1.

**Posture en entretien :** présenter ce qui est implémenté, expliquer comment le vérifier, reconnaître ce qui reste à valider et proposer une démarche concrète pour l'améliorer.
