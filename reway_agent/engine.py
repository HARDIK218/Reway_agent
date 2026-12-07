"""Valuation engine. LLMs fetch facts (specs, refurbished prices); THIS code does all arithmetic.

Offer logic per line (all per unit, then x count):
  working + refurb price found : sale = refurb price range
  working, model not found     : sale = seed resale range x age factor   (flagged as an estimate)
  not working / unknown        : sale range scaled down by condition; material recovery is the fallback path
  resale net     = sale x (1 - refurb_cost_pct) - data wipe
  material net   = recovered metals x prices x refiner payable share x (1 +/- uncertainty) - processing/handling/wipe
  offer          = net x (1 - margin) when net > 0; a negative net is passed through as a handling fee (no margin on fees)
The route with the higher offer midpoint wins; hazardous items always go to hazard handling.
"""
import uuid
from datetime import datetime, timezone

from . import co2 as co2m, compliance, fx, market, pricebook, ratecard
from .catalog import devices, prices
from .schemas import InventoryItem, LineResult, ModelSpecs, Quote

CONDITION_RESALE = {"working": (1.0, 1.0), "unknown": (0.2, 0.7), "damaged": (0.0, 0.1)}  # (low, high) multiplier on sale price
AGE_FACTOR = {"lt3": 1.0, "3to6": 0.6, "gt6": 0.3, "unknown": 0.6}                        # applied to SEED resale only
RESELLABLE_MODELS = {"smartphone", "tablet", "laptop", "desktop_pc", "server"}


def _hazard_applies(hazard: str | None, category: str, condition: str) -> bool:
    if not hazard:
        return False
    if hazard == "li_ion":  # embedded batteries only matter for loose or damaged units
        return category == "li_ion_battery" or condition == "damaged"
    return True


def _offer(net: float, margin: float) -> float:
    return net * (1 - margin) if net > 0 else net


def price_line(item: InventoryItem, specs: ModelSpecs | None = None, confidence: float | None = None) -> LineResult:
    cats, hz, px = devices()["categories"], devices()["hazards"], prices()
    if item.category not in cats:
        raise ValueError(f"unknown category '{item.category}'")
    c, n = cats[item.category], item.count
    margin = px["margin"].get(item.category, px["margin"]["default"])
    u, wipe = px["uncertainty"], (px["data_wipe_usd_per_unit"] if c["data_bearing"] else 0.0)

    mass_unit = specs.mass_kg if specs and specs.mass_kg else c["mass_kg"]
    scale = min(max(mass_unit / c["mass_kg"], 0.25), 4.0)  # seed metal content scales with weight (a rough proxy)
    recovered_unit = {m: g * scale * px["recovery_rate"][m] for m, g in c["materials_g"].items() if g}
    metal_value = sum(g * px["usd_per_g"][m] for m, g in recovered_unit.items()) * px["refiner_payable_share"]

    hazard = c["hazard"] if _hazard_applies(c["hazard"], item.category, item.condition) else None
    handling = hz[hazard]["handling_usd_per_kg"] * mass_unit if hazard else 0.0
    cost = px["processing_usd_per_kg"] * mass_unit + handling + wipe
    mat_low, mat_high = _offer(metal_value * (1 - u) - cost, margin), _offer(metal_value * (1 + u) - cost, margin)

    mk = specs.market if specs and specs.market.get("usable") else {}
    if mk:
        # Live second-hand market (listings found online right now). A category-level report is narrowed by the age.
        lo_inr, hi_inr = market.offer_band(mk, item.age_band)
        base_lo, base_hi, basis = lo_inr / fx.rate("INR"), hi_inr / fx.rate("INR"), "market"
        sources = list(dict.fromkeys(x["url"] for x in mk.get("listings", [])))[:6]
    elif specs and specs.refurb:
        base_lo, base_hi, basis, sources = specs.refurb.low, specs.refurb.high, "refurb_listing", specs.sources
        if specs.refurb.n_listings < 5:                 # few sales behind the price: widen the range instead of trusting it
            base_lo, base_hi = base_lo * 0.85, base_hi * 1.15
    else:
        age = AGE_FACTOR[item.age_band]
        base_lo, base_hi, basis, sources = c["resale_usd"][0] * age, c["resale_usd"][1] * age, "seed_resale", []
    m_lo, m_hi = CONDITION_RESALE[item.condition]
    keep = 1 - px["refurb_cost_pct"]
    rs_low, rs_high = _offer(base_lo * m_lo * keep - wipe, margin), _offer(base_hi * m_hi * keep - wipe, margin)

    if hazard:
        route, lo, hi, basis, sources = "hazard_handling", mat_low, mat_high, "material", []
    elif item.condition != "damaged" and (rs_low + rs_high) > (mat_low + mat_high) and base_hi > 0:
        route, lo, hi = "resell", rs_low, rs_high
    else:
        route, lo, hi, basis, sources = "recycle", mat_low, mat_high, "material", []

    rate_item, rate_note = "", ""
    rc = ratecard.match(item.category, f"{item.model} {item.note}")
    if rc:
        # Reway's master rate list is a payout (best price across all recyclers' lists), so no margin applies. It is the FLOOR:
        # a working unit is offered its resale value when that is higher (exact-model market price if we have one, else the
        # generic estimate scaled by age), so "Powers on? = Yes" and a younger age raise the offer; they never lower it.
        top = ratecard.best(rc["quotes"], mass_unit)
        usd_unit = top["price"] / fx.rate(rc["currency"]) * (mass_unit if top["unit"] == "KG" else 1)
        spread = 0.0 if top["unit"] == "PIECE" else (0.05 if specs and specs.mass_kg else 0.15)   # per-kg prices depend on the weight
        rc_lo, rc_hi = usd_unit * (1 - spread), usd_unit * (1 + spread)
        resale_wins = item.condition == "working" and route == "resell" and rs_high > rc_hi
        if resale_wins:
            lo, hi = max(rs_low, rc_lo), rs_high        # never below the rate list
            rate_item = rc["name"]
            rate_note = "" if basis == "refurb_listing" or (basis == "market" and not mk.get("generic")) else (
                f"{c['label']}: working units are offered the going second-hand price for this type of device and age "
                "(never below the rate). Add the exact model or photograph its label for a model-specific market price.") if basis == "market" else (
                f"{c['label']}: working units are offered a resale estimate above the flat rate (never below it). "
                "Add the exact model or photograph its label to confirm the resale price.")
        else:
            route, lo, hi, basis, sources = "rate_card", rc_lo, rc_hi, "rate_card", []
            rate_item = rc["name"]
            rate_note = {"variant": f"{c['label']}: we assumed the '{rc['name']}' rate. Tell us the type or size (for example '1.5 ton' or 'front load') for the exact rate.",
                         "general": f"{c['label']}: no exact rate for this device type, so the general '{rc['name']}' rate applies."}.get(rc["assumed"], "")

    c2 = co2m.line(item.category, route, n, recovered_unit, c["embodied_co2_kg"], item.age_band)
    co2 = (c2["low"] + c2["high"]) / 2
    metals = {} if route == "resell" else {m: round(g * n, 2) for m, g in recovered_unit.items()}

    return LineResult(
        category=item.category, label=c["label"], count=n, condition=item.condition, note=item.note, route=route,
        value_low_usd=round(lo * n, 4), value_high_usd=round(hi * n, 4), mass_kg=round(mass_unit * n, 2), hazard=hazard,
        data_bearing=c["data_bearing"], co2_avoided_kg=round(co2, 1), metals_recovered_g=metals, confidence=confidence,
        model=item.model, matched_model=specs.model if specs else "", age_band=item.age_band, basis=basis, sources=sources,
        rate_item=rate_item, rate_note=rate_note, co2_low_kg=c2["low"], co2_high_kg=c2["high"], co2_parts=c2["parts"],
        market=(specs.market if specs and specs.market else {}),
    )


def build_quote(items: list[InventoryItem], detector: str, region: str = "IN",
                confidences: list[float | None] | None = None, quote_id: str | None = None,
                created: str | None = None, specs: list[ModelSpecs | None] | None = None, currency: str | None = None) -> Quote:
    region = "IN"
    currency = (currency or prices().get("display_currency", "INR")).upper()
    confidences = confidences or [None] * len(items)
    specs = specs or [None] * len(items)
    lines = [price_line(it, sp, cf) for it, sp, cf in zip(items, specs, confidences)]
    metals: dict[str, float] = {}
    for ln in lines:
        for m, g in ln.metals_recovered_g.items():
            metals[m] = round(metals.get(m, 0) + g, 2)
    hz = devices()["hazards"]
    hazard_ids = sorted({ln.hazard for ln in lines if ln.hazard})
    data_units = sum(ln.count for ln in lines if ln.data_bearing)
    mass = sum(ln.mass_kg for ln in lines)

    warnings = list(dict.fromkeys(ln.rate_note for ln in lines if ln.rate_note))
    if any(ln.confidence is not None and ln.confidence < 0.5 for ln in lines):
        warnings.append("Some counts were detected with low confidence. Please review them.")
    if any(ln.condition == "unknown" and ln.basis != "rate_card" for ln in lines):
        warnings.append("Working status is unknown for some items, so their value range is wide. Tell us whether they power on to narrow it.")
    if any((it.model and not (sp and (sp.refurb or sp.market.get("usable"))) and ln.basis != "rate_card")
           or (it.model and ln.condition == "working" and ln.basis == "rate_card" and ln.category in RESELLABLE_MODELS
               and not (sp and (sp.refurb or sp.market.get("usable"))))
           for it, sp, ln in zip(items, specs, lines)):
        warnings.append("We could not find exact market data for some models, so those use generic estimates or the flat rate card.")
    if any(ln.condition == "working" and not ln.model
           and (ln.basis == "seed_resale" or (ln.basis == "rate_card" and ln.category in RESELLABLE_MODELS))
           for ln in lines):
        warnings.append("Add the model (or a photo of its label) for working devices to get a price based on the refurbished market.")
    if any(sp and sp.refurb and str(sp.price_source or "").startswith("ESTIMATE") and not sp.market.get("usable") for sp in specs):
        warnings.append("Some model prices are rough market estimates, not Reway sales data.")
    if any(sp and sp.refurb and (pricebook.age_days(sp.price_updated) or 0) > 180 for sp in specs):
        warnings.append("Some prices come from sales data older than six months and may have moved.")
    if any(ln.co2_parts.get("refrigerant", [0, 0])[1] > 0 and not co2m.refrigerant_known(ln.category, ln.age_band) for ln in lines):
        warnings.append("Tell us roughly how old your ACs and fridges are (under 3 years or over 6): the age tells us the refrigerant gas and narrows the CO2 range.")
    if not lines:
        warnings.append("No e-waste items were detected. Add items manually or upload clearer photos.")
    warnings.append("Final offer is confirmed after physical inspection at intake.")

    return Quote(
        id=quote_id or uuid.uuid4().hex[:12], created=created or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        detector=detector, region=region, lines=lines,
        total_low_usd=round(sum(ln.value_low_usd for ln in lines), 4), total_high_usd=round(sum(ln.value_high_usd for ln in lines), 4),
        total_mass_kg=round(mass, 1), total_co2_avoided_kg=round(sum(ln.co2_avoided_kg for ln in lines), 1),
        currency=currency, fx_rate=fx.rate(currency),
        co2={"low": round(sum(ln.co2_low_kg for ln in lines), 1), "high": round(sum(ln.co2_high_kg for ln in lines), 1),
             "parts": {k: [round(sum(ln.co2_parts.get(k, [0, 0])[i] for ln in lines), 1) for i in (0, 1)] for k in ("reuse", "metals", "refrigerant")},
             "sources": co2m.sources()},
        metals_recovered_g=metals, data_bearing_units=data_units, hazard_flags=[hz[h]["label"] for h in hazard_ids],
        compliance=compliance.build(region, data_units, [hz[h]["label"] for h in hazard_ids], mass,
                                    {ln.category for ln in lines}, set(hazard_ids)), warnings=warnings,
    )
