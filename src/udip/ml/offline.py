"""Backtest reproductible hors ligne à partir d'un export Parquet versionné par DVC (aucun service requis)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from udip.ml.backtest import run_backtest


def offline_backtest(data_path: str, out_path: str) -> dict[str, Any]:
    long = pd.read_parquet(data_path)
    long["day"] = pd.to_datetime(long["day"])
    for c in ("is_weekend", "is_holiday", "is_day_before_holiday", "is_day_after_holiday", "is_bridge",
              "is_school_holiday"):
        long[c] = long[c].astype("boolean").fillna(False).astype(bool)
    long = long[long["day"] <= long.loc[long["y"].notna(), "day"].max()]
    bt = run_backtest(long)
    out = {"data": data_path, "rows": int(long["y"].notna().sum()), "sites": int(long["site_id"].nunique()),
           "folds": [{"k": f.k, "test_start": str(f.test_start.date()), "test_end": str(f.test_end.date())}
                     for f in bt.folds],
           "models": {r.model_name: {"wape": round(r.wape, 3), "mae": round(r.mae, 2), "rmse": round(r.rmse, 2),
                                     "bias_pct": round(r.bias_pct, 3), "n": int(r.n)}
                      for r in bt.summary.itertuples(index=False)}}
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    return out
