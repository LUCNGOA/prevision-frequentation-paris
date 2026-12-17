"""Entraînement hebdomadaire : backtest de tous les modèles, sélection, garde-fou de promotion,
enregistrement (PostgreSQL + MinIO + MLflow), importance des variables, segmentation."""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from sklearn.inspection import permutation_importance
from sqlalchemy import text

from udip import db, lake
from udip.config import get_settings
from udip.features import build_feature_frame, load_panel
from udip.logging_utils import get_logger
from udip.ml import tracking
from udip.ml.backtest import interval_quantiles, run_backtest
from udip.ml.metrics import tercile_accuracy
from udip.ml.models import BY_NAME, CATALOG, FittedModel, fit, normalise
from udip.ml.segmentation import persist_segments, segment_sites

log = get_logger(__name__)
MODEL_CACHE = Path("/tmp/udip-models")


def decide_promotion(candidate_wape: float, best_baseline_wape: float, production_wape: float | None,
                     tolerance: float) -> tuple[bool, str]:
    """Règle de promotion (testée unitairement) :
    1. le candidat doit battre la meilleure référence naïve sur les mêmes cases ;
    2. s'il existe un modèle en production, le candidat ne doit pas être moins bon que lui au-delà de la
       tolérance relative (les périodes de backtest diffèrent d'une semaine à l'autre)."""
    if not candidate_wape < best_baseline_wape:
        return False, f"rejeté : WAPE {candidate_wape:.2f} ≥ meilleure référence {best_baseline_wape:.2f}"
    if production_wape is not None and candidate_wape > production_wape * (1 + tolerance):
        return False, (f"rejeté : WAPE {candidate_wape:.2f} > production {production_wape:.2f} "
                       f"× (1+{tolerance:.0%})")
    if production_wape is None:
        return True, f"promu : premier modèle, WAPE {candidate_wape:.2f} < référence {best_baseline_wape:.2f}"
    return True, f"promu : WAPE {candidate_wape:.2f} vs production {production_wape:.2f} (tolérance {tolerance:.0%})"


def save_artifact(model: FittedModel, version: str) -> str:
    MODEL_CACHE.mkdir(parents=True, exist_ok=True)
    path = MODEL_CACHE / f"{version}.joblib"
    joblib.dump(model, path)
    ref = lake.put_file("models", f"{version}/model.joblib", path)
    return ref.uri


def load_artifact(version: str, uri: str) -> FittedModel:
    path = MODEL_CACHE / f"{version}.joblib"
    if not path.exists():
        bucket, key = uri.removeprefix("s3://").split("/", 1)
        lake.download(bucket, key, path)
    return joblib.load(path)


def train(trigger: str = "manual") -> dict[str, Any]:
    s = get_settings()
    run_id = str(uuid.uuid4())
    P = load_panel()
    if P.empty or P.shape[1] < 2:
        raise RuntimeError("pas assez de sites éligibles pour entraîner")
    long = build_feature_frame(P, extend_days=0)
    long = long[long["day"] <= P.dropna(how="all").index.max()]
    with db.get_engine().begin() as c:
        c.execute(text("INSERT INTO ml.training_runs(run_id, status, data_start, data_end, n_sites, n_rows) "
                       "VALUES (:r,'running',:a,:b,:n,:rows)"),
                  {"r": run_id, "a": long["day"].min().date(), "b": long["day"].max().date(), "n": P.shape[1],
                   "rows": int(long["y"].notna().sum())})
    try:
        bt = run_backtest(long)
        summ = bt.summary.set_index("model_name")
        baselines = [m.name for m in CATALOG if m.kind == "baseline"]
        mls = [m.name for m in CATALOG if m.kind == "ml" and m.name in summ.index]
        best_base = summ.loc[baselines, "wape"].min()
        selected = summ.loc[mls, "wape"].idxmin()
        spec = BY_NAME[selected]

        # modèle final : réentraîné sur tout l'historique disponible
        final = fit(spec, long[long["y"].notna()])
        final.interval_q = interval_quantiles(bt.predictions, selected)
        version = f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{selected}"
        artifact_uri = save_artifact(final, version)

        # importance des variables (permutation, dernier pli) pour le modèle retenu
        last = bt.predictions[bt.predictions["fold"] == bt.predictions["fold"].max()]
        fold_model = fit(spec, long[(long["day"] <= bt.folds[-1].train_end) & long["y"].notna()])
        Xn = normalise(last.rename(columns={"y_true": "y"}), fold_model.levels)
        imp = permutation_importance(fold_model.estimator, Xn[fold_model.features].astype(float),
                                     Xn["y"].to_numpy(float), n_repeats=5, random_state=0,
                                     scoring="neg_mean_absolute_error")
        importance = pd.DataFrame({"feature": fold_model.features, "importance": imp.importances_mean,
                                   "importance_std": imp.importances_std}).sort_values("importance", ascending=False)

        # classification secondaire faible / moyenne / élevée
        q = long[long["y"].notna()].groupby("site_id")["y"].quantile([1 / 3, 2 / 3]).unstack()
        q.columns = ["q33", "q66"]
        tacc = tercile_accuracy(bt.predictions.assign(y_pred=bt.predictions[selected]), q.reset_index())

        prod = db.read_df("SELECT model_version, backtest_wape FROM ml.model_versions WHERE status='production'")
        prod_wape = float(prod["backtest_wape"].iloc[0]) if len(prod) else None
        cand = summ.loc[selected]
        promote, reason = decide_promotion(float(cand["wape"]), float(best_base), prod_wape, s.promotion_tolerance)

        per_params = {m.name: {**m.params, "features": ",".join(m.features), "kind": m.kind} for m in CATALOG}
        try:  # MLflow est optionnel : PostgreSQL reste la source de vérité
            ml_run, ml_version = tracking.log_training(
                run_id, bt.summary, per_params,
                {"backtest_summary": bt.summary, "backtest_metrics": bt.metrics, "feature_importance": importance},
                selected, final, {"trigger": trigger, "selected": selected, "decision": reason})
        except Exception as exc:
            log.warning("suivi MLflow en échec (entraînement conservé dans PostgreSQL) : %s", exc)
            ml_run, ml_version = None, None

        with db.get_engine().begin() as c:
            m = bt.metrics.copy()
            m.insert(0, "run_id", run_id)
            db.upsert(c, "ml.backtest_metrics", m, keys=["run_id", "model_name", "scope", "scope_value"])
            p = bt.predictions.melt(id_vars=["day", "site_id", "fold", "y_true"],
                                    value_vars=[x.name for x in CATALOG], var_name="model_name", value_name="y_pred")
            p = p.assign(run_id=run_id, day=p["day"].dt.date)[["run_id", "model_name", "fold", "site_id", "day",
                                                               "y_true", "y_pred"]]
            db.upsert(c, "ml.backtest_predictions", p, keys=["run_id", "model_name", "site_id", "day"],
                      page_size=10000)
            db.upsert(c, "ml.feature_importance", importance.assign(run_id=run_id, model_name=selected),
                      keys=["run_id", "model_name", "feature"])
            c.execute(text("""INSERT INTO ml.model_versions(model_version, run_id, model_name, algorithm, params,
                    features, train_start, train_end, n_train_rows, backtest_wape, backtest_mae, backtest_rmse,
                    backtest_bias, baseline_wape, status, decision_reason, artifact_uri, mlflow_run_id, mlflow_version)
                    VALUES (:v,:r,:n,:a,CAST(:p AS jsonb),CAST(:f AS jsonb),:ts,:te,:nt,:w,:mae,:rmse,:b,:bw,
                            'candidate',:reason,:uri,:mr,:mv)"""),
                      {"v": version, "r": run_id, "n": selected, "a": spec.algorithm,
                       "p": json.dumps({**spec.params, "interval_q": final.interval_q, "tercile_accuracy": tacc}),
                       "f": json.dumps(final.features), "ts": final.train_start, "te": final.train_end,
                       "nt": final.n_train_rows, "w": float(cand["wape"]), "mae": float(cand["mae"]),
                       "rmse": float(cand["rmse"]), "b": float(cand["bias_pct"]), "bw": float(best_base),
                       "reason": reason, "uri": artifact_uri, "mr": ml_run, "mv": ml_version})
            if promote:
                c.execute(text("UPDATE ml.model_versions SET status='archived' WHERE status='production'"))
                c.execute(text("UPDATE ml.model_versions SET status='production', promoted_at=now() "
                               "WHERE model_version=:v"), {"v": version})
            else:
                c.execute(text("UPDATE ml.model_versions SET status='rejected' WHERE model_version=:v"),
                          {"v": version})
            folds = [{k: str(v) for k, v in asdict(f).items()} for f in bt.folds]
            c.execute(text("""UPDATE ml.training_runs SET status='success', finished_at=now(), folds=CAST(:f AS jsonb),
                              mlflow_run_id=:mr, decision=:d, notes=:n WHERE run_id=:r"""),
                      {"f": json.dumps(folds), "mr": ml_run, "d": reason, "r": run_id,
                       "n": f"selected={selected}; tercile_accuracy={tacc:.3f}"})
        if promote:
            tracking.set_champion_alias(ml_version)
        else:
            db.raise_alert("warning", "training", f"Nouveau modèle non promu : {reason}", {"version": version})

        labels, sil = segment_sites(long)
        persist_segments(labels)
        _prune_old_runs()
        out = {"run_id": run_id, "selected": selected, "version": version, "promoted": promote, "reason": reason,
               "summary": bt.summary.round(3).to_dict(orient="records"), "silhouette": sil,
               "tercile_accuracy": tacc}
        log.info("training done %s", {k: out[k] for k in ("selected", "version", "promoted", "reason")})
        return out
    except Exception as exc:
        with db.get_engine().begin() as c:
            c.execute(text("UPDATE ml.training_runs SET status='failed', finished_at=now(), notes=:e WHERE run_id=:r"),
                      {"e": str(exc)[:2000], "r": run_id})
        raise


def _prune_old_runs(keep: int = 8) -> None:
    """Les prédictions détaillées de backtest ne sont conservées que pour les `keep` derniers entraînements."""
    with db.get_engine().begin() as c:
        c.execute(text("""DELETE FROM ml.backtest_predictions WHERE run_id NOT IN (
                            SELECT run_id FROM ml.training_runs WHERE status='success'
                            ORDER BY started_at DESC LIMIT :k)"""), {"k": keep})


def production_model() -> tuple[str, FittedModel] | None:
    df = db.read_df("SELECT model_version, artifact_uri FROM ml.model_versions WHERE status='production'")
    if df.empty:
        return None
    v, uri = df.iloc[0]
    return v, load_artifact(v, uri)
