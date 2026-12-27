"""B2B Deal Desk P&L engine & SQLite persistence (INR throughout).

Calculates true net economics per RFQ line and per pickup site:
  gross_recovery = working resale (live India market cache or seed/rate-card floor)
                   OR scrap/rate-card payout (non-working / unknown)
  epr_value      = total_kg x editable CPCB Schedule-I INR/kg rate (when include_epr=True)
  direct_costs   = refurb_cost + wipe_cost (on-site / off-site / shred) + hazard_handling + site_freight_alloc
  max_break_even = gross_recovery + epr_value - direct_costs
  bid(margin)    = max_break_even x (1 - margin) when positive, else pass-through fee (negative)

All internal costs, margins, and EPR assumptions stay private; `buyer_safe_lines()` uses an
explicit allowlist before exporting Excel/PDF proposals.
"""
import json
import re
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from . import epr, fx, logistics, ratecard, store
from .catalog import devices, prices
from .engine import AGE_FACTOR, _hazard_applies
from .schemas import ModelSpecs

WIPE_RATES_INR = {"offsite": 125.0, "onsite": 350.0, "shred": 200.0, "none": 0.0}
TIER_MARGINS = {"aggressive": 0.10, "target": 0.22, "safe": 0.32}


def init_tables() -> None:
    epr.init_tables()
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS deals (
                id TEXT PRIMARY KEY,
                ref_code TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                client_name TEXT DEFAULT '',
                client_gstin TEXT DEFAULT '',
                status TEXT DEFAULT 'draft',
                is_demo INTEGER DEFAULT 0,
                bid_mode TEXT DEFAULT 'target',
                target_margin_pct REAL DEFAULT 0.22,
                include_epr INTEGER DEFAULT 1,
                epr_mode TEXT DEFAULT 'active',
                wipe_mode TEXT DEFAULT 'offsite',
                gst_pct REAL DEFAULT 18.0,
                total_units INTEGER DEFAULT 0,
                total_mass_kg REAL DEFAULT 0.0,
                total_gross_inr REAL DEFAULT 0.0,
                total_epr_inr REAL DEFAULT 0.0,
                total_refurb_inr REAL DEFAULT 0.0,
                total_wipe_inr REAL DEFAULT 0.0,
                total_hazard_inr REAL DEFAULT 0.0,
                total_logistics_inr REAL DEFAULT 0.0,
                max_break_even_inr REAL DEFAULT 0.0,
                bid_aggressive_inr REAL DEFAULT 0.0,
                bid_target_inr REAL DEFAULT 0.0,
                bid_safe_inr REAL DEFAULT 0.0,
                sites_json TEXT DEFAULT '[]',
                stress_json TEXT DEFAULT '[]',
                warnings_json TEXT DEFAULT '[]',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS deal_lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                row_no INTEGER NOT NULL,
                category TEXT NOT NULL,
                label TEXT NOT NULL,
                model TEXT DEFAULT '',
                specs TEXT DEFAULT '',
                site TEXT DEFAULT 'New Delhi',
                qty INTEGER NOT NULL,
                unit_kg REAL NOT NULL,
                total_kg REAL NOT NULL,
                condition TEXT DEFAULT 'unknown',
                age_band TEXT DEFAULT 'unknown',
                resale_low_inr REAL DEFAULT 0.0,
                resale_high_inr REAL DEFAULT 0.0,
                scrap_inr REAL DEFAULT 0.0,
                epr_schedule TEXT DEFAULT '',
                epr_rate_inr_kg REAL DEFAULT 0.0,
                epr_inr REAL DEFAULT 0.0,
                refurb_cost_inr REAL DEFAULT 0.0,
                wipe_cost_inr REAL DEFAULT 0.0,
                hazard_cost_inr REAL DEFAULT 0.0,
                freight_alloc_inr REAL DEFAULT 0.0,
                gross_used_inr REAL DEFAULT 0.0,
                net_floor_inr REAL DEFAULT 0.0,
                bid_unit_inr REAL DEFAULT 0.0,
                basis TEXT DEFAULT 'rate_card',
                rate_item TEXT DEFAULT '',
                source_note TEXT DEFAULT '',
                risk_flags_json TEXT DEFAULT '[]',
                market_json TEXT DEFAULT '{}',
                raw_json TEXT DEFAULT '{}',
                FOREIGN KEY(deal_id) REFERENCES deals(id) ON DELETE CASCADE
            )
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_BRAND_TOKENS = {"dell", "hp", "lenovo", "apple", "samsung", "google", "cisco", "ubiquiti", "brother", "lg", "acer", "asus", "microsoft"}
_PARTIAL_LOCK_RE = re.compile(r"\b(\d{1,4})\s*(?:units?|pcs?|nos?|x|laptops?|devices?)?\s*(?:with\s*)?(?:bios|mdm|icloud|activation)\s*lock", re.I)


def _cached_market(category: str, model: str) -> ModelSpecs | None:
    """Read-only lookup from `model_cache` matching exact key OR longest token-subset exact model, then generic."""
    from .lookup import CACHE_VERSION, _key
    if model.strip():
        hit = store.get_model_cache(_key(model, category), 30)
        if hit and (hit.market.get("usable") or hit.refurb):
            return hit
        # Token-subset match: "Dell Latitude 5420 i5 11th Gen 16GB" -> "m2:laptop:dell latitude 5420"
        m_toks = set(re.findall(r"[a-z0-9]+", model.lower()))
        m_brands = m_toks & _BRAND_TOKENS
        prefix = f"{CACHE_VERSION}:{category}:"
        best_hit, best_score = None, (0, 0)
        with store._model_cache_conn() as c:
            rows = c.execute("SELECT key, fetched_at, body FROM model_cache WHERE key LIKE ?", (prefix + "%",)).fetchall()
        for r in rows:
            c_toks = set(r["key"][len(prefix):].split())
            if not c_toks or not any(re.search(r"\d", t) for t in c_toks):
                continue
            c_brands = c_toks & _BRAND_TOKENS
            if m_brands and c_brands and m_brands != c_brands:
                continue
            core = c_toks - _BRAND_TOKENS
            if c_toks <= m_toks:
                score = (2, len(c_toks))
            elif len(core) >= 2 and core <= m_toks:
                score = (1, len(core))
            else:
                continue
            if score > best_score:
                cand = ModelSpecs(**json.loads(r["body"]))
                if cand.market.get("usable") or cand.refurb:
                    best_hit, best_score = cand, score
        if best_hit:
            return best_hit
    return store.get_model_cache(f"{CACHE_VERSION}:generic:{category}", 30)


def _line_gross(line: dict, inr_rate: float, px: dict, cats: dict, hz: dict, use_cache: bool = True) -> dict:
    """Compute gross INR value (resale/scrap/rate-card) + refurb/hazard costs for one grouped RFQ line."""
    cat = line["category"]
    if cat == "review_required" or cat not in cats:
        return {
            "resale_low_inr": 0.0, "resale_high_inr": 0.0, "scrap_inr": 0.0,
            "gross_used_inr": 0.0, "refurb_cost_inr": 0.0, "hazard_cost_inr": 0.0,
            "basis": "rate_card", "rate_item": "", "source_note": "Unmapped — manual review required (₹0 until categorized)",
            "data_bearing": False, "market_json": "{}", "extra_flags": [],
        }
    c = cats[cat]
    qty = int(line["qty"])
    total_kg = float(line["total_kg"])
    unit_kg = total_kg / max(qty, 1)
    cond = line.get("condition", "unknown")
    age = line.get("age_band", "unknown")
    model = str(line.get("model", ""))
    specs = str(line.get("specs", ""))
    notes_blob = f"{line.get('notes', '')} {specs} {json.dumps(line.get('raw') or {})}"

    # Material / metal recovery baseline (INR)
    scale = min(max(unit_kg / max(c["mass_kg"], 0.01), 0.25), 4.0)
    metal_usd_unit = sum(
        g * scale * px["recovery_rate"][m] * px["usd_per_g"][m]
        for m, g in c["materials_g"].items() if g
    ) * px["refiner_payable_share"]
    proc_usd_unit = px["processing_usd_per_kg"] * unit_kg
    metal_net_inr = max(0.0, (metal_usd_unit - proc_usd_unit) * inr_rate * qty)

    # Rate card floor (INR)
    rc = ratecard.match(cat, f"{model} {specs} {line.get('notes', '')}")
    rate_item = ""
    rc_inr = 0.0
    if rc:
        top = ratecard.best(rc["quotes"], unit_kg)
        per_unit_inr = top["price"] * (unit_kg if top["unit"] == "KG" else 1.0)
        rc_inr = per_unit_inr * qty
        rate_item = rc["name"]

    scrap_inr = round(max(rc_inr, metal_net_inr), 2)
    basis = "rate_card" if rc_inr >= metal_net_inr and rc else "material"
    source_note = f"Rate card: {rate_item}" if basis == "rate_card" else "Metal recovery (Pink Sheet)"

    # Hazard handling cost (INR)
    hazard_id = c["hazard"] if _hazard_applies(c["hazard"], cat, cond) else None
    hazard_cost_inr = round(hz[hazard_id]["handling_usd_per_kg"] * total_kg * inr_rate, 2) if hazard_id else 0.0

    # Resale estimate (only for working units without critical hazard like CRT/lead-acid/mercury)
    resale_lo_inr = resale_hi_inr = 0.0
    market_info: dict = {}
    extra_flags: list[str] = []
    if cond == "working" and not hazard_id:
        sp = _cached_market(cat, model) if use_cache else None
        if sp and sp.market.get("usable"):
            from . import market
            lo_u, hi_u = market.offer_band(sp.market, age)
            resale_lo_inr, resale_hi_inr = lo_u * qty, hi_u * qty
            market_info = sp.market
            src_kind = "category market" if sp.market.get("generic") else f"exact model ({sp.market.get('n', 0)} listings)"
            resale_basis, resale_src = "market", f"Cached India {src_kind}"
            if sp.market.get("generic") and sp.market.get("p25", 0) > 0 and sp.market.get("p75", 0) / sp.market["p25"] >= 4.0:
                extra_flags.append("wide_market_spread")
                resale_src += " (wide spread — confirm exact model)"
        elif sp and sp.refurb:
            resale_lo_inr, resale_hi_inr = sp.refurb.low * inr_rate * qty, sp.refurb.high * inr_rate * qty
            resale_basis, resale_src = "refurb_listing", sp.price_source or "Price book"
        else:
            af = AGE_FACTOR[age]
            resale_lo_inr = c["resale_usd"][0] * af * inr_rate * qty
            resale_hi_inr = c["resale_usd"][1] * af * inr_rate * qty
            resale_basis, resale_src = "seed_resale", "Generic seed estimate (age-adjusted)"

        # Discount BIOS/MDM lock (proportionally when a partial count like "3 units BIOS lock" is stated!)
        risks = set(line.get("risk_flags") or [])
        haircut = 1.0
        haircut_note = ""
        if "bios_lock_risk" in risks:
            pm = _PARTIAL_LOCK_RE.search(notes_blob)
            locked_n = min(qty, int(pm.group(1))) if pm and int(pm.group(1)) > 0 else qty
            frac = locked_n / max(qty, 1)
            haircut *= (1.0 - 0.55 * frac)
            haircut_note = f"BIOS haircut on {locked_n}/{qty} units"
        if "no_storage_note" in risks:
            haircut *= 0.85
            haircut_note = (haircut_note + ", no-SSD -15%").strip(", ")
        resale_lo_inr *= haircut
        resale_hi_inr *= haircut

        resale_mid = (resale_lo_inr + resale_hi_inr) / 2.0
        refurb_pct = float(px.get("refurb_cost_pct", 0.25))
        if resale_mid * (1 - refurb_pct) > scrap_inr and resale_hi_inr > 0:
            gross_used_inr = round(resale_mid, 2)
            refurb_cost_inr = round(resale_mid * refurb_pct, 2)
            basis = resale_basis
            source_note = resale_src + (f" ({haircut_note})" if haircut_note else "")
        else:
            gross_used_inr = scrap_inr
            refurb_cost_inr = 0.0
    else:
        gross_used_inr = scrap_inr
        refurb_cost_inr = 0.0

    return {
        "resale_low_inr": round(resale_lo_inr, 2),
        "resale_high_inr": round(resale_hi_inr, 2),
        "scrap_inr": scrap_inr,
        "gross_used_inr": gross_used_inr,
        "refurb_cost_inr": refurb_cost_inr,
        "hazard_cost_inr": hazard_cost_inr,
        "basis": basis,
        "rate_item": rate_item,
        "source_note": source_note,
        "data_bearing": bool(c["data_bearing"]),
        "market_json": json.dumps(market_info),
        "extra_flags": extra_flags,
    }


def _bid_from_net(net: float, margin_pct: float) -> float:
    return round(net * (1.0 - margin_pct), 2) if net > 0 else round(net, 2)


def _compute_stress_tests(lines: list[dict], bid_target: float, include_epr: bool, bid_mode: str = "target") -> list[dict]:
    """Portfolio net profit if we WIN the deal paying `bid_target`, under 4 downside shocks."""
    base_gross = sum(l["gross_used_inr"] for l in lines)
    base_epr = sum(l["epr_inr"] for l in lines) if include_epr else 0.0
    base_costs = sum(l["refurb_cost_inr"] + l["wipe_cost_inr"] + l["hazard_cost_inr"] + l["freight_alloc_inr"] for l in lines)
    base_profit = round(base_gross + base_epr - base_costs - bid_target, 2)

    # Shock 1: 30% of working resale lines arrive damaged/locked
    dmg_loss = sum(
        0.30 * max(0.0, (l["gross_used_inr"] - l["refurb_cost_inr"]) - l["scrap_inr"])
        for l in lines if l["condition"] == "working" and l["basis"] in ("market", "refurb_listing", "seed_resale")
    )
    # Shock 2: resale clears 15% below market
    resale_drop = sum(
        0.15 * l["gross_used_inr"]
        for l in lines if l["basis"] in ("market", "refurb_listing", "seed_resale")
    )
    # Shock 3: EPR credits realize ₹0
    epr_loss = base_epr
    # Shock 4: Freight overrun +25%
    freight_over = 0.25 * sum(l["freight_alloc_inr"] for l in lines)

    def entry(name: str, delta: float, note: str) -> dict:
        prof = round(base_profit - delta, 2)
        imp = 0.0 if delta == 0 else round(-delta, 2)
        return {"scenario": name, "impact_inr": imp, "profit_inr": prof, "negative": prof < 0, "note": note}

    mode_lbl = bid_mode.capitalize() if bid_mode else "Selected"
    return [
        entry(f"Base Case ({mode_lbl} Bid)", 0.0, "Assumes grading, resale, EPR, and freight match estimate."),
        entry("30% Working IT Arrives Damaged / Locked", dmg_loss, "Converts 30% of working resale value down to scrap/rate-card floor."),
        entry("Resale Clears 15% Below Market", resale_drop, "Secondary market softening or slower sell-through."),
        entry("EPR Credit Realizes ₹0", epr_loss, "Conservative floor if buyer/litigation blocks EPR credit upside."),
        entry("Pickup Freight Overrun +25%", freight_over, "Peak NCR truck rates, tolls, waiting, or extra loader."),
    ]


def price_deal_lines(
    raw_lines: list[dict],
    target_margin_pct: float = 0.22,
    include_epr: bool = True,
    epr_mode: str = "active",
    wipe_mode: str = "offsite",
    bid_mode: str = "target",
    use_cache: bool = True,
) -> dict:
    """Pure pricing orchestrator (creates no DB rows). Used for both creation and live recalculation."""
    cats, hz, px = devices()["categories"], devices()["hazards"], prices()
    inr_rate = fx.rate("INR")
    wipe_unit = WIPE_RATES_INR.get(wipe_mode, WIPE_RATES_INR["offsite"])
    target_margin_pct = min(max(float(target_margin_pct), 0.0), 0.65)

    # 1) Site-grouped logistics (one truck/PTL calculation per pickup site, excluding zero-weight unmapped rows!)
    site_mass: dict[str, float] = defaultdict(float)
    for ln in raw_lines:
        if ln.get("category") != "review_required":
            site_mass[ln.get("site") or "New Delhi"] += float(ln["total_kg"])

    site_quotes: dict[str, dict] = {}
    for site, kg in site_mass.items():
        if kg <= 0:
            continue
        try:
            est = logistics.estimate(site, kg, 0.0, 0.0, include_loader=True)
            mid_cost = round((est["cost_low_inr"] + est["cost_high_inr"]) / 2.0, 2)
            site_quotes[site] = {
                "site": site,
                "resolved": est["pickup_location"],
                "distance_km": est["distance_km"],
                "kg": round(kg, 1),
                "vehicle": est["vehicle"],
                "mode": est["mode"],
                "cost_low_inr": est["cost_low_inr"],
                "cost_high_inr": est["cost_high_inr"],
                "cost_mid_inr": mid_cost,
            }
        except ValueError:
            # Unresolvable address -> conservative ₹12/kg fallback flagged clearly
            est_cost = round(max(500.0, kg * 12.0), 2)
            site_quotes[site] = {
                "site": site,
                "resolved": f"{site} (fallback estimate)",
                "distance_km": 0.0,
                "kg": round(kg, 1),
                "vehicle": "Manual review required",
                "mode": "fallback",
                "cost_low_inr": est_cost,
                "cost_high_inr": round(est_cost * 1.3, 2),
                "cost_mid_inr": round(est_cost * 1.15, 2),
            }

    # 2) Per-line P&L
    computed: list[dict] = []
    for ln in raw_lines:
        site = ln.get("site") or "New Delhi"
        kg = float(ln["total_kg"])
        qty = int(ln["qty"])
        g = _line_gross(ln, inr_rate, px, cats, hz, use_cache=use_cache)
        if ln["category"] == "review_required":
            er = {"schedule_code": "NON_EPR", "rate_inr_kg": 0.0}
            epr_inr = 0.0
            freight_alloc = 0.0
        else:
            er = epr.rate_for_category(ln["category"], mode=epr_mode)
            epr_inr = round(kg * er["rate_inr_kg"], 2) if include_epr else 0.0
            share = (kg / site_mass[site]) if site_mass.get(site, 0) > 0 else 0.0
            freight_alloc = round(site_quotes[site]["cost_mid_inr"] * share, 2) if site in site_quotes else 0.0
        wipe_cost = round(wipe_unit * qty, 2) if g["data_bearing"] else 0.0
        net_floor = round(g["gross_used_inr"] + epr_inr - g["refurb_cost_inr"] - wipe_cost - g["hazard_cost_inr"] - freight_alloc, 2)
        merged_flags = sorted(set((ln.get("risk_flags") or []) + (g.get("extra_flags") or [])))

        computed.append({
            **ln,
            "risk_flags": merged_flags,
            "resale_low_inr": g["resale_low_inr"],
            "resale_high_inr": g["resale_high_inr"],
            "scrap_inr": g["scrap_inr"],
            "epr_schedule": er["schedule_code"],
            "epr_rate_inr_kg": er["rate_inr_kg"],
            "epr_inr": epr_inr,
            "refurb_cost_inr": g["refurb_cost_inr"],
            "wipe_cost_inr": wipe_cost,
            "hazard_cost_inr": g["hazard_cost_inr"],
            "freight_alloc_inr": freight_alloc,
            "gross_used_inr": g["gross_used_inr"],
            "net_floor_inr": net_floor,
            "basis": g["basis"],
            "rate_item": g["rate_item"],
            "source_note": g["source_note"],
            "market_json": g["market_json"],
        })

    # 3) Portfolio bid tiers + per-line unit bid
    total_units = sum(int(l["qty"]) for l in computed)
    total_kg = round(sum(float(l["total_kg"]) for l in computed), 1)
    total_gross = round(sum(l["gross_used_inr"] for l in computed), 2)
    total_epr = round(sum(l["epr_inr"] for l in computed), 2)
    total_refurb = round(sum(l["refurb_cost_inr"] for l in computed), 2)
    total_wipe = round(sum(l["wipe_cost_inr"] for l in computed), 2)
    total_hazard = round(sum(l["hazard_cost_inr"] for l in computed), 2)
    total_logistics = round(sum(s["cost_mid_inr"] for s in site_quotes.values()), 2)
    max_be = round(total_gross + total_epr - total_refurb - total_wipe - total_hazard - total_logistics, 2)

    bid_agg = _bid_from_net(max_be, TIER_MARGINS["aggressive"])
    bid_tgt = _bid_from_net(max_be, target_margin_pct)
    bid_safe = _bid_from_net(max_be, TIER_MARGINS["safe"])
    active_margin = {"aggressive": TIER_MARGINS["aggressive"], "safe": TIER_MARGINS["safe"]}.get(bid_mode, target_margin_pct)

    for l in computed:
        line_bid = _bid_from_net(l["net_floor_inr"], active_margin)
        l["bid_unit_inr"] = round(line_bid / max(int(l["qty"]), 1), 2)

    active_bid = {"aggressive": bid_agg, "safe": bid_safe}.get(bid_mode, bid_tgt)
    stress = _compute_stress_tests(computed, active_bid, include_epr, bid_mode)
    return {
        "lines": computed,
        "sites": list(site_quotes.values()),
        "stress": stress,
        "totals": {
            "total_units": total_units,
            "total_mass_kg": total_kg,
            "total_gross_inr": total_gross,
            "total_epr_inr": total_epr,
            "total_refurb_inr": total_refurb,
            "total_wipe_inr": total_wipe,
            "total_hazard_inr": total_hazard,
            "total_logistics_inr": total_logistics,
            "max_break_even_inr": max_be,
            "bid_aggressive_inr": bid_agg,
            "bid_target_inr": bid_tgt,
            "bid_safe_inr": bid_safe,
            "active_bid_inr": active_bid,
            "fx_rate": inr_rate,
        },
    }


def create_deal(
    title: str,
    raw_lines: list[dict],
    assets: list[dict] | None = None,
    client_name: str = "",
    client_gstin: str = "",
    is_demo: bool = False,
    target_margin_pct: float = 0.22,
    include_epr: bool = True,
    epr_mode: str = "active",
    wipe_mode: str = "offsite",
    bid_mode: str = "target",
    warnings: list[str] | None = None,
    notes: str = "",
) -> dict:
    """Persist a priced Deal + DealLines + optional serialized Assets."""
    init_tables()
    from . import audit
    audit.init_tables()

    priced = price_deal_lines(raw_lines, target_margin_pct, include_epr, epr_mode, wipe_mode, bid_mode)
    t = priced["totals"]
    deal_id = uuid.uuid4().hex[:12]
    ref_code = f"RW-{datetime.now().strftime('%y%m')}-{deal_id[:4].upper()}"
    now = _now()

    with store._conn() as c:
        c.execute(
            """INSERT INTO deals (
                id, ref_code, title, client_name, client_gstin, status, is_demo,
                bid_mode, target_margin_pct, include_epr, epr_mode, wipe_mode, gst_pct,
                total_units, total_mass_kg, total_gross_inr, total_epr_inr,
                total_refurb_inr, total_wipe_inr, total_hazard_inr, total_logistics_inr,
                max_break_even_inr, bid_aggressive_inr, bid_target_inr, bid_safe_inr,
                sites_json, stress_json, warnings_json, notes, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                deal_id, ref_code, title[:160], client_name[:160], client_gstin[:20], "draft", int(is_demo),
                bid_mode, target_margin_pct, int(include_epr), epr_mode, wipe_mode, 18.0,
                t["total_units"], t["total_mass_kg"], t["total_gross_inr"], t["total_epr_inr"],
                t["total_refurb_inr"], t["total_wipe_inr"], t["total_hazard_inr"], t["total_logistics_inr"],
                t["max_break_even_inr"], t["bid_aggressive_inr"], t["bid_target_inr"], t["bid_safe_inr"],
                json.dumps(priced["sites"]), json.dumps(priced["stress"]), json.dumps(warnings or []),
                notes[:1000], now, now,
            ),
        )
        group_to_line_id: dict[tuple, int] = {}
        for ln in priced["lines"]:
            cur = c.execute(
                """INSERT INTO deal_lines (
                    deal_id, row_no, category, label, model, specs, site, qty, unit_kg, total_kg,
                    condition, age_band, resale_low_inr, resale_high_inr, scrap_inr,
                    epr_schedule, epr_rate_inr_kg, epr_inr, refurb_cost_inr, wipe_cost_inr,
                    hazard_cost_inr, freight_alloc_inr, gross_used_inr, net_floor_inr, bid_unit_inr,
                    basis, rate_item, source_note, risk_flags_json, market_json, raw_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    deal_id, ln["row_no"], ln["category"], ln["label"], ln.get("model", ""),
                    ln.get("specs", ""), ln.get("site", "New Delhi"), int(ln["qty"]),
                    float(ln["unit_kg"]), float(ln["total_kg"]), ln.get("condition", "unknown"),
                    ln.get("age_band", "unknown"), ln["resale_low_inr"], ln["resale_high_inr"],
                    ln["scrap_inr"], ln["epr_schedule"], ln["epr_rate_inr_kg"], ln["epr_inr"],
                    ln["refurb_cost_inr"], ln["wipe_cost_inr"], ln["hazard_cost_inr"],
                    ln["freight_alloc_inr"], ln["gross_used_inr"], ln["net_floor_inr"],
                    ln["bid_unit_inr"], ln["basis"], ln["rate_item"], ln["source_note"],
                    json.dumps(ln.get("risk_flags") or []), ln["market_json"],
                    json.dumps(ln.get("raw") or {}),
                ),
            )
            if "group_key" in ln:
                group_to_line_id[ln["group_key"]] = cur.lastrowid

        for a in (assets or []):
            lid = group_to_line_id.get(a.get("group_key"))
            c.execute(
                """INSERT OR IGNORE INTO assets (
                    deal_id, deal_line_id, serial_no, asset_tag, drive_serial,
                    category, model, site, status, notes
                ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    deal_id, lid, str(a["serial_no"])[:80], str(a.get("asset_tag", ""))[:80],
                    str(a.get("drive_serial", ""))[:80], a["category"], str(a.get("model", ""))[:120],
                    str(a.get("site", "New Delhi"))[:120], "expected", str(a.get("notes", ""))[:200],
                ),
            )

    audit.record_event(deal_id, "system", "deal_created", {"ref_code": ref_code, "units": t["total_units"], "kg": t["total_mass_kg"]})
    return get_deal(deal_id)  # type: ignore[return-value]


def _hydrate_deal(row) -> dict:
    d = dict(row)
    d["is_demo"] = bool(d["is_demo"])
    d["include_epr"] = bool(d["include_epr"])
    d["sites"] = json.loads(d.pop("sites_json") or "[]")
    d["stress"] = json.loads(d.pop("stress_json") or "[]")
    d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
    d["active_bid_inr"] = {"aggressive": d["bid_aggressive_inr"], "safe": d["bid_safe_inr"]}.get(d["bid_mode"], d["bid_target_inr"])
    return d


def get_deal(deal_id: str) -> dict | None:
    init_tables()
    with store._conn() as c:
        row = c.execute("SELECT * FROM deals WHERE id=?", (deal_id,)).fetchone()
        if not row:
            return None
        lines = []
        for r in c.execute("SELECT * FROM deal_lines WHERE deal_id=? ORDER BY row_no, id", (deal_id,)):
            ln = dict(r)
            ln["risk_flags"] = json.loads(ln.pop("risk_flags_json") or "[]")
            ln["market"] = json.loads(ln.pop("market_json") or "{}")
            ln["raw"] = json.loads(ln.pop("raw_json") or "{}")
            lines.append(ln)
    deal = _hydrate_deal(row)
    deal["lines"] = lines
    return deal


def list_deals(include_demo: bool = True) -> list[dict]:
    init_tables()
    sql = "SELECT * FROM deals" + ("" if include_demo else " WHERE is_demo=0") + " ORDER BY created_at DESC LIMIT 100"
    with store._conn() as c:
        return [_hydrate_deal(r) for r in c.execute(sql)]


def reprice_deal(
    deal_id: str,
    bid_mode: str | None = None,
    target_margin_pct: float | None = None,
    include_epr: bool | None = None,
    epr_mode: str | None = None,
    wipe_mode: str | None = None,
    line_updates: list[dict] | None = None,
) -> dict | None:
    """Update deal parameters or edited line fields and re-run the Deal Desk P&L."""
    existing = get_deal(deal_id)
    if not existing:
        return None
    bm = bid_mode or existing["bid_mode"]
    tm = existing["target_margin_pct"] if target_margin_pct is None else float(target_margin_pct)
    ie = existing["include_epr"] if include_epr is None else bool(include_epr)
    em = epr_mode or existing["epr_mode"]
    wm = wipe_mode or existing["wipe_mode"]

    updates_by_id = {int(u["id"]): u for u in (line_updates or []) if "id" in u}
    raw_lines = []
    cats = devices()["categories"]
    for ln in existing["lines"]:
        u = updates_by_id.get(ln["id"], {})
        cat = u.get("category", ln["category"])
        if cat not in cats and cat != "review_required":
            cat = ln["category"]
        qty = max(1, int(u.get("qty", ln["qty"])))
        unit_kg = 0.0 if cat == "review_required" else float(cats[cat]["mass_kg"])
        label = "Unmapped — Review Required" if cat == "review_required" else cats[cat]["label"]
        raw_lines.append({
            "id": ln["id"],
            "row_no": ln["row_no"],
            "category": cat,
            "label": label,
            "model": str(u.get("model", ln["model"]))[:120],
            "specs": str(u.get("specs", ln["specs"]))[:200],
            "site": str(u.get("site", ln["site"]))[:120],
            "qty": qty,
            "unit_kg": unit_kg,
            "total_kg": round(unit_kg * qty, 2),
            "condition": u.get("condition", ln["condition"]),
            "age_band": u.get("age_band", ln["age_band"]),
            "risk_flags": ln["risk_flags"],
            "raw": ln["raw"],
        })

    priced = price_deal_lines(raw_lines, tm, ie, em, wm, bm)
    t = priced["totals"]
    now = _now()
    with store._conn() as c:
        c.execute(
            """UPDATE deals SET bid_mode=?, target_margin_pct=?, include_epr=?, epr_mode=?, wipe_mode=?,
                total_units=?, total_mass_kg=?, total_gross_inr=?, total_epr_inr=?,
                total_refurb_inr=?, total_wipe_inr=?, total_hazard_inr=?, total_logistics_inr=?,
                max_break_even_inr=?, bid_aggressive_inr=?, bid_target_inr=?, bid_safe_inr=?,
                sites_json=?, stress_json=?, updated_at=? WHERE id=?""",
            (
                bm, tm, int(ie), em, wm,
                t["total_units"], t["total_mass_kg"], t["total_gross_inr"], t["total_epr_inr"],
                t["total_refurb_inr"], t["total_wipe_inr"], t["total_hazard_inr"], t["total_logistics_inr"],
                t["max_break_even_inr"], t["bid_aggressive_inr"], t["bid_target_inr"], t["bid_safe_inr"],
                json.dumps(priced["sites"]), json.dumps(priced["stress"]), now, deal_id,
            ),
        )
        for ln in priced["lines"]:
            c.execute(
                """UPDATE deal_lines SET category=?, label=?, model=?, specs=?, site=?, qty=?, unit_kg=?, total_kg=?,
                    condition=?, age_band=?, resale_low_inr=?, resale_high_inr=?, scrap_inr=?,
                    epr_schedule=?, epr_rate_inr_kg=?, epr_inr=?, refurb_cost_inr=?, wipe_cost_inr=?,
                    hazard_cost_inr=?, freight_alloc_inr=?, gross_used_inr=?, net_floor_inr=?, bid_unit_inr=?,
                    basis=?, rate_item=?, source_note=?, risk_flags_json=?, market_json=? WHERE id=? AND deal_id=?""",
                (
                    ln["category"], ln["label"], ln["model"], ln["specs"], ln["site"], ln["qty"],
                    ln["unit_kg"], ln["total_kg"], ln["condition"], ln["age_band"],
                    ln["resale_low_inr"], ln["resale_high_inr"], ln["scrap_inr"],
                    ln["epr_schedule"], ln["epr_rate_inr_kg"], ln["epr_inr"],
                    ln["refurb_cost_inr"], ln["wipe_cost_inr"], ln["hazard_cost_inr"],
                    ln["freight_alloc_inr"], ln["gross_used_inr"], ln["net_floor_inr"],
                    ln["bid_unit_inr"], ln["basis"], ln["rate_item"], ln["source_note"],
                    json.dumps(ln.get("risk_flags") or []), ln["market_json"], ln["id"], deal_id,
                ),
            )
    return get_deal(deal_id)


def update_status(deal_id: str, status: str) -> dict | None:
    if status not in ("draft", "quoted", "won", "in_intake", "closed", "lost"):
        raise ValueError("Invalid deal status.")
    from . import audit
    with store._conn() as c:
        cur = c.execute("UPDATE deals SET status=?, updated_at=? WHERE id=?", (status, _now(), deal_id))
        if cur.rowcount == 0:
            return None
    audit.record_event(deal_id, "staff", "status_changed", {"status": status})
    return get_deal(deal_id)


def buyer_safe_lines(deal: dict) -> list[dict]:
    """EXPLICIT ALLOWLIST for buyer-facing Excel/PDF exports. Never leaks cost, margin, EPR internals, or source tabs."""
    gst_pct = float(deal.get("gst_pct", 18.0))
    out = []
    for ln in deal["lines"]:
        qty = int(ln["qty"])
        unit_bid = float(ln["bid_unit_inr"])
        line_total = round(unit_bid * qty, 2)
        gst = round(max(0.0, line_total) * gst_pct / 100.0, 2)
        sla = ("Pending manual review / excluded from bid" if ln["category"] == "review_required"
               else ("NIST SP 800-88 wipe + DPDP CoD" if ln["category"] in ("smartphone", "tablet", "laptop", "desktop_pc", "server", "hard_disk", "network_gear", "printer", "biometric_device", "card_swipe")
                     else "CPCB Form-6 recycling"))
        out.append({
            "site": ln["site"],
            "item": ln["label"],
            "model": ln["model"] or "As inspected",
            "qty": qty,
            "condition": ln["condition"],
            "unit_bid_inr": unit_bid,
            "line_total_inr": line_total,
            "gst_inr": gst,
            "total_incl_gst_inr": round(line_total + gst, 2),
            "sla": sla,
        })
    return out
