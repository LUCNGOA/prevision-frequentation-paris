"""Suivi MLflow optionnel : si le serveur (profil MLOPS) est joignable, chaque entraînement y est tracé
(paramètres, métriques, artefacts, modèle versionné dans le Model Registry, alias `champion`).
Sinon la plateforme continue : la source de vérité du modèle servi reste ml.model_versions."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from udip.config import get_settings
from udip.logging_utils import get_logger

log = get_logger(__name__)
EXPERIMENT = "udip-footfall-forecast-7d"
REGISTERED_MODEL = "udip-footfall-7d"


def available() -> bool:
    uri = get_settings().mlflow_tracking_uri
    if not uri:
        return False
    try:
        return requests.get(f"{uri.rstrip('/')}/health", timeout=3).status_code == 200
    except requests.RequestException:
        return False


def log_training(run_id: str, summary: pd.DataFrame, per_model_params: dict[str, dict[str, Any]],
                 artifacts: dict[str, pd.DataFrame], selected: str, fitted: Any,
                 tags: dict[str, str]) -> tuple[str | None, str | None]:
    """Renvoie (mlflow_run_id du modèle retenu, version du Model Registry) ou (None, None)."""
    if not available():
        log.warning("MLflow indisponible : entraînement tracé uniquement dans PostgreSQL")
        return None, None
    import mlflow
    import mlflow.sklearn
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "30")
    mlflow.set_tracking_uri(get_settings().mlflow_tracking_uri)
    mlflow.set_experiment(EXPERIMENT)
    sel_run_id, version = None, None
    with mlflow.start_run(run_name=f"training-{run_id[:8]}", tags={**tags, "udip_run_id": run_id}):
        with tempfile.TemporaryDirectory() as tmp:
            for name, df in artifacts.items():
                p = Path(tmp) / f"{name}.csv"
                df.to_csv(p, index=False)
                mlflow.log_artifact(str(p))
        for row in summary.itertuples(index=False):
            with mlflow.start_run(run_name=row.model_name, nested=True) as child:
                mlflow.log_params({"model_name": row.model_name, **{k: str(v) for k, v in
                                                                   per_model_params.get(row.model_name, {}).items()}})
                mlflow.log_metrics({"wape": row.wape, "mae": row.mae, "rmse": row.rmse, "bias_pct": row.bias_pct,
                                    "n": row.n})
                if row.model_name == selected and fitted.estimator is not None:
                    sel_run_id = child.info.run_id
                    try:  # cloudpickle : format compatible avec les estimateurs scikit-learn utilisés
                        info = mlflow.sklearn.log_model(fitted.estimator, name="model",
                                                        registered_model_name=REGISTERED_MODEL,
                                                        serialization_format="cloudpickle")
                        version = str(getattr(info, "registered_model_version", None) or "")
                    except Exception as exc:  # l'artefact de référence reste dans MinIO (models/)
                        log.warning("enregistrement du modèle dans MLflow impossible : %s", exc)
    return sel_run_id, (version or None)


def set_champion_alias(version: str | None) -> None:
    if not version or not available():
        return
    try:
        from mlflow import MlflowClient
        MlflowClient(get_settings().mlflow_tracking_uri).set_registered_model_alias(REGISTERED_MODEL, "champion",
                                                                                    version)
    except Exception as exc:
        log.warning("alias MLflow non posé: %s", exc)
