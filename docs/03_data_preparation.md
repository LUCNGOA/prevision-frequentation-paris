# 3. Data Preparation

**Chaîne** : `raw/` MinIO (réponse telle que reçue, immuable, un objet par lot) → parse sous **contrat** (`contracts.py`) → `processed/` Parquet → upsert PostgreSQL (`ops.counter_daily`) → `ops.daily_footfall` (site × jour) → `analytics.site_day_features` + `curated/` Parquet.

**Nettoyage / harmonisation** (`transform/mobility.py`), toutes les règles sont **causales** (la v0 utilisait une médiane centrée, donc le futur) :
1. priorité de source par site-jour : archive > flux > instantané (jamais de mélange) ;
2. complétude : tous les canaux attendus (max glissant 28 j) et ≥ 90 % des heures ;
3. anomalie site : < 10 % ou > 4× la médiane des 28 jours précédents ;
4. panne réseau : ≥ 50 % des sites en chute le même jour.

Les jours écartés deviennent NaN pour la cible et les retards ; les données brutes ne sont jamais modifiées.

**Contrats** : colonnes, types, nullabilité, bornes, domaines, unicité de clé — testés (`tests/unit/test_contracts_and_parsers.py`), y compris l'incohérence `jour/name` vs `date/nom` de la v0.

**Qualité** (`quality.py`) : fraîcheur, complétude, unicité, cohérence (archive vs flux), validité, intégrité référentielle, volume → `meta.data_quality_results`, exécutés après chaque ingestion et préparation. Un échec lève une alerte sans bloquer les autres sources. Solution légère retenue plutôt que Great Expectations (≈ 250 Mo de dépendances sur une machine 8 Go).

**Features** : voir `data_dictionary.md`. Règle anti-fuite : pour prévoir t, uniquement des fréquentations ≤ t-7 ; `lag1` est stocké pour l'analyse mais exclu du modèle (testé).
