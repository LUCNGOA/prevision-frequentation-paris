-- =====================================================================
-- 001_init.sql — schéma initial de l'Urban Data Intelligence Platform
--   ref       : référentiels (sources, sites, compteurs, géographie, calendrier)
--   ops       : données opérationnelles harmonisées (comptages, météo, événements)
--   analytics : données analytiques (jeu de features site × jour, vues)
--   ml        : modèles, backtests, prévisions, suivi
--   meta      : historique d'ingestion, exécutions, qualité, checkpoints, alertes
-- =====================================================================
CREATE SCHEMA IF NOT EXISTS ref;
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE SCHEMA IF NOT EXISTS ml;
CREATE SCHEMA IF NOT EXISTS meta;

-- ---------------------------------------------------------------- ref
CREATE TABLE ref.data_sources (
    source_id          text PRIMARY KEY,
    name               text NOT NULL,
    provider           text NOT NULL,
    url                text NOT NULL,
    format             text NOT NULL,
    update_frequency   text NOT NULL,
    granularity        text NOT NULL,
    acquisition_method text NOT NULL,
    license            text NOT NULL,
    limitations        text NOT NULL,
    history_available  text NOT NULL,
    is_synthetic       boolean NOT NULL DEFAULT false,
    updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ref.sites (
    site_id       text PRIMARY KEY,
    name          text NOT NULL,
    lat           double precision CHECK (lat BETWEEN -90 AND 90),
    lon           double precision CHECK (lon BETWEEN -180 AND 180),
    n_counters    smallint,
    first_day     date,
    last_day      date,
    mean_daily    double precision,
    is_active     boolean NOT NULL DEFAULT true,
    is_eligible   boolean NOT NULL DEFAULT false,
    segment       text,
    source_id     text NOT NULL REFERENCES ref.data_sources(source_id),
    is_synthetic  boolean NOT NULL DEFAULT false,
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ref.counters (
    counter_id         text PRIMARY KEY,
    site_id            text NOT NULL REFERENCES ref.sites(site_id) ON DELETE CASCADE,
    name               text,
    lat                double precision,
    lon                double precision,
    installation_date  date,
    first_day          date,
    last_day           date,
    source_id          text NOT NULL REFERENCES ref.data_sources(source_id),
    updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_counters_site ON ref.counters(site_id);

CREATE TABLE ref.geographic_features (
    site_id             text PRIMARY KEY REFERENCES ref.sites(site_id) ON DELETE CASCADE,
    arrondissement      smallint CHECK (arrondissement BETWEEN 1 AND 20),
    arrondissement_name text,
    zone_type           text,
    dist_center_km      double precision CHECK (dist_center_km >= 0),
    nearest_station_m   double precision CHECK (nearest_station_m >= 0),
    nearest_station     text,
    n_stations_500m     integer CHECK (n_stations_500m >= 0),
    n_velib_500m        integer CHECK (n_velib_500m >= 0),
    computed_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ref.arrondissements (
    arrondissement  smallint PRIMARY KEY CHECK (arrondissement BETWEEN 1 AND 20),
    name            text NOT NULL,
    geometry        jsonb NOT NULL,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ref.calendar_days (
    day                 date PRIMARY KEY,
    day_of_week         smallint NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    is_weekend          boolean NOT NULL,
    is_holiday          boolean NOT NULL DEFAULT false,
    holiday_name        text,
    is_bridge           boolean NOT NULL DEFAULT false,
    is_school_holiday   boolean NOT NULL DEFAULT false,
    school_holiday_name text,
    updated_at          timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- meta (avant ops : clés étrangères vers les lots)
CREATE TABLE IF NOT EXISTS meta.schema_migrations (
    version     text PRIMARY KEY,
    checksum    text NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE meta.ingestion_history (
    batch_id           uuid PRIMARY KEY,
    source_id          text NOT NULL REFERENCES ref.data_sources(source_id),
    dataset            text NOT NULL,
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    status             text NOT NULL CHECK (status IN ('running','success','no_new_data','failed')),
    raw_object_key     text,
    content_hash       text,
    bytes              bigint,
    n_records          integer,
    params             jsonb NOT NULL DEFAULT '{}'::jsonb,
    error              text,
    attempts           smallint NOT NULL DEFAULT 1,
    processing_status  text NOT NULL DEFAULT 'pending'
                       CHECK (processing_status IN ('pending','processed','failed','not_applicable')),
    processing_version text,
    processed_at       timestamptz,
    n_loaded           integer,
    processing_error   text,
    processing_attempts smallint NOT NULL DEFAULT 0
);
CREATE INDEX ix_ingestion_source_time ON meta.ingestion_history(source_id, started_at DESC);
CREATE INDEX ix_ingestion_pending ON meta.ingestion_history(processing_status) WHERE processing_status = 'pending';
CREATE INDEX ix_ingestion_hash ON meta.ingestion_history(source_id, dataset, content_hash);

CREATE TABLE meta.pipeline_runs (
    run_id               uuid PRIMARY KEY,
    flow_name            text NOT NULL,
    run_key              text,
    trigger              text NOT NULL DEFAULT 'manual',
    status               text NOT NULL CHECK (status IN ('running','success','failed','skipped')),
    started_at           timestamptz NOT NULL DEFAULT now(),
    finished_at          timestamptz,
    prefect_flow_run_id  text,
    params               jsonb NOT NULL DEFAULT '{}'::jsonb,
    summary              jsonb NOT NULL DEFAULT '{}'::jsonb,
    error                text
);
CREATE INDEX ix_pipeline_runs_flow_time ON meta.pipeline_runs(flow_name, started_at DESC);
-- idempotence : une même clé métier ne peut réussir qu'une fois
CREATE UNIQUE INDEX ux_pipeline_runs_key_success ON meta.pipeline_runs(run_key) WHERE status = 'success';

CREATE TABLE meta.task_runs (
    task_run_id  bigserial PRIMARY KEY,
    run_id       uuid NOT NULL REFERENCES meta.pipeline_runs(run_id) ON DELETE CASCADE,
    task_name    text NOT NULL,
    status       text NOT NULL CHECK (status IN ('running','success','failed','skipped')),
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    attempts     smallint NOT NULL DEFAULT 1,
    rows         integer,
    error        text
);
CREATE INDEX ix_task_runs_run ON meta.task_runs(run_id);

CREATE TABLE meta.data_quality_results (
    check_id        bigserial PRIMARY KEY,
    run_id          uuid,
    dataset         text NOT NULL,
    source_id       text REFERENCES ref.data_sources(source_id),
    check_name      text NOT NULL,
    dimension       text NOT NULL CHECK (dimension IN ('freshness','completeness','uniqueness','consistency','validity','referential_integrity','volume')),
    status          text NOT NULL CHECK (status IN ('pass','warn','fail')),
    observed_value  double precision,
    threshold       text,
    details         jsonb NOT NULL DEFAULT '{}'::jsonb,
    checked_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_dq_dataset_time ON meta.data_quality_results(dataset, checked_at DESC);

CREATE TABLE meta.checkpoints (
    name        text PRIMARY KEY,
    value       jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE meta.alerts (
    alert_id      bigserial PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    severity      text NOT NULL CHECK (severity IN ('info','warning','critical')),
    source        text NOT NULL,
    message       text NOT NULL,
    details       jsonb NOT NULL DEFAULT '{}'::jsonb,
    acknowledged  boolean NOT NULL DEFAULT false
);
CREATE INDEX ix_alerts_time ON meta.alerts(created_at DESC);

-- ---------------------------------------------------------------- ops
CREATE TABLE ops.counter_daily (
    counter_id  text NOT NULL REFERENCES ref.counters(counter_id) ON DELETE CASCADE,
    day         date NOT NULL,
    count       double precision NOT NULL CHECK (count >= 0),
    n_hours     smallint CHECK (n_hours BETWEEN 0 AND 25),
    source_id   text NOT NULL REFERENCES ref.data_sources(source_id),
    batch_id    uuid REFERENCES meta.ingestion_history(batch_id),
    loaded_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (counter_id, day)
);
CREATE INDEX ix_counter_daily_day ON ops.counter_daily(day);

CREATE TABLE ops.daily_footfall (
    site_id            text NOT NULL REFERENCES ref.sites(site_id) ON DELETE CASCADE,
    day                date NOT NULL,
    footfall           double precision NOT NULL CHECK (footfall >= 0),
    n_counters         smallint NOT NULL,
    expected_counters  smallint NOT NULL,
    is_complete        boolean NOT NULL,
    is_anomaly         boolean NOT NULL DEFAULT false,
    anomaly_reason     text,
    is_synthetic       boolean NOT NULL DEFAULT false,
    updated_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, day)
);
CREATE INDEX ix_daily_footfall_day ON ops.daily_footfall(day);

CREATE TABLE ops.weather (
    day                date NOT NULL,
    kind               text NOT NULL CHECK (kind IN ('observed','historical_forecast','forecast')),
    issued_on          date NOT NULL,
    temperature_mean   double precision CHECK (temperature_mean BETWEEN -40 AND 50),
    precipitation_sum  double precision CHECK (precipitation_sum >= 0),
    wind_speed_max     double precision CHECK (wind_speed_max >= 0),
    humidity_mean      double precision CHECK (humidity_mean BETWEEN 0 AND 100),
    cloud_cover_mean   double precision CHECK (cloud_cover_mean BETWEEN 0 AND 100),
    source_id          text NOT NULL REFERENCES ref.data_sources(source_id),
    batch_id           uuid REFERENCES meta.ingestion_history(batch_id),
    loaded_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day, kind, issued_on)
);

CREATE TABLE ops.events (
    event_id         text PRIMARY KEY,
    title            text,
    category         text,
    tags             text,
    date_start       timestamptz,
    date_end         timestamptz,
    lat              double precision,
    lon              double precision,
    address_zipcode  text,
    price_type       text,
    source_id        text NOT NULL REFERENCES ref.data_sources(source_id),
    batch_id         uuid REFERENCES meta.ingestion_history(batch_id),
    first_seen_at    timestamptz NOT NULL DEFAULT now(),
    last_seen_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_events_dates ON ops.events(date_start, date_end);

CREATE TABLE ops.transport_stations (
    station_id  text PRIMARY KEY,
    name        text,
    kind        text NOT NULL CHECK (kind IN ('rail','velib')),
    mode        text,
    lat         double precision NOT NULL,
    lon         double precision NOT NULL,
    source_id   text NOT NULL REFERENCES ref.data_sources(source_id),
    batch_id    uuid REFERENCES meta.ingestion_history(batch_id)
);

-- ---------------------------------------------------------------- analytics
CREATE TABLE analytics.site_day_features (
    site_id                text NOT NULL REFERENCES ref.sites(site_id) ON DELETE CASCADE,
    day                    date NOT NULL,
    y                      double precision,
    lag1                   double precision,
    lag7                   double precision,
    lag14                  double precision,
    lag21                  double precision,
    lag28                  double precision,
    mean7                  double precision,
    mean28                 double precision,
    same_dow_mean4         double precision,
    day_of_week            smallint,
    is_weekend             boolean,
    is_holiday             boolean,
    is_day_before_holiday  boolean,
    is_day_after_holiday   boolean,
    is_bridge              boolean,
    is_school_holiday      boolean,
    doy_sin                double precision,
    doy_cos                double precision,
    month                  smallint,
    temperature_mean       double precision,
    precipitation_sum      double precision,
    wind_speed_max         double precision,
    humidity_mean          double precision,
    cloud_cover_mean       double precision,
    weather_kind           text,
    n_events_1km           integer,
    arrondissement         smallint,
    dist_center_km         double precision,
    nearest_station_m      double precision,
    n_stations_500m        integer,
    n_velib_500m           integer,
    built_at               timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site_id, day)
);
CREATE INDEX ix_features_day ON analytics.site_day_features(day);

-- ---------------------------------------------------------------- ml
CREATE TABLE ml.training_runs (
    run_id            uuid PRIMARY KEY,
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    status            text NOT NULL CHECK (status IN ('running','success','failed')),
    data_start        date,
    data_end          date,
    n_sites           integer,
    n_rows            integer,
    folds             jsonb,
    mlflow_run_id     text,
    decision          text,
    notes             text
);

CREATE TABLE ml.model_versions (
    model_version      text PRIMARY KEY,
    run_id             uuid NOT NULL REFERENCES ml.training_runs(run_id),
    model_name         text NOT NULL,
    algorithm          text NOT NULL,
    params             jsonb NOT NULL DEFAULT '{}'::jsonb,
    features           jsonb NOT NULL DEFAULT '[]'::jsonb,
    train_start        date,
    train_end          date,
    n_train_rows       integer,
    backtest_wape      double precision,
    backtest_mae       double precision,
    backtest_rmse      double precision,
    backtest_bias      double precision,
    baseline_wape      double precision,
    status             text NOT NULL CHECK (status IN ('candidate','production','rejected','archived')),
    decision_reason    text,
    artifact_uri       text,
    mlflow_run_id      text,
    mlflow_version     text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    promoted_at        timestamptz
);
-- au plus un modèle en production
CREATE UNIQUE INDEX ux_model_production ON ml.model_versions((status)) WHERE status = 'production';

CREATE TABLE ml.backtest_metrics (
    run_id       uuid NOT NULL REFERENCES ml.training_runs(run_id) ON DELETE CASCADE,
    model_name   text NOT NULL,
    scope        text NOT NULL,
    scope_value  text NOT NULL,
    n            integer NOT NULL,
    mae          double precision,
    rmse         double precision,
    wape         double precision,
    bias_pct     double precision,
    PRIMARY KEY (run_id, model_name, scope, scope_value)
);

CREATE TABLE ml.backtest_predictions (
    run_id      uuid NOT NULL REFERENCES ml.training_runs(run_id) ON DELETE CASCADE,
    model_name  text NOT NULL,
    fold        smallint NOT NULL,
    site_id     text NOT NULL,
    day         date NOT NULL,
    y_true      double precision NOT NULL,
    y_pred      double precision NOT NULL,
    PRIMARY KEY (run_id, model_name, site_id, day)
);

CREATE TABLE ml.feature_importance (
    run_id      uuid NOT NULL REFERENCES ml.training_runs(run_id) ON DELETE CASCADE,
    model_name  text NOT NULL,
    feature     text NOT NULL,
    importance  double precision NOT NULL,
    importance_std double precision,
    PRIMARY KEY (run_id, model_name, feature)
);

CREATE TABLE ml.forecasts (
    model_version  text NOT NULL REFERENCES ml.model_versions(model_version),
    origin_day     date NOT NULL,
    site_id        text NOT NULL REFERENCES ref.sites(site_id) ON DELETE CASCADE,
    target_day     date NOT NULL,
    horizon        smallint NOT NULL CHECK (horizon BETWEEN 1 AND 14),
    yhat           double precision NOT NULL CHECK (yhat >= 0),
    yhat_lower     double precision,
    yhat_upper     double precision,
    weather_kind   text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (model_version, origin_day, site_id, target_day)
);
CREATE INDEX ix_forecasts_target ON ml.forecasts(target_day);
CREATE INDEX ix_forecasts_origin ON ml.forecasts(origin_day DESC);

CREATE TABLE ml.monitoring (
    monitor_id   bigserial PRIMARY KEY,
    checked_at   timestamptz NOT NULL DEFAULT now(),
    kind         text NOT NULL CHECK (kind IN ('data_drift','performance')),
    subject      text NOT NULL,
    value        double precision,
    threshold    double precision,
    status       text NOT NULL CHECK (status IN ('ok','warning','alert','insufficient_data')),
    details      jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX ix_monitoring_time ON ml.monitoring(kind, checked_at DESC);
