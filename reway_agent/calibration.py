"""Actual-vs-Bid calibration loop: tracks real intake weights & realized proceeds against bids."""
from datetime import datetime, timezone

from . import audit, deal_engine, store


def init_tables() -> None:
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS deal_actuals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                category TEXT NOT NULL,
                expected_qty INTEGER DEFAULT 0,
                actual_qty INTEGER DEFAULT 0,
                expected_kg REAL DEFAULT 0.0,
                actual_kg REAL DEFAULT 0.0,
                bid_total_inr REAL DEFAULT 0.0,
                actual_realized_inr REAL DEFAULT 0.0,
                actual_logistics_inr REAL DEFAULT 0.0,
                actual_wipe_inr REAL DEFAULT 0.0,
                notes TEXT DEFAULT '',
                recorded_at TEXT NOT NULL
            )
        """)


def record_actual(
    deal_id: str,
    category: str,
    actual_qty: int,
    actual_kg: float,
    actual_realized_inr: float,
    actual_logistics_inr: float = 0.0,
    actual_wipe_inr: float = 0.0,
    notes: str = "",
    actor: str = "staff",
) -> dict:
    init_tables()
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    matching = [l for l in deal["lines"] if l["category"] == category]
    exp_qty = sum(int(l["qty"]) for l in matching)
    exp_kg = round(sum(float(l["total_kg"]) for l in matching), 2)
    bid_total = round(sum(float(l["bid_unit_inr"]) * int(l["qty"]) for l in matching), 2)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with store._conn() as c:
        cur = c.execute(
            """INSERT INTO deal_actuals (
                deal_id, category, expected_qty, actual_qty, expected_kg, actual_kg,
                bid_total_inr, actual_realized_inr, actual_logistics_inr, actual_wipe_inr, notes, recorded_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (deal_id, category, exp_qty, int(actual_qty), exp_kg, float(actual_kg),
             bid_total, float(actual_realized_inr), float(actual_logistics_inr), float(actual_wipe_inr), notes[:200], now),
        )
        row = dict(c.execute("SELECT * FROM deal_actuals WHERE id=?", (cur.lastrowid,)).fetchone())
    audit.record_event(deal_id, actor, "actual_recorded", {"category": category, "actual_realized_inr": actual_realized_inr, "actual_kg": actual_kg})
    return row


def variance_report(deal_id: str | None = None) -> dict:
    init_tables()
    sql = "SELECT * FROM deal_actuals"
    params: list = []
    if deal_id:
        sql += " WHERE deal_id=?"
        params.append(deal_id)
    sql += " ORDER BY recorded_at DESC"
    with store._conn() as c:
        rows = [dict(r) for r in c.execute(sql, params)]

    by_cat: dict[str, dict] = {}
    total_bid = total_realized = total_extra_costs = 0.0
    for r in rows:
        net_actual = r["actual_realized_inr"] - r["actual_logistics_inr"] - r["actual_wipe_inr"]
        r["net_actual_inr"] = round(net_actual, 2)
        r["variance_inr"] = round(net_actual - r["bid_total_inr"], 2)
        r["variance_pct"] = round(100.0 * r["variance_inr"] / r["bid_total_inr"], 1) if r["bid_total_inr"] else 0.0
        total_bid += r["bid_total_inr"]
        total_realized += r["actual_realized_inr"]
        total_extra_costs += r["actual_logistics_inr"] + r["actual_wipe_inr"]

        bucket = by_cat.setdefault(r["category"], {"category": r["category"], "records": 0, "bid_inr": 0.0, "net_actual_inr": 0.0, "actual_kg": 0.0, "expected_kg": 0.0})
        bucket["records"] += 1
        bucket["bid_inr"] += r["bid_total_inr"]
        bucket["net_actual_inr"] += net_actual
        bucket["actual_kg"] += r["actual_kg"]
        bucket["expected_kg"] += r["expected_kg"]

    suggestions = []
    for cat, b in sorted(by_cat.items()):
        if b["bid_inr"] <= 0:
            continue
        pct = round(100.0 * (b["net_actual_inr"] - b["bid_inr"]) / b["bid_inr"], 1)
        b["variance_pct"] = pct
        if abs(pct) >= 10.0:
            direction = "raise" if pct > 0 else "lower"
            suggestions.append({
                "category": cat,
                "direction": direction,
                "variance_pct": pct,
                "message": f"{cat}: realized {pct:+.1f}% vs bid baseline — consider {direction}ing target margin/rate assumption.",
            })

    net_total = round(total_realized - total_extra_costs, 2)
    return {
        "rows": rows,
        "by_category": list(by_cat.values()),
        "suggestions": suggestions,
        "summary": {
            "records": len(rows),
            "total_bid_inr": round(total_bid, 2),
            "total_realized_inr": round(total_realized, 2),
            "total_extra_costs_inr": round(total_extra_costs, 2),
            "net_margin_inr": round(net_total - total_bid, 2),
            "margin_pct": round(100.0 * (net_total - total_bid) / total_realized, 1) if total_realized else 0.0,
        },
    }
