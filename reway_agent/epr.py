"""Editable CPCB Schedule-I EPR credit rate table (INR/kg).

India E-Waste (Management) Amendment Rules (Rule 15(9), G.S.R. 164(E), 8 Mar 2024) and
MoEFCC-approved CPCB EC Guidelines Table 3 (9 Sep 2024) set a 30% (floor) to 100% (ceiling)
Environmental Compensation (EC) trading band:
  - ITEW (IT & telecom): ₹34/kg floor to ₹112/kg ceiling
  - CEEW (consumer electronics & solar): ₹22/kg floor to ₹74/kg ceiling
  - LSEEW (large/small equipment): ₹23/kg floor to ₹76/kg ceiling

Rule 15(9) floor pricing faces ongoing Delhi High Court litigation (Blue Star interim order
24 Dec 2025), so all rates live in SQLite and remain staff-editable.
"""
from datetime import datetime, timezone

from . import store

EPR_TARGETS_BY_FY = [
    {"fy": "FY23-24", "target_pct": 60},
    {"fy": "FY24-25", "target_pct": 60},
    {"fy": "FY25-26", "target_pct": 70},
    {"fy": "FY26-27", "target_pct": 70},
    {"fy": "FY27-28+", "target_pct": 80},
]

# CPCB EC Guidelines Tables 1–2 (incl. ₹25/kg collection/transport + processing cost)
METAL_EC_BENCHMARKS = [
    {"metal": "Au", "label": "Gold", "unit": "g", "floor_inr": 772.0, "ceiling_inr": 2575.0},
    {"metal": "Cu", "label": "Copper", "unit": "kg", "floor_inr": 562.0, "ceiling_inr": 1875.0},
    {"metal": "Al", "label": "Aluminium", "unit": "kg", "floor_inr": 136.0, "ceiling_inr": 456.0},
    {"metal": "Fe", "label": "Iron", "unit": "kg", "floor_inr": 30.0, "ceiling_inr": 101.0},
]

LITIGATION_NOTE = (
    "Rule 15(9) floor prices remain on the books amid Delhi HC challenges "
    "(interim relief on trader floor declarations, 24 Dec 2025). Verify live portal settlement rates."
)

# Default editable EPR schedules (INR/kg) aligned to CPCB Table 3 (G.S.R. 164(E), 9 Sep 2024 guidelines).
DEFAULT_SCHEDULES = [
    (
        "ITEW_CORE",
        "ITEW",
        "IT & Telecom — Laptops, Desktops, Servers, Phones, Tablets",
        34.0, 42.0, 112.0, 34.0,
        "CPCB Table 3 ITEW (30%–100% EC band: ₹34 floor / ₹112 ceiling; GST e-invoice mandatory since 7 Jul 2026).",
    ),
    (
        "ITEW_PERIPH",
        "ITEW",
        "IT Peripherals — Monitors, Printers, Network Gear, Storage, Parts",
        34.0, 40.0, 112.0, 34.0,
        "CPCB Table 3 ITEW (₹34 floor / ₹112 ceiling). Confirm actual bilateral portal rate before binding bids.",
    ),
    (
        "CEEW_LARGE",
        "CEEW",
        "Large Consumer Appliances — ACs, Fridges, Washing Machines, TVs",
        22.0, 28.0, 74.0, 22.0,
        "CPCB Table 3 CEEW (₹22 floor / ₹74 ceiling; subject to ongoing Delhi HC litigation).",
    ),
    (
        "CEEW_SMALL",
        "LSEEW",
        "Small Electricals — Microwaves, Fans, Coolers, Geysers, Cooktops",
        23.0, 28.0, 76.0, 23.0,
        "CPCB Table 3 LSEEW (₹23 floor / ₹76 ceiling).",
    ),
    (
        "BATT_LEAD",
        "BATT",
        "Battery Waste — UPS & Lead-Acid Units (BWMR 2022)",
        10.0, 14.0, 35.0, 10.0,
        "Separate BWMR 2022 portal stream (Rule 4(14) recycled-content mandate begins Apr 2027).",
    ),
    (
        "BATT_LI",
        "BATT",
        "Battery Waste — Li-ion Packs (BWMR 2022)",
        18.0, 24.0, 60.0, 18.0,
        "BWMR 2022 Li-ion stream (GST e-invoice since 1 Jul 2026; black-mass export banned 10 Nov 2026).",
    ),
    (
        "LAMP_HG",
        "CEEW",
        "Mercury Lamps — Fluorescent Tubes & CFLs",
        22.0, 26.0, 74.0, 22.0,
        "CPCB Table 3 CEEW benchmark for mercury-bearing lamps (verify sub-category portal mapping).",
    ),
    (
        "NON_EPR",
        "NONE",
        "Non-EPR / Raw Metal Scrap (Copper, Aluminium)",
        0.0, 0.0, 0.0, 0.0,
        "Raw sorted metal scrap (Ch. 72–81) carries no separate EPR certificate value.",
    ),
]

# Legacy pre-Phase-1 untouched defaults -> upgraded safely without clobbering staff edits
_LEGACY_DEFAULTS = {
    "ITEW_CORE": (22.0, 73.0),
    "ITEW_PERIPH": (18.0, 60.0),
    "CEEW_LARGE": (15.0, 50.0),
    "CEEW_SMALL": (12.0, 40.0),
    "LAMP_HG": (10.0, 35.0),
}

CATEGORY_TO_SCHEDULE: dict[str, str] = {
    "smartphone": "ITEW_CORE",
    "tablet": "ITEW_CORE",
    "laptop": "ITEW_CORE",
    "desktop_pc": "ITEW_CORE",
    "server": "ITEW_CORE",
    "biometric_device": "ITEW_CORE",
    "card_swipe": "ITEW_CORE",
    "monitor_lcd": "ITEW_PERIPH",
    "monitor_crt": "ITEW_PERIPH",
    "printer": "ITEW_PERIPH",
    "network_gear": "ITEW_PERIPH",
    "keyboard_mouse": "ITEW_PERIPH",
    "loose_pcb": "ITEW_PERIPH",
    "telephone": "ITEW_PERIPH",
    "cartridge": "ITEW_PERIPH",
    "hard_disk": "ITEW_PERIPH",
    "ram": "ITEW_PERIPH",
    "processor": "ITEW_PERIPH",
    "pc_cabinet": "ITEW_PERIPH",
    "power_supply": "ITEW_PERIPH",
    "cpu_fan": "ITEW_PERIPH",
    "optical_drive": "ITEW_PERIPH",
    "charger": "ITEW_PERIPH",
    "bluetooth_device": "ITEW_PERIPH",
    "paper_shredder": "ITEW_PERIPH",
    "lamination_machine": "ITEW_PERIPH",
    "metal_detector": "ITEW_PERIPH",
    "meter": "ITEW_PERIPH",
    "window_ac": "CEEW_LARGE",
    "split_ac": "CEEW_LARGE",
    "washing_machine": "CEEW_LARGE",
    "refrigerator": "CEEW_LARGE",
    "tv_flat": "CEEW_LARGE",
    "water_dispenser": "CEEW_LARGE",
    "geyser": "CEEW_SMALL",
    "ceiling_fan": "CEEW_SMALL",
    "microwave": "CEEW_SMALL",
    "air_cooler": "CEEW_SMALL",
    "wall_fan": "CEEW_SMALL",
    "induction_cooktop": "CEEW_SMALL",
    "ups_lead_acid": "BATT_LEAD",
    "li_ion_battery": "BATT_LI",
    "tube_light": "LAMP_HG",
    "copper_cable": "NON_EPR",
    "copper_scrap": "NON_EPR",
    "aluminium_scrap": "NON_EPR",
}


def init_tables() -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS epr_rates (
                schedule_code TEXT PRIMARY KEY,
                category_group TEXT NOT NULL,
                label TEXT NOT NULL,
                rate_floor_inr_kg REAL NOT NULL,
                rate_market_inr_kg REAL NOT NULL,
                rate_ceiling_inr_kg REAL NOT NULL,
                active_rate_inr_kg REAL NOT NULL,
                source_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
        """)
        for row in DEFAULT_SCHEDULES:
            code, grp, lbl, flr, mkt, ceil, act, note = row
            c.execute("INSERT OR IGNORE INTO epr_rates VALUES (?,?,?,?,?,?,?,?,?)", (*row, now))
            if code in _LEGACY_DEFAULTS:
                old_flr, old_ceil = _LEGACY_DEFAULTS[code]
                # Only migrate rows that still sit on the old mistaken default values
                c.execute(
                    """UPDATE epr_rates SET category_group=?, rate_floor_inr_kg=?, rate_market_inr_kg=?,
                       rate_ceiling_inr_kg=?, active_rate_inr_kg=?, source_note=?, updated_at=?
                       WHERE schedule_code=? AND rate_floor_inr_kg=? AND rate_ceiling_inr_kg=? AND active_rate_inr_kg=?""",
                    (grp, flr, mkt, ceil, act, note, now, code, old_flr, old_ceil, old_flr),
                )


def list_rates() -> list[dict]:
    init_tables()
    with store._conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM epr_rates ORDER BY schedule_code")]


def update_rate(
    schedule_code: str,
    active_rate_inr_kg: float,
    rate_floor_inr_kg: float | None = None,
    rate_market_inr_kg: float | None = None,
    rate_ceiling_inr_kg: float | None = None,
    source_note: str | None = None,
) -> dict | None:
    init_tables()
    if active_rate_inr_kg < 0 or active_rate_inr_kg > 500:
        raise ValueError("EPR rate must be between ₹0 and ₹500 per kg.")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with store._conn() as c:
        row = c.execute("SELECT * FROM epr_rates WHERE schedule_code=?", (schedule_code,)).fetchone()
        if not row:
            return None
        floor = row["rate_floor_inr_kg"] if rate_floor_inr_kg is None else max(0.0, rate_floor_inr_kg)
        mkt = row["rate_market_inr_kg"] if rate_market_inr_kg is None else max(0.0, rate_market_inr_kg)
        ceil = row["rate_ceiling_inr_kg"] if rate_ceiling_inr_kg is None else max(floor, rate_ceiling_inr_kg)
        note = row["source_note"] if source_note is None else source_note[:300]
        c.execute(
            """UPDATE epr_rates SET rate_floor_inr_kg=?, rate_market_inr_kg=?, rate_ceiling_inr_kg=?,
               active_rate_inr_kg=?, source_note=?, updated_at=? WHERE schedule_code=?""",
            (floor, mkt, ceil, active_rate_inr_kg, note, now, schedule_code),
        )
        return dict(c.execute("SELECT * FROM epr_rates WHERE schedule_code=?", (schedule_code,)).fetchone())


def rate_for_category(category: str, mode: str = "active") -> dict:
    """Return {schedule_code, category_group, rate_inr_kg, floor_inr_kg, ceiling_inr_kg, source_note}."""
    init_tables()
    code = CATEGORY_TO_SCHEDULE.get(category, "ITEW_PERIPH")
    with store._conn() as c:
        row = c.execute("SELECT * FROM epr_rates WHERE schedule_code=?", (code,)).fetchone()
    if not row:
        return {"schedule_code": "NON_EPR", "category_group": "NONE", "rate_inr_kg": 0.0, "floor_inr_kg": 0.0, "ceiling_inr_kg": 0.0, "source_note": ""}
    col = {"floor": "rate_floor_inr_kg", "market": "rate_market_inr_kg", "ceiling": "rate_ceiling_inr_kg"}.get(mode, "active_rate_inr_kg")
    return {
        "schedule_code": row["schedule_code"],
        "category_group": row["category_group"],
        "rate_inr_kg": float(row[col]),
        "floor_inr_kg": float(row["rate_floor_inr_kg"]),
        "ceiling_inr_kg": float(row["rate_ceiling_inr_kg"]),
        "source_note": row["source_note"],
    }
