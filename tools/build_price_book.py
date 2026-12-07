"""Build/refresh the price book from Reway's real sales.

Usage:
  python tools/build_price_book.py sales.csv                  # dry run: shows what would be written
  python tools/build_price_book.py sales.csv --apply --source "Reway sales 2026-Q4"
CSV columns: category,model,price[,date][,condition]   (see tools/sales_template.csv)
Rules: working units only; sales older than 365 days ignored; outliers trimmed; a model needs >= 3 sales (--min-n).
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from reway_agent import pricebook

ap = argparse.ArgumentParser()
ap.add_argument("csv"); ap.add_argument("--apply", action="store_true"); ap.add_argument("--min-n", type=int, default=3)
ap.add_argument("--source", default="Reway sales import"); ap.add_argument("--max-age-days", type=int, default=365)
a = ap.parse_args()
rows, problems = pricebook.parse_sales_csv(open(a.csv, newline="").read(), a.max_age_days)
entries, skipped = pricebook.aggregate(rows, a.min_n)
print(f"{len(rows)} valid sale rows -> {len(entries)} price-book entries ({len(skipped)} models skipped, {len(problems)} row problems)\n")
print(f"{'category':14} {'model':34} {'n':>3} {'low':>8} {'median':>8} {'high':>8}")
for e in entries: print(f"{e['category']:14} {e['model'][:34]:34} {e['n']:3} {e['low']:8.2f} {e['median']:8.2f} {e['high']:8.2f}")
for m in skipped + problems: print("  skipped:", m)
if a.apply: print(f"\nwrote {pricebook.apply_entries(entries, a.source)} entries")
else: print("\n(dry run, nothing written; add --apply)")
