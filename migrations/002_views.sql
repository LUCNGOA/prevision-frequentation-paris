-- =====================================================================
-- 002_views.sql — vues analytiques réutilisées par l'API, le dashboard et Grafana
-- =====================================================================

-- Fréquentation quotidienne enrichie (site × jour) : JOIN référentiel + calendrier + météo observée/archivée
CREATE OR REPLACE VIEW analytics.v_site_daily AS
SELECT f.site_id,
       s.name                       AS site_name,
       s.segment,
       g.arrondissement,
       f.day,
       f.footfall,
       f.is_complete,
       f.is_anomaly,
       f.is_synthetic,
       c.day_of_week,
       c.is_weekend,
       c.is_holiday,
       c.is_school_holiday,
       w.temperature_mean,
       w.precipitation_sum
FROM ops.daily_footfall f
JOIN ref.sites s              ON s.site_id = f.site_id
LEFT JOIN ref.geographic_features g ON g.site_id = f.site_id
LEFT JOIN ref.calendar_days c ON c.day = f.day
LEFT JOIN LATERAL (
    SELECT temperature_mean, precipitation_sum
    FROM ops.weather w
    WHERE w.day = f.day AND w.kind IN ('historical_forecast','observed')
    ORDER BY (w.kind = 'historical_forecast') DESC, w.issued_on DESC
    LIMIT 1
) w ON true;

-- État de chaque source : dernière ingestion réussie, dernier échec, volume cumulé
CREATE OR REPLACE VIEW meta.v_source_status AS
SELECT ds.source_id,
       ds.name,
       ds.provider,
       ds.format,
       ds.is_synthetic,
       last_ok.finished_at  AS last_success_at,
       last_ok.status       AS last_success_status,
       last_any.status      AS last_status,
       last_any.started_at  AS last_attempt_at,
       last_any.error       AS last_error,
       agg.n_batches,
       agg.n_failed,
       agg.total_bytes,
       agg.total_records
FROM ref.data_sources ds
LEFT JOIN LATERAL (
    SELECT finished_at, status FROM meta.ingestion_history h
    WHERE h.source_id = ds.source_id AND h.status IN ('success','no_new_data')
    ORDER BY finished_at DESC NULLS LAST LIMIT 1) last_ok ON true
LEFT JOIN LATERAL (
    SELECT status, started_at, error FROM meta.ingestion_history h
    WHERE h.source_id = ds.source_id ORDER BY started_at DESC LIMIT 1) last_any ON true
LEFT JOIN LATERAL (
    SELECT count(*) AS n_batches,
           count(*) FILTER (WHERE status = 'failed') AS n_failed,
           coalesce(sum(bytes), 0) AS total_bytes,
           coalesce(sum(n_records), 0) AS total_records
    FROM meta.ingestion_history h WHERE h.source_id = ds.source_id) agg ON true;

-- Dernier résultat de chaque contrôle qualité
CREATE OR REPLACE VIEW meta.v_latest_quality AS
SELECT DISTINCT ON (dataset, check_name) *
FROM meta.data_quality_results
ORDER BY dataset, check_name, checked_at DESC;

-- Prévisions les plus récentes du modèle en production, rapprochées du réel quand il est connu
CREATE OR REPLACE VIEW ml.v_latest_forecasts AS
WITH prod AS (SELECT model_version FROM ml.model_versions WHERE status = 'production'),
     last_origin AS (
        SELECT max(origin_day) AS origin_day FROM ml.forecasts
        WHERE model_version IN (SELECT model_version FROM prod))
SELECT f.*, s.name AS site_name, d.footfall AS actual
FROM ml.forecasts f
JOIN ref.sites s ON s.site_id = f.site_id
LEFT JOIN ops.daily_footfall d ON d.site_id = f.site_id AND d.day = f.target_day AND NOT d.is_anomaly
WHERE f.model_version IN (SELECT model_version FROM prod)
  AND f.origin_day = (SELECT origin_day FROM last_origin);

-- Erreur réalisée des prévisions passées (suivi de la performance en production)
CREATE OR REPLACE VIEW ml.v_realized_errors AS
SELECT f.model_version, f.origin_day, f.target_day, f.horizon, f.site_id,
       f.yhat, d.footfall AS actual, abs(f.yhat - d.footfall) AS abs_error
FROM ml.forecasts f
JOIN ops.daily_footfall d
  ON d.site_id = f.site_id AND d.day = f.target_day AND NOT d.is_anomaly AND d.is_complete;
