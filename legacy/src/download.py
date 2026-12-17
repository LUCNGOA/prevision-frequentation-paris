"""Télécharge les passages quotidiens des compteurs vélo de Paris (open data Ville de Paris), par mois."""
import requests, time, sys, io, pandas as pd, pathlib
B = "https://opendata.paris.fr/api/explore/v2.1/catalog/datasets/comptage-velo-donnees-compteurs/exports/csv"
out = pathlib.Path("data/monthly"); out.mkdir(parents=True, exist_ok=True)
def month_ranges(start="2023-01", end="2026-12"):
    for p in pd.period_range(start, end, freq="M"):
        yield p, p.start_time.strftime("%Y-%m-%d"), (p+1).start_time.strftime("%Y-%m-%d")
for p, a, b in month_ranges(*sys.argv[1:3]) if len(sys.argv) > 2 else month_ranges():
    f = out / f"{p}.csv"
    if f.exists() and f.stat().st_size > 100: continue
    params = {
      "select": "id_compteur, name, date_format(date,'YYYY-MM-dd') as jour, sum(sum_counts) as passages, avg(coordinates) as dummy",
      "group_by": "id_compteur, name, date_format(date,'YYYY-MM-dd')",
      "where": f"date >= '{a}' AND date < '{b}'",
      "delimiter": ",",
    }
    params["select"] = "id_compteur, name, date_format(date,'YYYY-MM-dd') as jour, sum(sum_counts) as passages"
    for attempt in range(3):
        try:
            r = requests.get(B, params=params, timeout=90)
            if r.status_code == 200 and len(r.content) > 50:
                f.write_bytes(r.content); print(p, "ok", len(r.content), flush=True); break
            print(p, "HTTP", r.status_code, r.text[:150], flush=True)
        except Exception as e:
            print(p, "err", str(e)[:120], flush=True)
        time.sleep(3)
