"""Battery Waste Management Rules (BWMR 2022 + Jul 2026 CPCB Guidelines), black-mass & IATA DGR 67th Ed. module.

Enforces:
  - DGFT Notification No. 49/2026-27 (10 Nov 2026): blocks export of Li-ion black mass (HS 85491400)
  - CPCB July 2026 R2/R3/R4 tiering, discharge voltage/temp logs & 3m fire separation check
  - IATA DGR 67th Ed. (1 Jan 2026): <=30% SoC rule + UN 38.3 QR readiness (UN 3480/3481/3551/3552/3556/3558)
  - BWMR Rule 4(14) domestic recycled-content mandate schedule (effective Apr 2027)
"""
from datetime import datetime, timezone

from . import audit, store

VALID_CHEM = {"LCO", "NMC", "LFP", "PbA"}
VALID_TIERS = {"R2", "R3", "R4"}
VALID_UN = {"UN 3480", "UN 3481", "UN 3551", "UN 3552", "UN 3556", "UN 3558"}
VALID_DEST = {"domestic", "export"}

# Indicative editable benchmarks reflecting Nov 2026 LCO/LFP spread (LCO volatile, LFP ~1/11th of LCO)
BLACK_MASS_BENCHMARKS = [
    {"chemistry": "LCO", "label": "Lithium Cobalt Oxide (laptops/phones)", "inr_per_kg": 980.0, "volatility": "High (~73% 3-wk swings)"},
    {"chemistry": "NMC", "label": "Nickel Manganese Cobalt (EV/power tools)", "inr_per_kg": 620.0, "volatility": "High"},
    {"chemistry": "LFP", "label": "Lithium Iron Phosphate (solar/UPS)", "inr_per_kg": 88.0, "volatility": "Moderate (~1/11th LCO)"},
    {"chemistry": "PbA", "label": "Lead-Acid (UPS / inverter)", "inr_per_kg": 115.0, "volatility": "Stable (~93% EPR fulfillment)"},
]

RECYCLED_CONTENT_SCHEDULE = [
    {"stream": "Portable & EV", "FY27_28": "5%", "FY28_29": "10%", "FY29_30": "15%", "FY30_31+": "20%"},
    {"stream": "Automotive & Industrial", "FY27_28": "35%", "FY28_29": "35%", "FY29_30": "40%", "FY30_31+": "40%"},
]


def init_tables() -> None:
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS battery_lots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                lot_ref TEXT NOT NULL,
                chemistry TEXT NOT NULL,
                facility_tier TEXT DEFAULT 'R2',
                net_kg REAL NOT NULL,
                black_mass_kg REAL DEFAULT 0.0,
                soc_pct REAL DEFAULT 0.0,
                voltage_v REAL DEFAULT 0.0,
                temp_c REAL DEFAULT 25.0,
                discharge_verified INTEGER DEFAULT 0,
                fire_sep_ok INTEGER DEFAULT 0,
                destination TEXT DEFAULT 'domestic',
                form10_no TEXT DEFAULT '',
                un_code TEXT DEFAULT 'UN 3480',
                un383_qr_ready INTEGER DEFAULT 0,
                est_value_inr REAL DEFAULT 0.0,
                flags_json TEXT DEFAULT '[]',
                created_at TEXT NOT NULL
            )
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def list_lots(deal_id: str) -> list[dict]:
    import json
    init_tables()
    with store._conn() as c:
        rows = c.execute("SELECT * FROM battery_lots WHERE deal_id=? ORDER BY id DESC", (deal_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["flags"] = json.loads(d.pop("flags_json") or "[]")
        d["discharge_verified"] = bool(d["discharge_verified"])
        d["fire_sep_ok"] = bool(d["fire_sep_ok"])
        d["un383_qr_ready"] = bool(d["un383_qr_ready"])
        out.append(d)
    return out


def add_lot(
    deal_id: str,
    lot_ref: str,
    chemistry: str,
    net_kg: float,
    facility_tier: str = "R2",
    black_mass_kg: float = 0.0,
    soc_pct: float = 25.0,
    voltage_v: float = 0.0,
    temp_c: float = 25.0,
    discharge_verified: bool = False,
    fire_sep_ok: bool = False,
    destination: str = "domestic",
    form10_no: str = "",
    un_code: str = "UN 3480",
    un383_qr_ready: bool = False,
    actor: str = "staff",
) -> dict:
    import json
    init_tables()
    chem = chemistry.strip()
    if chem not in VALID_CHEM:
        raise ValueError(f"Invalid chemistry '{chem}'. Choose from: LCO, NMC, LFP, PbA.")
    tier = facility_tier.strip().upper()
    if tier not in VALID_TIERS:
        raise ValueError("facility_tier must be R2, R3, or R4.")
    dest = destination.strip().lower()
    if dest not in VALID_DEST:
        raise ValueError("destination must be 'domestic' or 'export'.")
    if net_kg <= 0:
        raise ValueError("net_kg must be positive.")
    bm_kg = max(0.0, float(black_mass_kg or 0.0))
    # Hard regulatory block: DGFT Notification No. 49/2026-27 (10 Nov 2026)
    if dest == "export" and chem in ("LCO", "NMC", "LFP") and bm_kg > 0:
        raise ValueError("BLOCKED — DGFT Notification 49/2026-27 (10 Nov 2026) prohibits export of Li-ion black mass (HS 85491400). Route to domestic R3/R4 refiner.")

    un = un_code.strip().upper()
    if un not in VALID_UN:
        raise ValueError(f"Invalid UN code '{un}'.")

    flags = []
    if chem in ("LCO", "NMC", "LFP"):
        if float(soc_pct) > 30.0:
            flags.append("iata_soc_over_30pct")
        if not un383_qr_ready:
            flags.append("un383_qr_missing")
        if not discharge_verified:
            flags.append("discharge_log_pending")
        if not fire_sep_ok:
            flags.append("fire_separation_check")
        if float(temp_c) > 45.0:
            flags.append("thermal_alert_over_45c")
    if not (form10_no or "").strip():
        flags.append("form10_manifest_pending")

    bm_rate = next((b["inr_per_kg"] for b in BLACK_MASS_BENCHMARKS if b["chemistry"] == chem), 100.0)
    est_val = round((bm_kg if bm_kg > 0 else float(net_kg) * (0.55 if chem != "PbA" else 0.7)) * bm_rate, 2)
    now = _now()
    with store._conn() as c:
        cur = c.execute(
            """INSERT INTO battery_lots (
                deal_id, lot_ref, chemistry, facility_tier, net_kg, black_mass_kg, soc_pct, voltage_v, temp_c,
                discharge_verified, fire_sep_ok, destination, form10_no, un_code, un383_qr_ready, est_value_inr, flags_json, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (deal_id, (lot_ref or "BATT-01")[:60], chem, tier, float(net_kg), bm_kg, float(soc_pct), float(voltage_v), float(temp_c),
             int(bool(discharge_verified)), int(bool(fire_sep_ok)), dest, (form10_no or "")[:60], un, int(bool(un383_qr_ready)), est_val, json.dumps(flags), now),
        )
        row = dict(c.execute("SELECT * FROM battery_lots WHERE id=?", (cur.lastrowid,)).fetchone())
    audit.record_event(deal_id, actor, "battery_lot_recorded", {"lot_ref": lot_ref, "chemistry": chem, "black_mass_kg": bm_kg, "flags": flags})
    row["flags"] = json.loads(row.pop("flags_json") or "[]")
    row["discharge_verified"] = bool(row["discharge_verified"])
    row["fire_sep_ok"] = bool(row["fire_sep_ok"])
    row["un383_qr_ready"] = bool(row["un383_qr_ready"])
    return row
