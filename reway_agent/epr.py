"""Editable CPCB Schedule-I EPR credit rate table (INR/kg).

India E-Waste (Management) Amendment Rules (Rule 15(9), G.S.R. 164(E), Mar 2024) define a
certificate trading band of 30% (floor) to 100% (ceiling) of Environmental Compensation (EC).
Actual bilateral prices and Delhi High Court litigation evolve over time, so rates live in
SQLite and are staff-editable — never hardcoded inside pricing formulas.
"""
from datetime import datetime, timezone

from . import store

# Default editable EPR schedules (INR/kg). Marked clearly as editable benchmarks.
DEFAULT_SCHEDULES = [
    (
        "ITEW_CORE",
        "ITEW",
        "IT & Telecom — Laptops, Desktops, Servers, Phones, Tablets",
        22.0, 26.0, 73.0, 22.0,
        "Editable benchmark (30%–100% EC band, ~₹22/kg floor cited under G.S.R. 164(E)). Confirm current CPCB portal rate before binding bids.",
    ),
    (
        "ITEW_PERIPH",
        "ITEW",
        "IT Peripherals — Monitors, Printers, Network Gear, Storage, Parts",
        18.0, 22.0, 60.0, 18.0,
        "Editable benchmark for Schedule-I IT peripherals. Confirm current CPCB portal rate.",
    ),
    (
        "CEEW_LARGE",
        "CEEW",
        "Large Consumer Appliances — ACs, Fridges, Washing Machines, TVs",
        15.0, 20.0, 50.0, 15.0,
        "Editable benchmark for large CEEW appliances (subject to ongoing High Court litigation).",
    ),
    (
        "CEEW_SMALL",
        "CEEW",
        "Small Electricals — Microwaves, Fans, Coolers, Geysers, Cooktops",
        12.0, 16.0, 40.0, 12.0,
        "Editable benchmark for small consumer electricals.",
    ),
    (
        "BATT_LEAD",
        "BATT",
        "Battery Waste — UPS & Lead-Acid Units (BWMR 2022)",
        10.0, 14.0, 35.0, 10.0,
        "Editable benchmark for Battery Waste Management Rules, 2022 credits (separate portal stream).",
    ),
    (
        "BATT_LI",
        "BATT",
        "Battery Waste — Li-ion Packs (BWMR 2022)",
        18.0, 24.0, 60.0, 18.0,
        "Editable benchmark for Li-ion Battery Waste Management Rules, 2022 credits.",
    ),
    (
        "LAMP_HG",
        "CEEW",
        "Mercury Lamps — Fluorescent Tubes & CFLs",
        10.0, 12.0, 35.0, 10.0,
        "Editable benchmark for mercury-bearing lamps.",
    ),
    (
        "NON_EPR",
        "NONE",
        "Non-EPR / Raw Metal Scrap (Copper, Aluminium)",
        0.0, 0.0, 0.0, 0.0,
        "Raw sorted metal scrap typically carries no separate EPR certificate value.",
    ),
]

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
            c.execute(
                "INSERT OR IGNORE INTO epr_rates VALUES (?,?,?,?,?,?,?,?,?)",
                (*row, now),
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
