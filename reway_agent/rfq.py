"""Messy corporate Excel/CSV RFQ & IT asset register parser.

Converts arbitrary ITAM exports (ServiceNow, Intune, ManageEngine, tally sheets) into:
  1. Grouped `deal_lines` for fast, site-aware pricing & sensitivity analysis.
  2. Individual `assets` (serial-number-level) ready for DPDP May 2027 reconciliation.
  3. Line-level risk flags (missing age/condition/model, BIOS lock, no SSD, unrecognized item).
"""
import csv
import io
import re
from collections import defaultdict
from datetime import datetime

from .catalog import KG_CATEGORIES, devices

# Column header aliases -> canonical field
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "category": ("category", "asset type", "item type", "device type", "equipment type", "class", "item", "product type", "type"),
    "model": ("model", "make & model", "make and model", "description", "asset description", "particulars", "configuration", "config", "specs", "specification", "product", "name"),
    "brand": ("brand", "make", "manufacturer", "oem", "vendor"),
    "qty": ("qty", "quantity", "count", "units", "nos", "no of units"),
    "weight_kg": ("weight (kg)", "weight kg", "wt (kg)", "wt kg", "gross weight", "net weight", "mass kg", "weight", "kg"),
    "condition": ("condition", "status", "grade", "working status", "working", "health", "asset status", "functional status"),
    "age": ("age", "age band", "age (yrs)", "age yrs", "purchase year", "year", "mfg year", "dom", "vintage", "acquired", "po year"),
    "site": ("site", "location", "city", "branch", "office", "pickup location", "warehouse", "pin", "pincode", "zip", "address"),
    "serial_no": ("serial no", "serial number", "serial#", "serial", "s/n", "sn", "service tag", "imei", "sr no"),
    "asset_tag": ("asset tag", "asset id", "asset code", "tag", "tag no", "inventory id"),
    "drive_serial": ("drive serial", "hdd serial", "ssd serial", "disk serial", "storage serial"),
    "notes": ("notes", "remarks", "comment", "comments", "issue", "issues", "defect"),
}

# Category keyword rules (ordered specific -> general)
CATEGORY_PATTERNS: list[tuple[str, str]] = [
    ("copper_cable", r"copper\s*(power\s*)?cable"),
    ("copper_scrap", r"copper\s*scrap"),
    ("aluminium_scrap", r"alumini?um\s*scrap"),
    ("loose_pcb", r"\b(pcb|motherboard|circuit board)\b"),
    ("hard_disk", r"\b(hdd|ssd|hard\s*disk|nvme|storage drive)\b"),
    ("ram", r"\b(ram\s*(module|stick)|ddr[345]\b)"),
    ("processor", r"\b(processor|cpu\s*chip|xeon\s*chip)\b"),
    ("power_supply", r"\b(smps|power\s*supply|psu)\b"),
    ("cpu_fan", r"\bcpu\s*fan\b"),
    ("optical_drive", r"\b(dvd|cd)\s*drive\b"),
    ("pc_cabinet", r"\b(empty\s*)?cabinet\b"),
    ("charger", r"\b(charger|adaptor|adapter)\b"),
    ("cartridge", r"\b(toner|cartridge)\b"),
    ("biometric_device", r"\b(biometric|fingerprint)\b"),
    ("card_swipe", r"\b(pos|card\s*swipe|swipe\s*machine)\b"),
    ("metal_detector", r"\b(hhmd|metal\s*detector)\b"),
    ("meter", r"\b(omni\s*meter|multimeter|energy\s*meter)\b"),
    ("paper_shredder", r"\bshredder\b"),
    ("lamination_machine", r"\blaminat(ion|or)\b"),
    ("water_dispenser", r"\bwater\s*dispenser\b"),
    ("tube_light", r"\b(tube\s*light|cfl|fluorescent)\b"),
    ("li_ion_battery", r"\b(li-?ion|lithium|laptop\s*battery|power\s*bank)\b"),
    ("ups_lead_acid", r"\b(ups|inverter|lead.?acid|100\s*ah|42\s*ah|battery\s*bank)\b"),
    ("window_ac", r"\bwindow\s*acs?\b"),
    ("split_ac", r"\b(split\s*acs?|ac\s*\d+(\.\d+)?\s*(ton|t)\b|air\s*cond)"),
    ("washing_machine", r"\b(washing\s*machines?|washers?|front\s*load|top\s*load|semi\s*auto)\b"),
    ("refrigerator", r"\b(fridges?|refrigerators?)\b"),
    ("microwave", r"\bmicrowaves?\b"),
    ("geyser", r"\b(geysers?|water\s*heaters?)\b"),
    ("air_cooler", r"\b(air\s*coolers?|desert\s*coolers?|iron\s*coolers?|plastic\s*coolers?)\b"),
    ("wall_fan", r"\b(wall\s*fans?|table\s*fans?|pedestal\s*fans?)\b"),
    ("ceiling_fan", r"\bceiling\s*fans?\b"),
    ("induction_cooktop", r"\binduction\b"),
    ("bluetooth_device", r"\b(bluetooth|headphones?|earbuds?|speakers?)\b"),
    ("telephone", r"\b(telephones?|landlines?|epabx|desk\s*phones?)\b"),
    ("monitor_crt", r"\bcrt\b"),
    ("tv_flat", r"\b(led\s*tvs?|lcd\s*tvs?|smart\s*tvs?|flat.?panel\s*tvs?|\btvs?\b|televisions?)\b"),
    ("monitor_lcd", r"\b(monitors?|displays?|tft|p2419|u2415|e243|24\"|27\"|22\")\b"),
    ("printer", r"\b(printers?|laserjet|mfp|scanners?|fax|officejet|ecotank|copiers?)\b"),
    ("server", r"\b(servers?|poweredge|proliant|rack\s*units?|r7[234]0|r6[345]0|dl380)\b"),
    ("network_gear", r"\b(switch(?:es)?|routers?|catalyst|unifi|access\s*points?|firewalls?|modems?|fortigate|cisco|aruba|ubiquiti)\b"),
    ("desktop_pc", r"\b(desktops?|optiplex|elitedesk|thinkcentre|thinkstation|all.?in.?one|\baio\b|workstations?|tower\s*pcs?|mini\s*pcs?|imacs?|mac\s*mini|mac\s*studio|\bnuc\b|\bcpus?\b|\bpcs?\b)\b"),
    ("tablet", r"\b(tablets?|ipads?|galaxy\s*tab|surface\s*go)\b"),
    ("smartphone", r"\b(smartphones?|iphones?|galaxy\s*s\d|pixel\s*\d|oneplus|mobiles?|phones?)\b"),
    ("laptop", r"\b(laptops?|notebooks?|macbooks?|latitudes?|thinkpads?|elitebooks?|probooks?|zbooks?|xps|inspiron|pavilion|vostro|ideapad|yoga|zenbook|vivobook|spectre|envy|legion|rog|precision|chromebooks?|swift\s*\d|spin\s*\d|aspire|nitro|gram\s*\d|surface\s*(?:laptop|book|studio|pro)|\blat\s*\d{4})\b"),
    ("keyboard_mouse", r"\b(keyboards?|mouse|mice|kb\s*/\s*mouse|wireless\s*combo)\b"),
]

_BIOS_LOCK = re.compile(r"\b(bios\s*lock|mdm\s*lock|icloud\s*lock|activation\s*lock|autopilot|bitlocker)\b", re.I)
_NO_SSD = re.compile(r"\b(no\s*(ssd|hdd|drive|storage|ram|battery)|without\s*(ssd|hdd|drive|battery)|pulled\s*drive)\b", re.I)
_POWER_ONLY = re.compile(r"\b(power(?:s)?\s*on\s*only|untested|as[- ]?is|mixed|partial|unknown)\b", re.I)
_WORKING = re.compile(r"\b(work(?:ing|s)?|good|grade\s*a|grade\s*b|functional|\bok\b|live|powers?\s*on|tested\s*ok|refurb(?:ished)?)\b", re.I)
_DAMAGED = re.compile(r"\b(dead|scrap|broken|damaged|faulty|defective|grade\s*c|grade\s*d|non.?working|not\s*working|cracked|burnt|eol\s*dead)\b", re.I)
_BUNDLE_SEP = re.compile(r"\s*(?:&|\+|\band\b)\s*", re.I)
_BUNDLE_PART = re.compile(r"^(\d{1,4})\s+(.+)$")
_YEAR_RE = re.compile(r"\b(20[0-2]\d|199\d)\b")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_MODEL_SHORTHAND = [
    (re.compile(r"\blat\s+(\d{4})\b", re.I), r"Latitude \1"),
    (re.compile(r"\bopti\s+(\d{4})\b", re.I), r"OptiPlex \1"),
    (re.compile(r"\btp\s+(t\d{2,3}|x1\w*)\b", re.I), r"ThinkPad \1"),
    (re.compile(r"\beb\s+(\d{3}\s*g\d)\b", re.I), r"EliteBook \1"),
]
_SPEC_RE = re.compile(r"\b(i[3579][-\s]?\d{1,2}(?:th|st|nd|rd)?\s*(?:gen|g)?|ryzen\s*[3579]|\d{1,3}\s*gb(?:\s*ram|\s*ssd)?|\d\s*tb|\d{3}\s*ssd|1(?:\.5)?\s*t(?:on)?|2(?:\.0)?\s*t(?:on)?|100\s*ah|42\s*ah|no\s*(?:ssd|hdd|drive|battery)|front\s*load|top\s*load|semi\s*auto|single\s*door|all.?in.?one|bios\s*lock)\b", re.I)


def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9/& ]+", " ", str(h or "").strip().lower()).replace("  ", " ").strip()


def map_headers(headers: list[str]) -> dict[str, int]:
    """Map spreadsheet header strings -> canonical field index (deterministic, longest/exact alias wins)."""
    mapping: dict[str, int] = {}
    used_cols: set[int] = set()
    normed = [_norm_header(h) for h in headers]
    # Pass 1: exact alias matches
    for field, aliases in HEADER_ALIASES.items():
        for a in aliases:
            for i, h in enumerate(normed):
                if i not in used_cols and h == a:
                    mapping[field] = i
                    used_cols.add(i)
                    break
            if field in mapping:
                break
    # Pass 2: substring alias matches for remaining fields
    for field, aliases in HEADER_ALIASES.items():
        if field in mapping:
            continue
        for a in aliases:
            for i, h in enumerate(normed):
                if i not in used_cols and h and a in h:
                    mapping[field] = i
                    used_cols.add(i)
                    break
            if field in mapping:
                break
    return mapping


def classify_category(text: str) -> str:
    """Return a valid category id from devices.json, or '' if unrecognized."""
    cats = devices()["categories"]
    low = text.lower().strip()
    if low in cats:
        return low
    for cat, pat in CATEGORY_PATTERNS:
        if re.search(pat, low, re.I) and cat in cats:
            return cat
    return ""


def parse_condition(text: str) -> str:
    t = str(text or "").strip()
    if not t:
        return "unknown"
    if _DAMAGED.search(t):
        return "damaged"
    if _POWER_ONLY.search(t):
        return "unknown"
    if _WORKING.search(t):
        return "working"
    return "unknown"


def _split_bundle_text(text: str) -> list[tuple[int, str]] | None:
    """Split strings like '5 Dell Lat 5420 & 5 monitors' into [(5, 'Dell Lat 5420'), (5, 'monitors')]."""
    if not _BUNDLE_SEP.search(text):
        return None
    parts = [p.strip() for p in _BUNDLE_SEP.split(text) if p.strip()]
    if len(parts) < 2:
        return None
    out: list[tuple[int, str]] = []
    for p in parts:
        m = _BUNDLE_PART.match(p)
        if not m:
            return None
        q, desc = int(m.group(1)), m.group(2).strip()
        if not classify_category(desc):
            return None
        out.append((max(1, min(10000, q)), desc))
    return out


def parse_age_band(text: str, now_year: int | None = None) -> str:
    t = str(text or "").strip().lower()
    if not t:
        return "unknown"
    now_year = now_year or datetime.now().year
    ym = _YEAR_RE.search(t)
    if ym:
        age = max(0, now_year - int(ym.group(1)))
        return "lt3" if age < 3 else ("3to6" if age <= 6 else "gt6")
    if any(k in t for k in ("<3", "under 3", "lt3", "0-2", "1 yr", "2 yr", "1y", "2y", "new")):
        return "lt3"
    if any(k in t for k in ("3-6", "3 to 6", "3to6", "3-5", "4 yr", "5 yr", "6 yr")):
        return "3to6"
    if any(k in t for k in (">6", "over 6", "gt6", "6+", "7 yr", "8 yr", "9 yr", "10 yr", "old")):
        return "gt6"
    nm = _NUM_RE.search(t)
    if nm:
        v = float(nm.group(0))
        if 0 <= v <= 25:
            return "lt3" if v < 3 else ("3to6" if v <= 6 else "gt6")
    return "unknown"


def parse_qty(text: str) -> int:
    if text is None or str(text).strip() == "":
        return 1
    m = _NUM_RE.search(str(text).replace(",", ""))
    if not m:
        return 1
    return max(1, min(10000, int(round(float(m.group(0))))))


def parse_weight_kg(text: str) -> float:
    if text is None or str(text).strip() == "":
        return 0.0
    m = _NUM_RE.search(str(text).replace(",", ""))
    if not m:
        return 0.0
    val = float(m.group(0))
    return val if 0 < val <= 100000 else 0.0


def extract_model_and_specs(brand: str, text: str) -> tuple[str, str]:
    raw = f"{brand} {text}".strip()
    for pat, repl in _MODEL_SHORTHAND:
        raw = pat.sub(repl, raw)
    specs = list(dict.fromkeys(m.group(0).strip() for m in _SPEC_RE.finditer(raw)))
    # Keep a concise, clean model string (strip trailing spec noise after comma/dash when long)
    model_clean = re.sub(r"\s+", " ", raw).strip(" -|,")
    if len(model_clean) > 80:
        model_clean = model_clean[:80].rsplit(" ", 1)[0]
    return model_clean, ", ".join(specs[:6])


def _read_rows_from_file(filename: str, data: bytes) -> tuple[list[str], list[list[str]], str]:
    name = (filename or "").lower()
    if name.endswith(".xlsx") or name.endswith(".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        best_ws, best_score = None, -1
        for ws in wb.worksheets:
            rows = [["" if c is None else str(c).strip() for c in r] for r in ws.iter_rows(max_row=60, values_only=True)]
            rows = [r for r in rows if any(r)]
            if len(rows) < 2:
                continue
            best_hdr = max(len(map_headers(r)) for r in rows[:5])
            sc = best_hdr * 10 + min(len(rows), 20)
            if sc > best_score:
                best_ws, best_score = ws, sc
        if best_ws is None:
            raise ValueError("Workbook has no usable table sheet.")
        all_rows = [["" if c is None else str(c).strip() for c in r] for r in best_ws.iter_rows(values_only=True)]
        all_rows = [r for r in all_rows if any(r)]
        # Locate header row within first 5 rows
        hdr_idx = max(range(min(5, len(all_rows))), key=lambda i: len(map_headers(all_rows[i])))
        return all_rows[hdr_idx], all_rows[hdr_idx + 1:], best_ws.title
    # CSV fallback
    text = data.decode("utf-8-sig", errors="replace")
    reader = list(csv.reader(io.StringIO(text)))
    reader = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]
    if len(reader) < 2:
        raise ValueError("CSV file must include a header row and at least one asset row.")
    hdr_idx = max(range(min(5, len(reader))), key=lambda i: len(map_headers(reader[i])))
    return reader[hdr_idx], reader[hdr_idx + 1:], "CSV"


def parse_rfq(filename: str, data: bytes, default_site: str = "New Delhi") -> dict:
    """Parse messy corporate RFQ file -> {sheet, header_map, lines, assets, warnings, raw_rows}."""
    headers, rows, sheet = _read_rows_from_file(filename, data)
    hmap = map_headers(headers)
    if not hmap:
        raise ValueError(f"Could not recognize columns in {headers[:8]}. Include Item/Model and Qty columns.")

    def cell(r: list[str], field: str) -> str:
        idx = hmap.get(field)
        return r[idx].strip() if idx is not None and idx < len(r) else ""

    cats = devices()["categories"]
    grouped: dict[tuple, dict] = {}
    assets: list[dict] = []
    warnings: list[str] = []
    skipped = 0

    for row_no, r in enumerate(rows, start=2):
        cat_raw = cell(r, "category")
        model_raw = cell(r, "model")
        brand_raw = cell(r, "brand")
        notes_raw = cell(r, "notes")
        combined = " ".join(x for x in (cat_raw, brand_raw, model_raw, notes_raw) if x).strip()
        if not combined:
            skipped += 1
            continue
        # Ignore footer/total lines commonly appended in Excel tenders
        if re.match(r"^(total|grand total|sub ?total|note|terms)\b", (cat_raw or model_raw).strip(), re.I):
            skipped += 1
            continue

        serial = cell(r, "serial_no")
        asset_tag = cell(r, "asset_tag")
        drive_serial = cell(r, "drive_serial")

        # Check for multi-category bundle descriptions like "5 Dell Lat 5420 & 5 monitors"
        bundle_items = _split_bundle_text(f"{cat_raw} {model_raw}".strip()) if not serial and not asset_tag else None
        if bundle_items:
            sub_entries = [(b_qty, b_desc, ["bundle_split"]) for b_qty, b_desc in bundle_items]
        else:
            base_desc = " ".join(x for x in (cat_raw, model_raw) if x).strip()
            extra_f = ["bundle_needs_split"] if re.search(r"\bwith\s+\d+\s+", combined, re.I) else []
            sub_entries = [(parse_qty(cell(r, "qty")), base_desc, extra_f)]

        for qty, entry_desc, entry_flags in sub_entries:
            cat = classify_category(entry_desc) if bundle_items else (classify_category(cat_raw) or classify_category(f"{brand_raw} {model_raw}") or classify_category(combined))
            risk_flags: list[str] = list(entry_flags)
            if not cat:
                cat = "review_required"
                risk_flags.append("unrecognized_category")

            cond = parse_condition(cell(r, "condition"))
            if cond == "unknown":
                cond = parse_condition(notes_raw)
            age_band = parse_age_band(cell(r, "age"))
            if age_band == "unknown":
                age_band = parse_age_band(notes_raw)
            site = cell(r, "site") or default_site

            # Extract model from `model` column if present, else fall back to `cat_raw` / `entry_desc`!
            model_source = entry_desc if bundle_items else (model_raw or cat_raw)
            model, specs = extract_model_and_specs(brand_raw, model_source)
            # If cat_raw was just a generic category word like "Laptop" or "Monitor", clear model so lookup stays clean.
            if not model_raw and cat != "review_required":
                generic_words = {"laptop", "laptops", "desktop", "desktops", "monitor", "monitors", "printer", "printers",
                                 "server", "servers", "tablet", "tablets", "smartphone", "phone", "ups", "ac", "split ac",
                                 "window ac", "keyboard", "mouse", "copper scrap", "aluminium scrap", "aluminum scrap"}
                if re.sub(r"^\d+\s+", "", model.lower()).strip() in generic_words:
                    model = ""
            if not model:
                risk_flags.append("missing_model")
            if cond == "unknown" and cat != "review_required":
                risk_flags.append("missing_condition")
            if age_band == "unknown" and cat in ("laptop", "desktop_pc", "smartphone", "tablet", "server", "split_ac", "window_ac", "refrigerator"):
                risk_flags.append("missing_age")
            if _BIOS_LOCK.search(combined):
                risk_flags.append("bios_lock_risk")
            if _NO_SSD.search(combined):
                risk_flags.append("no_storage_note")

            if cat == "review_required":
                label = "Unmapped — Review Required"
                unit_kg = 0.0
                total_kg = 0.0
            elif cat in KG_CATEGORIES:
                label = cats[cat]["label"]
                unit_kg = float(cats[cat]["mass_kg"])
                w_kg = parse_weight_kg(cell(r, "weight_kg")) if not bundle_items else 0.0
                if w_kg > 0:
                    qty = max(1, min(10000, int(round(w_kg))))
                    total_kg = round(w_kg, 2)
                else:
                    total_kg = float(qty)
                risk_flags.append("weight_based_scrap")
            else:
                label = cats[cat]["label"]
                unit_kg = float(cats[cat]["mass_kg"])
                total_kg = round(unit_kg * qty, 2)

            raw_obj = {headers[i] or f"col_{i}": (r[i] if i < len(r) else "") for i in range(len(headers))}
            gkey = (cat, model.lower(), site.lower(), cond, age_band, ",".join(sorted(set(risk_flags))))
            # Preserve serial row for DPDP/BRSR reconciliation (skip unmapped non-electronic items)
            if cat != "review_required" and (serial or asset_tag or drive_serial or qty == 1):
                assets.append({
                    "serial_no": serial or asset_tag or f"PENDING-{row_no}",
                    "asset_tag": asset_tag,
                    "drive_serial": drive_serial,
                    "category": cat,
                    "model": model or label,
                    "site": site,
                    "notes": notes_raw[:200],
                    "group_key": gkey,
                })

            if gkey not in grouped:
                grouped[gkey] = {
                    "row_no": row_no,
                    "category": cat,
                    "label": label,
                    "model": model,
                    "specs": specs,
                    "site": site,
                    "qty": qty,
                    "unit_kg": unit_kg,
                    "total_kg": total_kg,
                    "condition": cond,
                    "age_band": age_band,
                    "notes": notes_raw[:200],
                    "risk_flags": sorted(set(risk_flags)),
                    "raw": raw_obj,
                    "group_key": gkey,
                }
            else:
                g = grouped[gkey]
                g["qty"] += qty
                g["total_kg"] = round(g["total_kg"] + total_kg, 2)

    lines = list(grouped.values())
    if not lines:
        raise ValueError("No valid asset rows found in the uploaded file.")
    if skipped:
        warnings.append(f"Skipped {skipped} blank/footer row(s).")
    if any("unrecognized_category" in ln["risk_flags"] for ln in lines):
        warnings.append("Some rows had unrecognized item descriptions and need category review.")
    if any("bios_lock_risk" in ln["risk_flags"] for ln in lines):
        warnings.append("BIOS / MDM / Activation lock mentioned on some devices — resale yield may drop sharply.")
    return {
        "sheet": sheet,
        "headers": headers,
        "header_map": {k: headers[v] for k, v in hmap.items()},
        "lines": lines,
        "assets": assets,
        "warnings": warnings,
        "row_count": len(rows) - skipped,
    }


def sample_rfq_rows() -> list[dict]:
    """Synthetic 120-asset multi-site Indian corporate IT refresh tender (zero real customer PII)."""
    rows: list[dict] = []
    idx = 1

    def add(cat, brand, model, cond, year, site, qty, remarks="", with_serial=True):
        nonlocal idx
        for _ in range(qty):
            rows.append({
                "Asset Tag": f"ACME-IT-{idx:04d}",
                "Serial No": f"SN{site[:3].upper()}{idx:05d}" if with_serial else "",
                "Drive Serial": f"NVME-{idx:06d}" if cat in ("laptop", "desktop_pc", "server") and "no ssd" not in remarks.lower() else "",
                "Category": cat,
                "Brand": brand,
                "Asset Description": model,
                "Qty": 1,
                "Grade / Status": cond,
                "Purchase Year": year,
                "Location": site,
                "Remarks": remarks,
            })
            idx += 1

    # Gurugram Cyber City (70 assets)
    add("Laptop", "Dell", "Lat 5420 i5 11th Gen 16GB 512GB SSD", "Working - Grade A", 2022, "Cyber City Gurugram", 28)
    add("Laptop", "Dell", "Latitude 5420 i5 11g 8GB", "Working - Grade B", 2021, "Cyber City Gurugram", 10, "3 units BIOS lock suspected")
    add("Laptop", "Lenovo", "ThinkPad T14 i5 16GB", "Dead / Damaged", 2020, "Cyber City Gurugram", 6, "Broken screen, no SSD")
    add("Monitor", "Dell", "P2419H 24 inch FHD", "Working", 2021, "Cyber City Gurugram", 20)
    add("Split AC", "Voltas", "1.5 ton Split AC", "Working", 2020, "Cyber City Gurugram", 4, "Decommissioned floor 4")
    add("UPS", "APC", "UPS 100 AH battery", "Not Working", 2019, "Cyber City Gurugram", 2)

    # Noida Sector 62 (30 assets)
    add("Desktop", "Dell", "OptiPlex 3070 i5 8GB", "Working", 2020, "Noida Sector 62", 14)
    add("Server", "Dell", "PowerEdge R730 Rack Server", "Working", 2019, "Noida Sector 62", 3, "On-site wipe required")
    add("Network Switch", "Cisco", "Catalyst 2960-24TT", "Working", 2019, "Noida Sector 62", 5)
    add("Printer", "HP", "LaserJet Pro M404dn", "Damaged", 2019, "Noida Sector 62", 4, "Paper jam / toner leak")
    add("Smartphone", "Apple", "iPhone 11 64GB", "Working - Grade B", 2021, "Noida Sector 62", 4)

    # Pune Hinjewadi (20 assets — triggers intercity B2B Surface PTL!)
    add("Laptop", "HP", "EliteBook 840 G8 i7 16GB", "Working - Grade A", 2022, "Pune", 10)
    add("Monitor", "HP", "EliteDisplay E243 24 inch", "Working", 2020, "Pune", 6)
    add("Tablet", "Apple", "iPad 9th Generation", "Working", 2022, "Pune", 4)

    assert len(rows) == 120
    return rows


def build_sample_rfq_xlsx() -> bytes:
    """Create the 120-asset sample tender workbook in memory."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Asset_Register_Q4"
    rows = sample_rfq_rows()
    cols = list(rows[0].keys())
    ws.append(cols)
    for r in rows:
        ws.append([r[c] for c in cols])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
