"""Reway's rate card: flat buy prices per piece or per kg, consolidated from every tab of the company's price workbook.

Each tab is one price source; an item keeps every source's quote and the quote pays the HIGHEST (per-kg rates are
compared using the unit's weight). The card is the payout Reway offers, so no margin is applied on top. Category -> rate-card
item rules live in RULES. A rule with a regex picks a variant from the customer's text (model/note);
when nothing matches, the LOWEST variant is used and the quote says so. Mappings marked assumed
(no row in the sheet for that device type) are flagged on the quote too.
"""
import csv
import io
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

BUNDLED = Path(__file__).parent / "data" / "rate_card.json"
MAX_PRICE = 1_000_000

# category -> [(regex or None, item name, assumed)]. First rule whose regex matches AND whose item is on the card wins,
# so later None rules are fallbacks. assumed: "" (exact), "variant" (size/type guessed), "general" (no row for this device type).
RULES: dict[str, list[tuple]] = {
    "smartphone": [(None, "Mobile Phone", "")], "tablet": [(None, "Tablet", "")], "laptop": [(None, "Laptop", "")],
    "desktop_pc": [(r"all.?in.?one|\baio\b", "All-in-One Desktop", ""), (None, "Computer CPU", "")],
    "monitor_lcd": [(None, "Monitor (LCD)", "")],
    "monitor_crt": [(r"\b(tvs?|televisions?)\b", "CRT TV", ""), (None, "Monitor (CRT)", "")],
    "printer": [(r"scan", "Scanner", ""), (r"\bfax", "Fax Machine", ""), (None, "Printer", ""),
                (None, "Printer Scanner Fax Machine", "")],
    "ups_lead_acid": [(r"\b100\s*ah\b", "Battery 100 AH", ""), (r"\b42\s*ah\b", "Battery 42 AH", ""),
                      (r"battery only|only (the )?batter|just (the )?batter", "UPS Battery", ""),
                      (r"without (the )?batter|no batter", "UPS (without battery)", ""), (None, "UPS", "")],
    "server": [(None, "Heavy E-Waste", "general")],
    "tv_flat": [(None, "LED TV", ""), (None, "Heavy E-Waste", "general")],
    "keyboard_mouse": [(r"\bmouse|\bmice", "Mouse", ""), (None, "Keyboard", ""), (None, "Light E-Waste", "general")],
    "network_gear": [(None, "Router / Modem", ""), (None, "Light E-Waste", "general")],
    "loose_pcb": [(None, "Motherboard / PCB", "")],
    "window_ac": [(None, "Window AC", "")],
    "split_ac": [(r"\b2(\.0)?\s*-?\s*(ton|t)\b", "AC 2 ton", ""), (r"\b1\.5\s*-?\s*(ton|t)\b", "AC 1.5 ton", ""),
                 (r"\b1(\.0)?\s*-?\s*(ton|t)\b", "AC 1 ton", ""), (None, "AC 1 ton", "variant")],
    "washing_machine": [(r"front", "Front Load Fully", ""), (r"top", "Top Load Fully", ""), (r"semi", "Semi Auto", ""),
                        (None, "Semi Auto", "variant")],
    "refrigerator": [(r"single", "Single Door Fridge", ""), (None, "Single Door Fridge", "variant")],
    "geyser": [(None, "Geyser", "")], "ceiling_fan": [(None, "Ceiling Fan", "")], "microwave": [(None, "Microwave", "")],
    "air_cooler": [(r"iron|metal", "Iron Cooler", ""), (r"plastic", "Plastic Cooler", ""), (None, "Plastic Cooler", "variant")],
    "telephone": [(None, "Telephone", "")], "cartridge": [(None, "Toner / Ink Cartridge", "")],
    "hard_disk": [(None, "Hard Disk", "")], "ram": [(None, "RAM", "")], "processor": [(None, "Processor (CPU chip)", "")],
    "pc_cabinet": [(None, "Computer Cabinet", "")], "power_supply": [(None, "SMPS / Power Supply", "")],
    "cpu_fan": [(None, "CPU Fan", "")], "optical_drive": [(None, "DVD Drive", "")],
    "charger": [(r"laptop|notebook", "Laptop Charger", ""), (None, "Mobile Charger / Power Adaptor", "")],
    "copper_cable": [(None, "Copper Power Cable", "")], "copper_scrap": [(None, "Copper Scrap", "")],
    "aluminium_scrap": [(None, "Aluminium Scrap", "")], "tube_light": [(None, "Tube Light / Lamp", "")],
    "water_dispenser": [(None, "Water Dispenser", "")], "paper_shredder": [(None, "Paper Shredder", "")],
    "lamination_machine": [(None, "Lamination Machine", "")], "wall_fan": [(None, "Wall Fan", "")],
    "induction_cooktop": [(None, "Induction Cooktop", "")], "biometric_device": [(None, "Biometric Machine", "")],
    "card_swipe": [(None, "Card Swipe Machine", "")], "metal_detector": [(None, "Hand-held Metal Detector", "")],
    "meter": [(None, "Omni Meter", "")],
}

def parse_sheet(text: str) -> tuple[list[dict], list[str]]:
    """Parse the price sheet CSV. Returns (items, problems). Cells like '150/Piece(CRT) 20/KG(LCD)' become two items."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return [], ["empty file"]
    head = [h.strip().lower() for h in rows[0]]
    try:
        ci = next(i for i, h in enumerate(head) if "item" in h)
        cp = next(i for i, h in enumerate(head) if "price" in h)
    except StopIteration:
        return [], ["header needs an 'Item' column and a 'Price' column"]
    items, problems = [], []
    for n, r in enumerate(rows[1:], start=2):
        if len(r) <= max(ci, cp) or not r[ci].strip():
            continue
        name, cell = " ".join(r[ci].split()), r[cp]
        found = re.findall(r"(\d[\d,]*\.?\d*)\s*/\s*(kg|piece|pc|pcs|unit)\s*(?:\(([^)]*)\))?", cell, flags=re.I)
        if not found:
            problems.append(f"row {n}: '{name}' has no usable price ('{cell.strip()}')")
            continue
        for amount, unit, qual in found:
            price = float(amount.replace(",", ""))
            if not 0 < price <= MAX_PRICE:
                problems.append(f"row {n}: '{name}' price {price} out of range")
                continue
            items.append({"name": f"{name} ({qual.strip()})" if qual.strip() and len(found) > 1 else name,
                          "unit": "KG" if unit.lower() == "kg" else "PIECE", "price": price})
    return items, problems


def path() -> Path:
    p = os.getenv("REWAY_RATE_CARD")
    return Path(p) if p and Path(p).exists() else BUNDLED


def save(items: list[dict], currency: str, source: str) -> None:
    out = Path(os.getenv("REWAY_RATE_CARD") or BUNDLED)
    out.write_text(json.dumps({"currency": currency.upper(), "source": source, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                               "items": items}, indent=1))
    _load_cache.clear()


_load_cache: dict[tuple[str, int], dict] = {}


def load() -> dict:
    p = path()
    try:
        mtime = p.stat().st_mtime_ns
        key = (str(p), mtime)
        if key not in _load_cache:
            _load_cache.clear()
            _load_cache[key] = json.loads(p.read_text())
        return _load_cache[key]
    except (OSError, ValueError):
        return {"currency": "INR", "items": []}


def _rules(category: str, card: dict | None = None) -> list[tuple] | None:
    custom = (card or load()).get("rules", {}).get(category)
    if custom:     # JSON overrides: third field may be true/false (old format) or "", "variant", "general"
        return [(r[0], r[1], r[2] if isinstance(r[2], str) else ("variant" if len(custom) > 1 else "general") if r[2] else "")
                for r in custom]
    return RULES.get(category)


def quotes(item: dict, card: dict | None = None) -> list[dict]:
    """All source prices for a card item: [{source, unit, price}]. Single-source cards (one price per item) still work."""
    if item.get("quotes"):
        return item["quotes"]
    return [{"source": (card or {}).get("source", "rate card"), "unit": item["unit"], "price": item["price"]}]


def best(q: list[dict], mass_kg: float) -> dict:
    """Highest offer among the quotes for one unit weighing mass_kg (per-kg prices are converted with that weight)."""
    return max(q, key=lambda x: x["price"] * (mass_kg if x["unit"] == "KG" else 1))


def match(category: str, text: str = "") -> dict | None:
    """Rate-card entry for a category (variant chosen from the text), or None.
    Result: name, unit, price (first source), quotes (all sources), currency, assumed ("", "variant", "general")."""
    card = load()
    rules = _rules(category, card)
    if not rules:
        return None
    by_name = {i["name"]: i for i in card.get("items", [])}
    t = text.lower()
    for rx, name, assumed in rules:
        if (rx is None or re.search(rx, t)) and name in by_name:
            q = quotes(by_name[name], card)
            return {"name": name, "unit": q[0]["unit"], "price": q[0]["price"], "quotes": q,
                    "currency": card.get("currency", "INR"), "assumed": assumed}
    return None


def infer_variant(category: str, text: str) -> str:
    """If the customer's text names exactly one rate-card variant for this category (e.g. '1.5 ton'), return its item name, else ''."""
    t = text.lower()
    names = {name for rx, name, _ in (_rules(category) or []) if rx and re.search(rx, t)}
    return names.pop() if len(names) == 1 else ""


# ---------------- consolidated workbook (every tab = one price source) ----------------
# (tab, row name lower-cased and squeezed) -> card items that row prices. Rows not listed are kept under "other".
# One row can price several items (e.g. a generic "AC SPLIT" rate applies to every tonnage).
_SPLIT = ["AC 1 ton", "AC 1.5 ton", "AC 2 ton"]
ROW_MAP: dict[str, dict[str, list[str]]] = {
    "Scrap Uncle": {"iron cooler": ["Iron Cooler"], "plastic cooler": ["Plastic Cooler"], "window ac": ["Window AC"],
                    "front load fully": ["Front Load Fully"], "top load fully": ["Top Load Fully"], "semi auto": ["Semi Auto"],
                    "geyser": ["Geyser"], "single door fridge": ["Single Door Fridge"], "ac 2 ton": ["AC 2 ton"],
                    "ac 1.5 ton": ["AC 1.5 ton"], "ac 1 ton": ["AC 1 ton"], "heavy e-waste": ["Heavy E-Waste"],
                    "light e-waste": ["Light E-Waste", "Router / Modem"],
                    "printer scanner fax machine": ["Printer", "Scanner", "Fax Machine"], "crt tv": ["CRT TV"],
                    "ceiling fan": ["Ceiling Fan"], "microwave": ["Microwave"], "ups": ["UPS"], "tablet": ["Tablet"],
                    "laptop": ["Laptop"], "mobile phone": ["Mobile Phone"], "computer cpu": ["Computer CPU"],
                    "monitor (crt)": ["Monitor (CRT)"], "monitor (lcd)": ["Monitor (LCD)"]},
    "PWL": {"laptop": ["Laptop"], "cpu": ["Computer CPU"], "refrigerator": ["Single Door Fridge"],
             "tubelight lamps": ["Tube Light / Lamp"], "water dispenser": ["Water Dispenser"]},
    "6R": {"laptops": ["Laptop"], "cpu": ["Computer CPU"], "scanner": ["Scanner"], "printer": ["Printer"],
           "tft monitor": ["Monitor (LCD)"], "keyboard": ["Keyboard"], "mouse": ["Mouse"],
             "toner box": ["Toner / Ink Cartridge"], "cartridge box": ["Toner / Ink Cartridge"], "beetle telephone": ["Telephone"]},
    "Sheet7": {"cpu": ["Computer CPU"], "tft": ["Monitor (LCD)"], "battery": ["UPS Battery"]},
    "Karo Sambhav": {"ups": ["UPS"], "cpu": ["Computer CPU"], "monitor crt": ["Monitor (CRT)"], "printer": ["Printer"],
                     "fax machine": ["Fax Machine"], "keyboard": ["Keyboard"], "ups battery": ["UPS Battery"], "mouse": ["Mouse"],
                     "monitor led/lcd": ["Monitor (LCD)"],
             "catridges": ["Toner / Ink Cartridge"], "telephones": ["Telephone"], "paper shredder": ["Paper Shredder"]},
    "EWRH": {"small ups 600 va": ["UPS"], "100 ah battery": ["Battery 100 AH"], "42 ah battery": ["Battery 42 AH"],
             "all in one desktop": ["All-in-One Desktop"], "cpu": ["Computer CPU"], "crt monitor": ["Monitor (CRT)"],
             "printer": ["Printer"], "fax machine": ["Fax Machine"], "keyboard": ["Keyboard"],
             "blank cartridges": ["Toner / Ink Cartridge"], "telephone intsument": ["Telephone"]},
    # Anubhav lists "CPU" (Rs 10) next to "CABINET": that is the processor chip, not a desktop.
    "Anubhav-EWaste": {"ups with battery": ["UPS"], "ups only battery": ["UPS Battery"], "key baord": ["Keyboard"],
                       "mouse": ["Mouse"], "led monitor": ["Monitor (LCD)"], "motheboard single ic": ["Motherboard / PCB"],
                       "motheboard double ic": ["Motherboard / PCB"], "led tv 32-40 inch": ["LED TV"],
                       "mobile any dead": ["Mobile Phone"], "ac window": ["Window AC"], "ac split": _SPLIT, "printer": ["Printer"],
                       "ups without battery": ["UPS (without battery)"], "hard disk damaged": ["Hard Disk"], "ram any kind": ["RAM"], "cpu": ["Processor (CPU chip)"], "cabinet": ["Computer Cabinet"], "power cable copper": ["Copper Power Cable"], "copper": ["Copper Scrap"], "aluminium": ["Aluminium Scrap"], "smps": ["SMPS / Power Supply"], "cpu fan": ["CPU Fan"], "dvd": ["DVD Drive"]},
    "Compiled": {"cpu": ["Computer CPU"], "monitor+ tft": ["Monitor (LCD)"], "keyboard": ["Keyboard"], "mouse": ["Mouse"],
                 "painter": ["Printer"], "ups": ["UPS"], "fax": ["Fax Machine"], "modem": ["Router / Modem"],
                 "fridge": ["Single Door Fridge"],
             "power adaptor": ["Mobile Charger / Power Adaptor"], "mobile phone charger": ["Mobile Charger / Power Adaptor"], "laptop charger": ["Laptop Charger"], "telephone": ["Telephone"], "hhmd": ["Hand-held Metal Detector"], "hhmd charger": ["Hand-held Metal Detector"], "lamination machine": ["Lamination Machine"], "omni meter": ["Omni Meter"], "wall fan": ["Wall Fan"], "catridge": ["Toner / Ink Cartridge"], "cpu power supply": ["SMPS / Power Supply"], "induction": ["Induction Cooktop"], "light 2 fit": ["Tube Light / Lamp"], "small light": ["Tube Light / Lamp"], "finger machine": ["Biometric Machine"], "swipe machine with charger": ["Card Swipe Machine"]},
}


def _key(name) -> str:
    return " ".join(str(name).lower().split())


def _price_cells(cell, default_unit: str) -> list[tuple[float, str, str]]:
    """'30/KG', '1000 per piece', '200 pp', '150/Piece(CRT) 20/KG(LCD)', 642.85 -> [(price, unit, qualifier)]."""
    if cell is None or cell == "":
        return []
    if isinstance(cell, (int, float)):
        return [(float(cell), default_unit, "")]
    out = []
    for amount, unit, qual in re.findall(r"(\d[\d,]*\.?\d*)\s*(?:/|per)?\s*(kg|piece|pcs|pc|pp|unit)?\s*(?:\(([^)]*)\))?", str(cell), re.I):
        u = (unit or "").lower()
        out.append((float(amount.replace(",", "")), "KG" if u == "kg" else ("PIECE" if u else default_unit), (qual or "").strip()))
    return out


def _tab_rows(ws) -> list[tuple[str, list[tuple[float, str, str]]]]:
    """(row name, prices) for one tab. Header layouts differ per tab; each is read from its header text."""
    rows = [r for r in ws.iter_rows(values_only=True) if any(c not in (None, "") for c in r)]
    if not rows:
        return []
    head = [_key(c or "") for c in rows[0]]
    has_head = any("item" in h or "price" in h for h in head)
    out = []
    if not has_head:            # e.g. "Compiled" / "PWL": name, then (qty, rate, amount) or a price string
        for r in rows:
            if not r[0]:
                continue
            if len(r) >= 3 and isinstance(r[1], (int, float)) and isinstance(r[2], (int, float)):
                out.append((str(r[0]), [(float(r[2]), "PIECE", "")]))
            else:
                out.append((str(r[0]), _price_cells(r[1], "PIECE")))
        return out
    ci = next(i for i, h in enumerate(head) if "item" in h)
    cols = []                   # (column, default unit)
    for i, h in enumerate(head):
        if i == ci:
            continue
        if "/kg" in h.replace(" ", "") or "per kg" in h:
            cols.append((i, "KG"))
        elif "per pc" in h or "/pcs" in h.replace(" ", "") or "unit price" in h or "price" in h:
            cols.append((i, "PIECE"))
    for r in rows[1:]:
        if len(r) <= ci or not r[ci]:
            continue
        prices = [p for i, u in cols if i < len(r) for p in _price_cells(r[i], u)]
        out.append((str(r[ci]), prices))
    return out


def parse_workbook(raw: bytes) -> tuple[list[dict], list[dict], list[str]]:
    """Every tab of the price workbook -> (items with all source quotes, other rows with no device category, problems)."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    items: dict[str, list[dict]] = {}
    other, problems = [], []
    for ws in wb.worksheets:
        rmap = ROW_MAP.get(ws.title, {})
        rows = _tab_rows(ws)
        if rows and not any(p for _, p in rows):
            problems.append(f"tab '{ws.title}': no prices filled in, skipped")
            continue
        for name, prices in rows:
            if not prices:
                problems.append(f"tab '{ws.title}': '{name.strip()}' has no price")
                continue
            for price, unit, qual in prices:
                if not 0 < price <= MAX_PRICE:
                    problems.append(f"tab '{ws.title}': '{name.strip()}' price {price} out of range")
                    continue
                key = _key(f"{name} ({qual})" if qual and len(prices) > 1 else name)
                q = {"source": ws.title, "row": " ".join(str(name).split()), "unit": unit, "price": round(price, 2)}
                targets = rmap.get(key)
                if targets:
                    for t in targets:
                        items.setdefault(t, []).append(q)
                else:
                    other.append(q)
    return [{"name": n, "quotes": q} for n, q in sorted(items.items())], other, problems


def item_mass(name: str) -> float | None:
    """Typical weight of one unit of a card item (from the device category that uses it), for per-kg vs per-piece comparison."""
    from .catalog import devices
    cats = devices()["categories"]
    for cat, rules in RULES.items():
        if cat in cats and any(n == name for _, n, _ in rules):
            return cats[cat]["mass_kg"]
    return None


def consolidate(items: list[dict], other: list[dict]) -> list[dict]:
    """Reway's master list: ONE entry per item at the best price any tab offers. Rows with no item keep their own name."""
    pooled = {i["name"]: list(i["quotes"]) for i in items}
    for o in other:
        pooled.setdefault(o["row"].title(), []).append(o)
    out = []
    for name, qs in sorted(pooled.items()):
        kg = item_mass(name)
        units = {q["unit"] for q in qs}
        if kg is None and len(units) > 1:      # cannot compare kg and piece prices without a weight: keep per-piece
            qs = [q for q in qs if q["unit"] == "PIECE"]
        b = best(qs, kg or 1.0)
        out.append({"name": name, "unit": b["unit"], "price": b["price"], "best_from": b["source"], "sheet_row": b["row"],
                    "typical_kg": kg})
    return out


def save_consolidated(items: list[dict], other: list[dict], currency: str, source: str) -> None:
    out = Path(os.getenv("REWAY_RATE_CARD") or BUNDLED)
    master = consolidate(items, other)
    out.write_text(json.dumps({"currency": currency.upper(), "source": source,
                               "about": "Reway master rate list: every item from every tab of the price workbook, at the best price offered.",
                               "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "items": master}, indent=1))
    _load_cache.clear()
