"""Import Reway's own refurbished/resale prices into the price book (the pricing source of truth for working devices).

CSV columns: category,model,low,median,high,n,source     e.g.  laptop,Dell Latitude 5420,280,330,390,12,"Reway sales Q4"
Usage: python -I tools/import_price_book.py prices.csv
"""
import csv, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from reway_agent.catalog import category_ids
from reway_agent.lookup import book_key
from reway_agent import store

n = 0
for row in csv.DictReader(open(sys.argv[1], newline="")):
    cat = row["category"].strip()
    if cat not in category_ids():
        sys.exit(f"unknown category '{cat}' (valid: {', '.join(category_ids())})")
    lo, med, hi = float(row["low"]), float(row["median"]), float(row["high"])
    if not (0 < lo <= med <= hi):
        sys.exit(f"bad price range for {row['model']}: need low <= median <= high")
    store.put_price_book(cat, book_key(row["model"]), row["model"].strip(), lo, med, hi, int(row.get("n") or 1), row.get("source", "import"))
    n += 1
print(f"imported {n} rows")
