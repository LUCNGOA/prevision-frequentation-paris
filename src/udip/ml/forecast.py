"""Génération quotidienne des prévisions J+1..J+7 avec le modèle en production (idempotente)."""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from udip import db
from udip.features import H, build_feature_frame, load_panel
from udip.logging_utils import get_logger
from udip.ml.metrics import day_type
from udip.ml.train import production_model

log = get_logger(__name__)


def forecast_origin(P: pd.DataFrame) -> pd.Timestamp:
    """Dernier jour suffisamment observé (≥ 80 % des sites avec une valeur valide)."""
    share = P.notna().mean(axis=1)
    ok = share[share >= 0.8]
    return ok.index.max() if len(ok) else P.dropna(how="all").index.max()


def generate_forecasts(force: bool = False) -> dict[str, Any]:
    pm = production_model()
    if pm is None:
        return {"status": "skipped", "reason": "aucun modèle en production"}
    version, model = pm
    P = load_panel()
    origin = forecast_origin(P)
    exists = db.scalar("SELECT count(*) FROM ml.forecasts WHERE model_version=:v AND origin_day=:o",
                       {"v": version, "o": origin.date()})
    if exists and not force:
        log.info("prévisions déjà produites version=%s origin=%s : rien à faire", version, origin.date())
        return {"status": "skipped", "reason": "déjà produites", "origin": str(origin.date()), "version": version}
    P = P.loc[:origin]
    long = build_feature_frame(P, extend_days=H, origin=origin.date())
    fut = long[(long["day"] > origin) & (long["day"] <= origin + pd.Timedelta(days=H))].copy()
    fut = fut[fut["site_id"].isin(model.levels.index)]
    fut["yhat"] = model.predict(fut)
    types = day_type(fut)
    lo = types.map(lambda t: model.interval_q.get(t, model.interval_q.get("all", (np.nan, np.nan)))[0])
    hi = types.map(lambda t: model.interval_q.get(t, model.interval_q.get("all", (np.nan, np.nan)))[1])
    out = pd.DataFrame({
        "model_version": version, "origin_day": origin.date(), "site_id": fut["site_id"],
        "target_day": fut["day"].dt.date, "horizon": (fut["day"] - origin).dt.days.astype(int),
        "yhat": fut["yhat"].round(1), "yhat_lower": (fut["yhat"] * lo).round(1),
        "yhat_upper": (fut["yhat"] * hi).round(1), "weather_kind": fut["weather_kind"],
    }).dropna(subset=["yhat"])
    with db.get_engine().begin() as c:
        n = db.upsert(c, "ml.forecasts", out, keys=["model_version", "origin_day", "site_id", "target_day"])
    log.info("forecasts version=%s origin=%s rows=%d", version, origin.date(), n)
    return {"status": "success", "version": version, "origin": str(origin.date()), "rows": n,
            "total_by_day": out.groupby("target_day")["yhat"].sum().round(0).astype(int).astype(str).to_dict()}
