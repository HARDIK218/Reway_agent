"""Refresh reway_agent/data/prices.json metal prices from the World Bank Pink Sheet monthly workbook.

Usage: python -I tools/update_prices.py datasets/raw/pink_sheet/CMO-Historical-Data-Monthly.xlsx
Pink Sheet covers Au, Ag, Cu, Al (+Pt, Ni, Sn, Pb, Zn). It has NO palladium, cobalt or steel scrap:
those stay as manual placeholders and are marked as such in prices.json.
"""
import json, sys
from pathlib import Path
import pandas as pd

TROY_OZ_G, MT_G = 31.1034768, 1_000_000
SHEET_COL = {"Au": ("Gold", TROY_OZ_G), "Ag": ("Silver", TROY_OZ_G), "Cu": ("Copper", MT_G), "Al": ("Aluminum", MT_G)}

df = pd.read_excel(sys.argv[1], sheet_name="Monthly Prices", header=None)
hdr = df.iloc[4].tolist()
body = df.iloc[6:].copy()
body = body[body[0].astype(str).str.match(r"^\d{4}M\d{2}$")]
out_path = Path(__file__).parent.parent / "reway_agent" / "data" / "prices.json"
p = json.loads(out_path.read_text())
sources = p.get("price_sources", {})
for sym, (col, div) in SHEET_COL.items():
    s = pd.to_numeric(body[hdr.index(col)], errors="coerce")
    valid = body[s.notna()]
    month, val = valid.iloc[-1, 0], float(s.dropna().iloc[-1])
    last3 = float(s.dropna().iloc[-3:].mean())
    p["usd_per_g"][sym] = round(last3 / div, 6)           # 3-month mean smooths month-to-month noise
    sources[sym] = f"World Bank Pink Sheet, mean of last 3 months to {month} (latest {val:g} per {'troy oz' if div == TROY_OZ_G else 'mt'})"
for sym in p["usd_per_g"]:
    sources.setdefault(sym, "MANUAL PLACEHOLDER (not in Pink Sheet)")
p["price_sources"] = sources
p["price_month"] = str(valid.iloc[-1, 0])
out_path.write_text(json.dumps(p, indent=2))
print(json.dumps({k: p["usd_per_g"][k] for k in p["usd_per_g"]}, indent=1)); print(sources)
