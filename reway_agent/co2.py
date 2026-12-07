"""Avoided-emissions estimate per line, as a range with a breakdown and sources (data/co2_factors.json).

reuse       : manufacturing footprint of a new device x displacement share (only for the resell route)
metals      : recovered kg of Al, Fe, Cu, Au x (primary - recycled) footprint
refrigerant : remaining charge x recovery efficiency x GWP, for ACs and fridges that are dismantled (not reused)
Silver, palladium, cobalt and plastics are left out until sourced factors exist, so totals lean conservative.
"""
import json
from functools import lru_cache
from pathlib import Path


@lru_cache
def factors() -> dict:
    return json.loads((Path(__file__).parent / "data" / "co2_factors.json").read_text())


def refrigerant_known(category: str, age_band: str) -> bool:
    """True when the age pins the gas (or the category has no refrigerant), so the range is already narrow."""
    u = factors()["refrigerant"]["units"].get(category)
    return not u or age_band in u.get("by_age", {})


def line(category: str, route: str, count: int, recovered_g_unit: dict, embodied_seed: float, age_band: str = "unknown") -> dict:
    f = factors()
    parts = {"reuse": [0.0, 0.0], "metals": [0.0, 0.0], "refrigerant": [0.0, 0.0]}
    if route == "resell":
        m = f["manufacturing_kg"].get(category, {}).get("value", embodied_seed)
        parts["reuse"] = [m * f["reuse"]["displacement_low"], m * f["reuse"]["displacement_high"]]
    else:
        for metal, g in recovered_g_unit.items():
            s = f["metal_saving_kg_per_kg"].get(metal)
            if s and g:
                parts["metals"][0] += g / 1000 * s["low"]
                parts["metals"][1] += g / 1000 * s["high"]
        r = f["refrigerant"]
        u = r["units"].get(category)
        if u:
            u = {**u, **u.get("by_age", {}).get(age_band, {})}     # older units: R-22 / R-134a; newer: R-32, R-410A / R-600a
            parts["refrigerant"] = [u["charge_kg_low"] * r["remaining_low"] * r["recovery_low"] * r["gwp"][u["gas_low"]],
                                    u["charge_kg_high"] * r["remaining_high"] * r["recovery_high"] * r["gwp"][u["gas_high"]]]
    parts = {k: [round(lo * count, 1), round(hi * count, 1)] for k, (lo, hi) in parts.items()}
    low, high = sum(p[0] for p in parts.values()), sum(p[1] for p in parts.values())
    return {"low": round(low, 1), "high": round(high, 1), "parts": parts}


def sources() -> list[str]:
    f = factors()
    out = [f"{m}: {v['source']}" for m, v in f["metal_saving_kg_per_kg"].items()]
    out += [f"Reuse: {f['reuse']['source']}", f"Refrigerants: {f['refrigerant']['gwp_source']}",
            f"Refrigerant type by age: {f['refrigerant']['_by_age']}"]
    return out
