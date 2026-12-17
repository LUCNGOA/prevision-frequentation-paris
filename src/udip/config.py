"""Configuration centralisée (variables d'environnement, fichier .env)."""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Paramètres de la plateforme. Toutes les valeurs sont surchargeables par variable d'environnement."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # --- mode de données
    data_mode: Literal["live", "demo"] = "live"
    history_start: date = date(2024, 1, 1)
    timezone: str = "Europe/Paris"

    # --- PostgreSQL
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "udip"
    postgres_user: str = "udip"
    postgres_password: str = "udip"

    # --- MinIO (Data Lake)
    minio_endpoint: str = "localhost:9000"
    minio_root_user: str = "udipminio"
    minio_root_password: str = "udipminio-secret"
    minio_secure: bool = False

    # --- services optionnels
    mlflow_tracking_uri: str | None = None
    prefect_api_url: str | None = None
    prometheus_url: str | None = None
    api_url: str = "http://localhost:8000"
    api_key: str | None = None
    alert_webhook_url: str | None = None

    # --- HTTP
    http_timeout: float = 60.0
    http_max_retries: int = 4
    http_backoff: float = 2.0
    http_min_interval: float = 0.5
    cache_dir: str = "/tmp/udip-cache"

    # --- planification (cron, fuseau `timezone`)
    schedule_ingest: str = "0 6 * * *"
    schedule_prepare: str = "30 6 * * *"
    schedule_forecast: str = "0 7 * * *"
    schedule_train: str = "0 5 * * 1"

    # --- modélisation
    horizon: int = 7
    backtest_folds: int = 4
    fold_days: int = 28
    min_site_days: int = 300
    min_site_mean: float = 50.0
    use_weather: bool = True
    use_events: bool = False
    promotion_tolerance: float = Field(0.02, description="dégradation relative max tolérée vs production")
    drift_psi_threshold: float = 0.25
    perf_alert_ratio: float = 1.5

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def is_demo(self) -> bool:
        return self.data_mode == "demo"


@lru_cache
def get_settings() -> Settings:
    return Settings()
