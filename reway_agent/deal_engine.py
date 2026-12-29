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
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from . import epr, fx, logistics, ratecard, store
from .catalog import KG_CATEGORIES, devices, prices
from .engine import AGE_FACTOR, _hazard_applies
from .schemas import ModelSpecs

WIPE_RATES_INR = {"offsite": 125.0, "onsite": 350.0, "shred": 200.0, "none": 0.0}
TIER_MARGINS = {"aggressive": 0.10, "target": 0.22, "safe": 0.32}
VALID_BID_MODES = set(TIER_MARGINS)
VALID_EPR_MODES = {"floor", "active", "market", "ceiling"}
VALID_WIPE_MODES = set(WIPE_RATES_INR)
VALID_CONDITIONS = {"working", "damaged", "unknown"}
VALID_AGE_BANDS = {"unknown", "lt3", "3to6", "gt6"}
VALID_SELLER_TYPES = {"registered", "unregistered"}
VALID_HSN_SCOPES = {"8549", "72_81"}
VALID_MDM_STATUSES = {"clear", "enrolled_abm", "android_ent", "autopilot", "bitlocker_escrow"}
VALID_SERVER_MODES = {"whole", "partout"}
SERVER_PARTOUT_UPLIFT = 1.28  # Late-2026 +30% DRAM/component remarketing uplift benchmark (editable)
_AGE_REQUIRED_CATS = {"laptop", "desktop_pc", "smartphone", "tablet", "server", "split_ac", "window_ac", "refrigerator"}
_PERSISTED_FLAGS = {"bundle_split", "bundle_needs_split", "bios_lock_risk", "no_storage_note"}
_WARN_UNREC = "Some rows had unrecognized item descriptions and need category review."
_WARN_BIOS = "BIOS / MDM / Activation lock mentioned on some devices — resale yield may drop sharply."

VARIANT_ONLY_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?\s*(?:ton|t|ah|inch|in|kg|va|kva|l|ltr)|front\s*load|top\s*load|semi\s*auto(?:matic)?|"
    r"single\s*door|double\s*door|iron(?:\s*body)?|plastic(?:\s*body)?|battery\s*only|without\s*battery|"
    r"all.?in.?one|aio|crt\s*tv|tv|scanner|fax|mouse|laptop\s*charger|led|lcd)$",
    re.I,
)
_NOISE_SPEC_RE = re.compile(
    r"\b(?:i[3579][-\s]?\d{1,2}(?:th|st|nd|rd)?\s*(?:gen|g)?|ryzen\s*[3579]|\d{1,3}\s*gb(?:\s*(?:ram|ssd|hdd|ddr[345]))?|"
    r"\d\s*tb(?:\s*(?:ssd|hdd))?|\d{3,4}\s*(?:ssd|hdd)|fhd|hd|ips|oled|touch(?:screen)?|rack\s*server|"
    r"\d{2}(?:\.\d)?\s*(?:inch|in|\")|1(?:\.5)?\s*t(?:on)?|2(?:\.0)?\s*t(?:on)?|\d+\s*ah|"
    r"split\s*ac|window\s*ac|grade\s*[abcd]|working|damaged|dead|broken|refurb(?:ished)?)\b",
    re.I,
)
_SHORT_MODEL_RE = [
    (re.compile(r"\blat\s+(\d{4})\b", re.I), r"Latitude \1"),
    (re.compile(r"\bopti\s+(\d{4})\b", re.I), r"OptiPlex \1"),
    (re.compile(r"\btp\s+(t\d{2,3}|x1\w*)\b", re.I), r"ThinkPad \1"),
    (re.compile(r"\beb\s+(\d{3}\s*g\d)\b", re.I), r"EliteBook \1"),
]


def is_variant_only_model(text: str) -> bool:
    t = " ".join((text or "").strip().split())
    return bool(t and VARIANT_ONLY_RE.match(t))


def clean_lookup_query(model: str) -> str:
    """Strip spec/condition clutter so live Indian market queries match listings cleanly."""
    q = " ".join((model or "").strip().split())
    for pat, repl in _SHORT_MODEL_RE:
        q = pat.sub(repl, q)
    q = _NOISE_SPEC_RE.sub(" ", q)
    q = re.sub(r"[-/,|()]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    if is_variant_only_model(q) or len(q) < 3:
        return ""
    return q[:64]


def _recompute_line_flags(line: dict, extra_flags: list[str] | None = None) -> list[str]:
    kept = set(line.get("risk_flags") or []) & _PERSISTED_FLAGS
    cat = line.get("category", "")
    model = str(line.get("model") or "").strip()
    cond = line.get("condition", "unknown")
    age = line.get("age_band", "unknown")
    if cat == "review_required":
        kept.add("unrecognized_category")
    elif cat in KG_CATEGORIES:
        kept.add("weight_based_scrap")
    if not model:
        kept.add("missing_model")
    if cond == "unknown" and cat != "review_required":
        kept.add("missing_condition")
    if age == "unknown" and cat in _AGE_REQUIRED_CATS:
        kept.add("missing_age")
    for f in (extra_flags or []):
        kept.add(f)
    return sorted(kept)


def _recompute_deal_warnings(existing_warnings: list[str], lines: list[dict]) -> list[str]:
    out = [w for w in (existing_warnings or []) if w not in (_WARN_UNREC, _WARN_BIOS)]
    if any(l["category"] == "review_required" or "unrecognized_category" in (l.get("risk_flags") or []) for l in lines):
        out.append(_WARN_UNREC)
    if any("bios_lock_risk" in (l.get("risk_flags") or []) for l in lines):
        out.append(_WARN_BIOS)
    return out


def compute_gst_summary(bid_inr: float, seller_type: str = "registered", hsn_scope: str = "8549", gst_pct: float = 18.0) -> dict:
    """India GST rules effective 1 Nov 2026 (04/2026-CT(R), 06/2026-CT, 07/2026-CT) & 1 Jan 2027 (04/2026-CT).

    - Unregistered seller (HSN 8549 e-waste / Ch. 72-81 metal scrap): buyer pays 18% cash-ledger RCM,
      issues self-invoice (Sec. 31(3)(f)) + payment voucher (Sec. 31(3)(g)), and inward RCM e-invoice from 1 Jan 2027 (>₹5 Cr).
    - Registered seller (>₹2.5L excl. GST): buyer deducts 2% GST TDS (GSTR-7).
    """
    st = seller_type if seller_type in VALID_SELLER_TYPES else "registered"
    hs = hsn_scope if hsn_scope in VALID_HSN_SCOPES else "8549"
    taxable = max(0.0, float(bid_inr or 0.0))
    rcm_cash = round(taxable * gst_pct / 100.0, 2) if st == "unregistered" else 0.0
    gst_tds = round(taxable * 0.02, 2) if (st == "registered" and taxable > 250000.0) else 0.0
    wc_30d = round(rcm_cash * 0.12 * (30.0 / 365.0), 2) if rcm_cash > 0 else 0.0
    return {
        "seller_type": st,
        "hsn_scope": hs,
        "hsn_label": "HSN 8549 (E-Waste)" if hs == "8549" else "Ch. 72–81 (Metal Scrap)",
        "gst_pct": gst_pct,
        "rcm_cash_inr": rcm_cash,
        "gst_tds_inr": gst_tds,
        "net_cash_to_seller_inr": round(taxable - gst_tds, 2) if st == "registered" else round(taxable, 2),
        "total_cash_outlay_inr": round(taxable + rcm_cash, 2),
        "rcm_einvoice_required": st == "unregistered",
        "self_invoice_required": st == "unregistered",
        "gstr7_required": gst_tds > 0,
        "wc_carry_30d_inr": wc_30d,
        "note": (
            "1 Nov 2026 RCM: 18% cash outflow + self-invoice; inward RCM e-invoice mandatory from 1 Jan 2027 (>₹5 Cr turnover)."
            if st == "unregistered"
            else ("2% GST TDS applies on registered contracts >₹2.5L excl. GST (monthly GSTR-7)." if gst_tds > 0 else "Standard forward-charge registered supply (below ₹2.5L TDS threshold).")
        ),
    }


def _ensure_column(c, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    if col not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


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
                mdm_status TEXT DEFAULT 'clear',
                mdm_days_locked INTEGER DEFAULT 0,
                FOREIGN KEY(deal_id) REFERENCES deals(id) ON DELETE CASCADE
            )
        """)
        _ensure_column(c, "deals", "seller_type", "TEXT DEFAULT 'registered'")
        _ensure_column(c, "deals", "hsn_scope", "TEXT DEFAULT '8549'")
        _ensure_column(c, "deals", "rcm_cash_inr", "REAL DEFAULT 0.0")
        _ensure_column(c, "deals", "gst_tds_inr", "REAL DEFAULT 0.0")
        _ensure_column(c, "deals", "rcm_einvoice_required", "INTEGER DEFAULT 0")
        _ensure_column(c, "deals", "server_mode", "TEXT DEFAULT 'whole'")
        _ensure_column(c, "deal_lines", "mdm_status", "TEXT DEFAULT 'clear'")
        _ensure_column(c, "deal_lines", "mdm_days_locked", "INTEGER DEFAULT 0")
        _ensure_column(c, "deal_lines", "pkg_weight_pct", "REAL DEFAULT 0.0")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_BRAND_TOKENS = {"dell", "hp", "lenovo", "apple", "samsung", "google", "cisco", "ubiquiti", "brother", "lg", "acer", "asus", "microsoft"}
_PARTIAL_LOCK_RE = re.compile(r"\b(\d{1,4})\s*(?:units?|pcs?|nos?|x|laptops?|devices?)?\s*(?:with\s*)?(?:bios|mdm|icloud|activation)\s*lock", re.I)


def _exact_cached_market(category: str, model: str, max_age_days: int = 30) -> ModelSpecs | None:
    """Read-only exact/token-subset match in `model_cache` (never returns generic category cache)."""
    from .lookup import CACHE_VERSION, _key
    for candidate in (model.strip(), clean_lookup_query(model)):
        if not candidate:
            continue
        hit = store.get_model_cache(_key(candidate, category), max_age_days)
        if hit and (hit.market.get("usable") or hit.refurb):
            return hit
    if not model.strip():
        return None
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
    return best_hit


def _cached_market(category: str, model: str) -> ModelSpecs | None:
    """Read-only lookup from `model_cache` matching exact key OR longest token-subset exact model, then generic."""
    from .lookup import CACHE_VERSION
    hit = _exact_cached_market(category, model, 30)
    if hit:
        return hit
    return store.get_model_cache(f"{CACHE_VERSION}:generic:{category}", 30)


def warm_market_cache(
    raw_lines: list[dict],
    provider,
    refresh: bool = False,
    max_workers: int = 2,
    per_item_timeout: float = 22.0,
    total_budget: float = 65.0,
) -> dict:
    """Run live Indian resale lookups for working non-hazard Excel lines and store results in `model_cache`."""
    from .lookup import CACHE_VERSION, generic_cached, lookup_cached

    stats = {
        "provider": getattr(provider, "name", "unknown"),
        "checked": 0,
        "live_hits": 0,
        "cache_hits": 0,
        "fallbacks": 0,
        "timed_out": 0,
    }
    if provider is None:
        return stats

    cats = devices()["categories"]
    # Build deduplicated targets: ("model", cat, cleaned_query) or ("generic", cat, "")
    targets: dict[tuple[str, str, str], bool] = {}
    for ln in raw_lines:
        cat = ln.get("category", "")
        cond = ln.get("condition", "unknown")
        if cat == "review_required" or cat not in cats or cond != "working":
            continue
        if _hazard_applies(cats[cat]["hazard"], cat, cond):
            continue
        raw_model = str(ln.get("model") or "").strip()
        cleaned = "" if is_variant_only_model(raw_model) else clean_lookup_query(raw_model)
        if cleaned:
            targets[("model", cat, cleaned)] = True
        else:
            targets[("generic", cat, "")] = True

    if not targets:
        return stats

    stats["checked"] = len(targets)
    pending: list[tuple[str, str, str]] = []
    for kind, cat, q in targets:
        if not refresh:
            if kind == "model" and _exact_cached_market(cat, q, 7) is not None:
                stats["cache_hits"] += 1
                continue
            if kind == "generic":
                g_hit = store.get_model_cache(f"{CACHE_VERSION}:generic:{cat}", 7)
                if g_hit and g_hit.market.get("usable"):
                    stats["cache_hits"] += 1
                    continue
        pending.append((kind, cat, q))

    if not pending:
        return stats

    def _run_one(item: tuple[str, str, str]) -> str:
        kind, cat, q = item
        if kind == "model":
            sp = lookup_cached(provider, q, cat, refresh=refresh)
            if sp and (sp.market.get("usable") or sp.refurb):
                return "live"
            gen = generic_cached(provider, cat, refresh=refresh)
            if gen and gen.market.get("usable"):
                return "fallback"
            return "fallback"
        gen = generic_cached(provider, cat, refresh=refresh)
        return "live" if (gen and gen.market.get("usable")) else "fallback"

    deadline = time.monotonic() + total_budget
    ex = ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(pending))))
    futures = {ex.submit(_run_one, t): t for t in pending}
    done_futs = set()
    try:
        for fut in as_completed(futures, timeout=max(0.5, total_budget)):
            done_futs.add(fut)
            rem = deadline - time.monotonic()
            if rem <= 0:
                stats["timed_out"] += 1
                continue
            try:
                outcome = fut.result(timeout=min(per_item_timeout, max(0.5, rem)))
                if outcome == "live":
                    stats["live_hits"] += 1
                else:
                    stats["fallbacks"] += 1
            except TimeoutError:
                stats["timed_out"] += 1
            except Exception as e:
                print("deal live lookup error:", repr(e))
                stats["fallbacks"] += 1
    except TimeoutError:
        pass
    finally:
        for fut in futures:
            if fut not in done_futs:
                fut.cancel()
                stats["timed_out"] += 1
        ex.shutdown(wait=False, cancel_futures=True)
    return stats


def _line_gross(line: dict, inr_rate: float, px: dict, cats: dict, hz: dict, use_cache: bool = True, server_mode: str = "whole") -> dict:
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
            af = AGE_FACTOR.get(age, AGE_FACTOR["unknown"])
            resale_lo_inr = c["resale_usd"][0] * af * inr_rate * qty
            resale_hi_inr = c["resale_usd"][1] * af * inr_rate * qty
            resale_basis, resale_src = "seed_resale", "Generic seed estimate (age-adjusted)"

        # Discount BIOS/MDM/cloud enrollment locks (ABM / Android Enterprise / Autopilot / BitLocker escrow)
        risks = set(line.get("risk_flags") or [])
        mdm_st = str(line.get("mdm_status") or "clear").strip().lower()
        mdm_days = max(0, int(line.get("mdm_days_locked") or 0))
        haircut = 1.0
        haircut_note = ""
        if mdm_st in VALID_MDM_STATUSES and mdm_st != "clear":
            if mdm_days >= 30:
                haircut = 0.0
                extra_flags.append("mdm_30d_cutoff")
                haircut_note = f"MDM {mdm_st} ≥30d cutoff -> scrap floor"
            else:
                pct_drop = min(0.65, 0.25 + 0.015 * mdm_days)
                haircut *= (1.0 - pct_drop)
                extra_flags.append("mdm_unenroll_pending")
                haircut_note = f"MDM {mdm_st} ({mdm_days}d, −{round(pct_drop*100)}%)"
        elif "bios_lock_risk" in risks:
            pm = _PARTIAL_LOCK_RE.search(notes_blob)
            locked_n = min(qty, int(pm.group(1))) if pm and int(pm.group(1)) > 0 else qty
            frac = locked_n / max(qty, 1)
            haircut *= (1.0 - 0.55 * frac)
            haircut_note = f"BIOS haircut on {locked_n}/{qty} units"
        if "no_storage_note" in risks and haircut > 0:
            haircut *= 0.85
            haircut_note = (haircut_note + ", no-SSD -15%").strip(", ")
        resale_lo_inr *= haircut
        resale_hi_inr *= haircut

        resale_mid = (resale_lo_inr + resale_hi_inr) / 2.0
        if server_mode == "partout" and cat == "server" and haircut > 0:
            resale_mid *= SERVER_PARTOUT_UPLIFT
            resale_lo_inr *= SERVER_PARTOUT_UPLIFT
            resale_hi_inr *= SERVER_PARTOUT_UPLIFT
            haircut_note = (haircut_note + ", server part-out +28% DRAM/comp").strip(", ")
        refurb_pct = float(px.get("refurb_cost_pct", 0.25))
        if resale_mid * (1 - refurb_pct) > scrap_inr and resale_hi_inr > 0:
            gross_used_inr = round(resale_mid, 2)
            refurb_cost_inr = round(resale_mid * refurb_pct, 2)
            basis = resale_basis
            source_note = resale_src + (f" ({haircut_note})" if haircut_note else "")
        else:
            gross_used_inr = scrap_inr
            refurb_cost_inr = 0.0
            if haircut_note:
                source_note = f"{source_note} ({haircut_note})"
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
    server_mode: str = "whole",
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
        g = _line_gross(ln, inr_rate, px, cats, hz, use_cache=use_cache, server_mode=server_mode)
        if ln["category"] == "review_required":
            er = {"schedule_code": "NON_EPR", "rate_inr_kg": 0.0}
            epr_inr = 0.0
            freight_alloc = 0.0
        else:
            er = epr.rate_for_category(ln["category"], mode=epr_mode)
            pkg_pct = max(0.0, min(70.0, float(ln.get("pkg_weight_pct") or 0.0)))
            net_epr_kg = kg * (1.0 - pkg_pct / 100.0)
            epr_inr = round(net_epr_kg * er["rate_inr_kg"], 2) if include_epr else 0.0
            share = (kg / site_mass[site]) if site_mass.get(site, 0) > 0 else 0.0
            freight_alloc = round(site_quotes[site]["cost_mid_inr"] * share, 2) if site in site_quotes else 0.0
        wipe_cost = round(wipe_unit * qty, 2) if g["data_bearing"] else 0.0
        net_floor = round(g["gross_used_inr"] + epr_inr - g["refurb_cost_inr"] - wipe_cost - g["hazard_cost_inr"] - freight_alloc, 2)
        merged_flags = _recompute_line_flags(ln, g.get("extra_flags") or [])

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
    d["seller_type"] = d.get("seller_type") or "registered"
    d["hsn_scope"] = d.get("hsn_scope") or "8549"
    d["server_mode"] = d.get("server_mode") or "whole"
    d["tax_summary"] = compute_gst_summary(d["active_bid_inr"], d["seller_type"], d["hsn_scope"], float(d.get("gst_pct") or 18.0))
    d["rcm_cash_inr"] = d["tax_summary"]["rcm_cash_inr"]
    d["gst_tds_inr"] = d["tax_summary"]["gst_tds_inr"]
    d["rcm_einvoice_required"] = d["tax_summary"]["rcm_einvoice_required"]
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


def prepare_reprice(
    existing: dict,
    bid_mode: str | None = None,
    target_margin_pct: float | None = None,
    include_epr: bool | None = None,
    epr_mode: str | None = None,
    wipe_mode: str | None = None,
    line_updates: list[dict] | None = None,
    seller_type: str | None = None,
    hsn_scope: str | None = None,
    server_mode: str | None = None,
) -> tuple[str, float, bool, str, str, str, str, str, list[dict]]:
    """Validate config & line edits and build normalized raw_lines before live lookup or repricing."""
    bm = existing["bid_mode"] if bid_mode is None else str(bid_mode).strip().lower()
    if bm not in VALID_BID_MODES:
        raise ValueError(f"Invalid bid_mode '{bid_mode}'. Choose from: aggressive, target, safe.")
    tm = existing["target_margin_pct"] if target_margin_pct is None else float(target_margin_pct)
    if not (0.0 <= tm <= 0.65):
        raise ValueError("target_margin_pct must be between 0.0 and 0.65.")
    ie = existing["include_epr"] if include_epr is None else bool(include_epr)
    em = existing["epr_mode"] if epr_mode is None else str(epr_mode).strip().lower()
    if em not in VALID_EPR_MODES:
        raise ValueError(f"Invalid epr_mode '{epr_mode}'. Choose from: floor, active, market, ceiling.")
    wm = existing["wipe_mode"] if wipe_mode is None else str(wipe_mode).strip().lower()
    if wm not in VALID_WIPE_MODES:
        raise ValueError(f"Invalid wipe_mode '{wipe_mode}'. Choose from: offsite, onsite, shred, none.")
    st = (existing.get("seller_type") or "registered") if seller_type is None else str(seller_type).strip().lower()
    if st not in VALID_SELLER_TYPES:
        raise ValueError(f"Invalid seller_type '{seller_type}'. Choose from: registered, unregistered.")
    hs = (existing.get("hsn_scope") or "8549") if hsn_scope is None else str(hsn_scope).strip()
    if hs not in VALID_HSN_SCOPES:
        raise ValueError(f"Invalid hsn_scope '{hsn_scope}'. Choose from: 8549, 72_81.")
    sm = (existing.get("server_mode") or "whole") if server_mode is None else str(server_mode).strip().lower()
    if sm not in VALID_SERVER_MODES:
        raise ValueError(f"Invalid server_mode '{server_mode}'. Choose from: whole, partout.")

    updates_by_id: dict[int, dict] = {}
    for u in (line_updates or []):
        if "id" not in u:
            continue
        try:
            lid = int(u["id"])
        except (TypeError, ValueError):
            raise ValueError(f"Invalid line id '{u['id']}'.")
        updates_by_id[lid] = u

    raw_lines = []
    cats = devices()["categories"]
    for ln in existing["lines"]:
        u = updates_by_id.get(ln["id"], {})
        cat = u.get("category", ln["category"])
        if cat not in cats and cat != "review_required":
            raise ValueError(f"Invalid category '{cat}' on line {ln['id']}.")
        if "qty" in u:
            raw_q = u["qty"]
            if isinstance(raw_q, bool):
                raise ValueError(f"Invalid qty '{raw_q}' on line {ln['id']}.")
            try:
                qty_val = int(str(raw_q).strip())
            except (TypeError, ValueError):
                raise ValueError(f"Invalid qty '{raw_q}' on line {ln['id']}. Enter a whole number between 1 and 10000.")
            if not (1 <= qty_val <= 10000):
                raise ValueError(f"Invalid qty '{qty_val}' on line {ln['id']}. Must be between 1 and 10000.")
            qty = qty_val
        else:
            qty = int(ln["qty"])

        cond = str(u.get("condition", ln["condition"])).strip().lower()
        if cond not in VALID_CONDITIONS:
            raise ValueError(f"Invalid condition '{cond}' on line {ln['id']}. Choose from: working, damaged, unknown.")
        age_band = str(u.get("age_band", ln["age_band"])).strip().lower()
        if age_band not in VALID_AGE_BANDS:
            raise ValueError(f"Invalid age_band '{age_band}' on line {ln['id']}. Choose from: unknown, lt3, 3to6, gt6.")
        mdm_st = str(u.get("mdm_status", ln.get("mdm_status") or "clear")).strip().lower()
        if mdm_st not in VALID_MDM_STATUSES:
            raise ValueError(f"Invalid mdm_status '{mdm_st}' on line {ln['id']}.")
        try:
            mdm_days = max(0, min(365, int(u.get("mdm_days_locked", ln.get("mdm_days_locked") or 0))))
        except (TypeError, ValueError):
            raise ValueError(f"Invalid mdm_days_locked on line {ln['id']}.")
        try:
            pkg_pct = max(0.0, min(70.0, float(u.get("pkg_weight_pct", ln.get("pkg_weight_pct") or 0.0))))
        except (TypeError, ValueError):
            raise ValueError(f"Invalid pkg_weight_pct on line {ln['id']}.")

        unit_kg = 0.0 if cat == "review_required" else float(cats[cat]["mass_kg"])
        label = "Unmapped — Review Required" if cat == "review_required" else cats[cat]["label"]
        raw_lines.append({
            "id": ln["id"],
            "row_no": ln["row_no"],
            "category": cat,
            "label": label,
            "model": str(u.get("model", ln["model"]))[:120],
            "specs": str(u.get("specs", ln["specs"]))[:200],
            "site": str(u.get("site", ln["site"]))[:120].strip() or "New Delhi",
            "qty": qty,
            "unit_kg": unit_kg,
            "total_kg": round(unit_kg * qty, 2),
            "condition": cond,
            "age_band": age_band,
            "mdm_status": mdm_st,
            "mdm_days_locked": mdm_days,
            "pkg_weight_pct": pkg_pct,
            "risk_flags": ln["risk_flags"],
            "raw": ln["raw"],
        })
    return bm, tm, ie, em, wm, st, hs, sm, raw_lines


def reprice_deal(
    deal_id: str,
    bid_mode: str | None = None,
    target_margin_pct: float | None = None,
    include_epr: bool | None = None,
    epr_mode: str | None = None,
    wipe_mode: str | None = None,
    line_updates: list[dict] | None = None,
    seller_type: str | None = None,
    hsn_scope: str | None = None,
    server_mode: str | None = None,
) -> dict | None:
    """Update deal parameters or edited line fields and re-run the Deal Desk P&L."""
    existing = get_deal(deal_id)
    if not existing:
        return None
    bm, tm, ie, em, wm, st, hs, sm, raw_lines = prepare_reprice(
        existing, bid_mode, target_margin_pct, include_epr, epr_mode, wipe_mode, line_updates, seller_type, hsn_scope, server_mode
    )

    priced = price_deal_lines(raw_lines, tm, ie, em, wm, bm, server_mode=sm)
    new_warnings = _recompute_deal_warnings(existing.get("warnings") or [], priced["lines"])
    t = priced["totals"]
    tax = compute_gst_summary(t["active_bid_inr"], st, hs, float(existing.get("gst_pct") or 18.0))
    now = _now()
    with store._conn() as c:
        c.execute(
            """UPDATE deals SET bid_mode=?, target_margin_pct=?, include_epr=?, epr_mode=?, wipe_mode=?,
                seller_type=?, hsn_scope=?, server_mode=?, rcm_cash_inr=?, gst_tds_inr=?, rcm_einvoice_required=?,
                total_units=?, total_mass_kg=?, total_gross_inr=?, total_epr_inr=?,
                total_refurb_inr=?, total_wipe_inr=?, total_hazard_inr=?, total_logistics_inr=?,
                max_break_even_inr=?, bid_aggressive_inr=?, bid_target_inr=?, bid_safe_inr=?,
                sites_json=?, stress_json=?, warnings_json=?, updated_at=? WHERE id=?""",
            (
                bm, tm, int(ie), em, wm,
                st, hs, sm, tax["rcm_cash_inr"], tax["gst_tds_inr"], int(tax["rcm_einvoice_required"]),
                t["total_units"], t["total_mass_kg"], t["total_gross_inr"], t["total_epr_inr"],
                t["total_refurb_inr"], t["total_wipe_inr"], t["total_hazard_inr"], t["total_logistics_inr"],
                t["max_break_even_inr"], t["bid_aggressive_inr"], t["bid_target_inr"], t["bid_safe_inr"],
                json.dumps(priced["sites"]), json.dumps(priced["stress"]), json.dumps(new_warnings), now, deal_id,
            ),
        )
        for ln in priced["lines"]:
            c.execute(
                """UPDATE deal_lines SET category=?, label=?, model=?, specs=?, site=?, qty=?, unit_kg=?, total_kg=?,
                    condition=?, age_band=?, mdm_status=?, mdm_days_locked=?, pkg_weight_pct=?, resale_low_inr=?, resale_high_inr=?, scrap_inr=?,
                    epr_schedule=?, epr_rate_inr_kg=?, epr_inr=?, refurb_cost_inr=?, wipe_cost_inr=?,
                    hazard_cost_inr=?, freight_alloc_inr=?, gross_used_inr=?, net_floor_inr=?, bid_unit_inr=?,
                    basis=?, rate_item=?, source_note=?, risk_flags_json=?, market_json=? WHERE id=? AND deal_id=?""",
                (
                    ln["category"], ln["label"], ln["model"], ln["specs"], ln["site"], ln["qty"],
                    ln["unit_kg"], ln["total_kg"], ln["condition"], ln["age_band"],
                    ln.get("mdm_status", "clear"), int(ln.get("mdm_days_locked") or 0), float(ln.get("pkg_weight_pct") or 0.0),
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
               else ("NIST SP 800-88 Rev.2 (IEEE 2883) + DPDP CoD" if ln["category"] in ("smartphone", "tablet", "laptop", "desktop_pc", "server", "hard_disk", "network_gear", "printer", "biometric_device", "card_swipe")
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
