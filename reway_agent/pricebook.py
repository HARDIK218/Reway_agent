"""Price book: Reway's own resale prices per model, built from real sales rows.

Why not scraped prices: search results rarely contain prices and retailer scraping is fragile; the only trustworthy source is what Reway
actually sells working units for. Aggregation is deliberately conservative: it trims outliers, needs a minimum number of sales, and
stores a spread (P20/median/P80) so quotes carry a realistic range instead of a single number.
"""
import csv
import io
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from . import store
from .catalog import category_ids
from .lookup import book_key

MAX_PRICE = 20000.0


def percentile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolated percentile (q in 0..1) of an already sorted list."""
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def trim_outliers(vals: list[float]) -> list[float]:
    """Drop values outside 1.5 x IQR once there are enough points for the fence to mean something."""
    s = sorted(vals)
    if len(s) < 5:
        return s
    q1, q3 = percentile(s, 0.25), percentile(s, 0.75)
    iqr = q3 - q1
    return [v for v in s if q1 - 1.5 * iqr <= v <= q3 + 1.5 * iqr]


def parse_sales_csv(text: str, max_age_days: int = 365) -> tuple[list[dict], list[str]]:
    """CSV columns: category,model,price[,date][,condition]. Returns (valid rows, human-readable problems)."""
    rows, problems = [], []
    reader = csv.DictReader(io.StringIO(text))
    missing = {"category", "model", "price"} - set(reader.fieldnames or [])
    if missing:
        return [], [f"missing column(s): {', '.join(sorted(missing))}"]
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    for n, r in enumerate(reader, start=2):
        cat, model = (r.get("category") or "").strip(), (r.get("model") or "").strip()
        try:
            price = float((r.get("price") or "").replace(",", "").replace("$", ""))
        except ValueError:
            problems.append(f"row {n}: bad price '{r.get('price')}'"); continue
        if cat not in category_ids():
            problems.append(f"row {n}: unknown category '{cat}'"); continue
        if not model or not (0 < price <= MAX_PRICE):
            problems.append(f"row {n}: empty model or price out of range"); continue
        cond = (r.get("condition") or "working").strip().lower()
        if cond not in ("working", "refurbished", "good", "tested"):
            problems.append(f"row {n}: condition '{cond}' skipped (price book is for working units)"); continue
        d = (r.get("date") or "").strip()
        if d:
            try:
                dt = datetime.fromisoformat(d)
                if (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)) < cutoff:
                    problems.append(f"row {n}: sale older than {max_age_days} days skipped"); continue
            except ValueError:
                problems.append(f"row {n}: bad date '{d}'"); continue
        rows.append({"category": cat, "model": model, "price": price})
    return rows, problems


def aggregate(rows: list[dict], min_n: int = 3) -> tuple[list[dict], list[str]]:
    """Group sales by (category, normalised model) -> low/median/high. Returns (entries, skipped reasons)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["category"], book_key(r["model"]))].append(r)
    entries, skipped = [], []
    for (cat, key), rs in sorted(groups.items()):
        label = Counter(r["model"] for r in rs).most_common(1)[0][0]
        prices = trim_outliers([r["price"] for r in rs])
        if len(prices) < min_n:
            skipped.append(f"{label} ({cat}): only {len(prices)} usable sale(s), need {min_n}")
            continue
        entries.append({"category": cat, "model": label, "key": key, "n": len(prices),
                        "low": round(percentile(prices, 0.2), 2), "median": round(percentile(prices, 0.5), 2),
                        "high": round(percentile(prices, 0.8), 2)})
    return entries, skipped


def apply_entries(entries: list[dict], source: str) -> int:
    for e in entries:
        store.put_price_book(e["category"], e["key"], e["model"], e["low"], e["median"], e["high"], e["n"], source)
    return len(entries)


def age_days(updated_iso: str) -> int | None:
    try:
        dt = datetime.fromisoformat(updated_iso)
    except (ValueError, TypeError):
        return None
    return (datetime.now(timezone.utc) - (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))).days
