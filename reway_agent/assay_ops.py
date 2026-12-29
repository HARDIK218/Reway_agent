"""Downstream smelter assay settlement, cash-conversion cycle, and dual-weighment pilferage dispute ledger."""
from datetime import date, datetime, timezone

from . import audit, store

VALID_METALS = {"Au", "Cu", "Al", "Fe", "Li", "Co", "Ni", "Mn"}
VALID_UMPIRE = {"none", "pending", "settled"}


def init_tables() -> None:
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS assay_lots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                form6_lot_ref TEXT NOT NULL,
                metal TEXT NOT NULL,
                gross_lot_kg REAL NOT NULL,
                moisture_pct REAL DEFAULT 0.0,
                provisional_inr REAL DEFAULT 0.0,
                final_assay_inr REAL DEFAULT 0.0,
                tc_rc_fee_inr REAL DEFAULT 0.0,
                umpire_status TEXT DEFAULT 'none',
                payout_date TEXT DEFAULT '',
                rcm_paid_date TEXT DEFAULT '',
                assay_settled_date TEXT DEFAULT '',
                epr_sold_date TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS weighment_disputes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                site TEXT NOT NULL,
                seal_no TEXT DEFAULT '',
                site_dispatch_kg REAL NOT NULL,
                plant_receipt_kg REAL NOT NULL,
                variance_pct REAL NOT NULL,
                eway_bill_no TEXT DEFAULT '',
                eway_valid_until TEXT DEFAULT '',
                dispute_flag INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _days_between(a: str, b: str) -> int | None:
    if not a or not b:
        return None
    try:
        return max(0, (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days)
    except ValueError:
        return None


def add_assay(
    deal_id: str,
    form6_lot_ref: str,
    metal: str,
    gross_lot_kg: float,
    moisture_pct: float = 0.0,
    provisional_inr: float = 0.0,
    final_assay_inr: float = 0.0,
    tc_rc_fee_inr: float = 0.0,
    umpire_status: str = "none",
    payout_date: str = "",
    rcm_paid_date: str = "",
    assay_settled_date: str = "",
    epr_sold_date: str = "",
    actor: str = "staff",
) -> dict:
    init_tables()
    if metal not in VALID_METALS:
        raise ValueError(f"Invalid metal '{metal}'.")
    if umpire_status not in VALID_UMPIRE:
        raise ValueError("umpire_status must be none, pending, or settled.")
    if gross_lot_kg <= 0:
        raise ValueError("gross_lot_kg must be positive.")
    now = _now()
    with store._conn() as c:
        cur = c.execute(
            """INSERT INTO assay_lots (
                deal_id, form6_lot_ref, metal, gross_lot_kg, moisture_pct,
                provisional_inr, final_assay_inr, tc_rc_fee_inr, umpire_status,
                payout_date, rcm_paid_date, assay_settled_date, epr_sold_date, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (deal_id, form6_lot_ref[:60], metal, float(gross_lot_kg), float(moisture_pct or 0.0),
             float(provisional_inr or 0.0), float(final_assay_inr or 0.0), float(tc_rc_fee_inr or 0.0), umpire_status,
             payout_date[:10], rcm_paid_date[:10], assay_settled_date[:10], epr_sold_date[:10], now),
        )
        row = dict(c.execute("SELECT * FROM assay_lots WHERE id=?", (cur.lastrowid,)).fetchone())
    audit.record_event(deal_id, actor, "assay_recorded", {"form6_lot_ref": form6_lot_ref, "metal": metal, "final_assay_inr": final_assay_inr})
    return row


def list_assays(deal_id: str) -> dict:
    init_tables()
    with store._conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM assay_lots WHERE deal_id=? ORDER BY id DESC", (deal_id,))]
    tot_prov = tot_net = 0.0
    cycle_days = []
    open_cash = 0.0
    for r in rows:
        net_assay = round(float(r["final_assay_inr"]) - float(r["tc_rc_fee_inr"]), 2)
        var_inr = round(net_assay - float(r["provisional_inr"]), 2)
        var_pct = round(100.0 * var_inr / r["provisional_inr"], 1) if r["provisional_inr"] else 0.0
        r["net_assay_inr"] = net_assay
        r["variance_inr"] = var_inr
        r["variance_pct"] = var_pct
        r["suggest_credit_note"] = abs(var_pct) >= 5.0 and r["final_assay_inr"] > 0
        r["dry_kg"] = round(float(r["gross_lot_kg"]) * (1.0 - float(r["moisture_pct"]) / 100.0), 2)
        tot_prov += float(r["provisional_inr"])
        tot_net += net_assay
        d_assay = _days_between(r["payout_date"], r["assay_settled_date"])
        d_epr = _days_between(r["payout_date"], r["epr_sold_date"])
        if d_epr is not None:
            cycle_days.append(d_epr)
        elif d_assay is not None:
            cycle_days.append(d_assay)
        else:
            open_cash += float(r["provisional_inr"])
    return {
        "rows": rows,
        "summary": {
            "count": len(rows),
            "total_provisional_inr": round(tot_prov, 2),
            "total_net_assay_inr": round(tot_net, 2),
            "net_true_up_inr": round(tot_net - tot_prov, 2),
            "avg_ccc_days": round(sum(cycle_days) / len(cycle_days), 1) if cycle_days else None,
            "open_unsettled_inr": round(open_cash, 2),
        },
    }


def add_weighment(
    deal_id: str,
    site: str,
    site_dispatch_kg: float,
    plant_receipt_kg: float,
    seal_no: str = "",
    eway_bill_no: str = "",
    eway_valid_until: str = "",
    notes: str = "",
    actor: str = "staff",
) -> dict:
    init_tables()
    if site_dispatch_kg <= 0 or plant_receipt_kg < 0:
        raise ValueError("site_dispatch_kg must be positive and plant_receipt_kg non-negative.")
    var_pct = round(100.0 * (float(plant_receipt_kg) - float(site_dispatch_kg)) / float(site_dispatch_kg), 2)
    dispute = abs(var_pct) > 5.0
    now = _now()
    with store._conn() as c:
        cur = c.execute(
            """INSERT INTO weighment_disputes (
                deal_id, site, seal_no, site_dispatch_kg, plant_receipt_kg, variance_pct,
                eway_bill_no, eway_valid_until, dispute_flag, notes, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (deal_id, (site or "Pickup Site")[:120], seal_no[:60], float(site_dispatch_kg), float(plant_receipt_kg),
             var_pct, eway_bill_no[:40], eway_valid_until[:10], int(dispute), notes[:200], now),
        )
        row = dict(c.execute("SELECT * FROM weighment_disputes WHERE id=?", (cur.lastrowid,)).fetchone())
    row["dispute_flag"] = bool(row["dispute_flag"])
    audit.record_event(deal_id, actor, "dual_weighment_logged", {"site": site, "variance_pct": var_pct, "dispute": dispute})
    return row


def list_weighments(deal_id: str) -> list[dict]:
    init_tables()
    today_s = date.today().isoformat()
    with store._conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM weighment_disputes WHERE deal_id=? ORDER BY id DESC", (deal_id,))]
    for r in rows:
        r["dispute_flag"] = bool(r["dispute_flag"])
        r["eway_expired"] = bool(r["eway_valid_until"] and r["eway_valid_until"][:10] < today_s)
    return rows
