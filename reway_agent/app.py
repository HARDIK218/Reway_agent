"""Reway instant-quote API. Run:  uvicorn reway_agent.app:app --reload"""
import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
import hmac
import importlib.util
import io
import os
from pathlib import Path
import time

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import store
from .lookup import generic_cached, get_provider, lookup_cached
import re
from .ocr import get_reader, read_document_text
from .catalog import devices
from .compliance import REGIONS
from .detectors import get_detector
from .agent import missing_info
from . import assay_ops, audit, battery_ops, calibration, certificates, deal_engine, epr, exports, gst_ops, logistics, pricebook, ratecard, rfq
from . import intake_graph as G
from .engine import build_quote
from .llm import get_llm
from .report import render_pdf
from .schemas import InventoryItem, LabelInfo, LeadIn, Quote

Image.MAX_IMAGE_PIXELS = 40_000_000

def _load_env() -> None:
    """Read KEY=VALUE lines from .env next to the project (real environment variables win)."""
    f = Path(__file__).parent.parent / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip().strip('"\''))


_load_env()
MAX_FILES, MAX_BYTES = 12, 10 * 1024 * 1024
RATE_LIMIT, RATE_WINDOW = int(os.getenv("REWAY_RATE_LIMIT", "20")), 3600  # quotes per IP per hour (vision calls cost money)
STATIC = Path(__file__).parent / "static"

@asynccontextmanager
async def _lifespan(_app):
    from . import refresh
    refresh.start_scheduler(lookup_provider)      # nightly second-hand market refresh (REWAY_MARKET_REFRESH=off disables)
    yield


app = FastAPI(title="Reway Instant Quote", version="0.1.0", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def _no_stale_static(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp

_detector = None
_lookup = None
_reader = None
_llm = None
_hits: dict[str, deque] = defaultdict(deque)


def detector():
    global _detector
    if _detector is None:
        _detector = get_detector()
    return _detector


def lookup_provider():
    global _lookup
    if _lookup is None:
        _lookup = get_provider()
    return _lookup


_default_llm = None


def chat_llm():
    """The injected model (tests) or the default one. Does not set _llm, so the graph keeps its own model chain."""
    global _default_llm
    if _llm is not None:
        return _llm
    if _default_llm is None:
        _default_llm = get_llm()
    return _default_llm


def _graph_models():
    """Tests (or a single configured model) set app._llm; otherwise the graph picks its own Groq model chain."""
    if _llm is not None:
        G.LLMS.update(extract=_llm, verify=_llm)


def label_reader():
    global _reader
    if _reader is None:
        _reader = get_reader()
    return _reader


def _rate_limit(request: Request) -> None:
    ip, now = (request.client.host if request.client else "?"), time.time()
    if len(_hits) > 1000:
        for k in [k for k, dq in _hits.items() if not dq or now - dq[-1] > RATE_WINDOW]:
            _hits.pop(k, None)
    q = _hits[ip]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(429, "Too many requests. Please try again later.")
    q.append(now)


def _region(r: str) -> str:
    return "IN"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


def _configured_detector_name() -> str:
    if _detector is not None:
        return _detector.name
    env = (os.getenv("REWAY_DETECTOR") or "").strip().lower()
    if env:
        return env
    from .detectors.vlm import resolve_vlm_config
    if os.getenv("ANTHROPIC_API_KEY"):
        return "claude"
    if resolve_vlm_config() is not None:
        return "vlm"
    if all(importlib.util.find_spec(m) for m in ("torch", "transformers")):
        return "owlv2"
    return "none"


def _configured_ocr_name() -> str:
    import shutil
    if _reader is not None:
        return _reader.name
    env = (os.getenv("REWAY_OCR") or "").strip().lower()
    if env:
        return env
    from .detectors.vlm import resolve_vlm_config
    if os.getenv("ANTHROPIC_API_KEY"):
        return "claude"
    if resolve_vlm_config() is not None:
        return "vlm"
    return "tesseract" if shutil.which("tesseract") else "none"


def _configured_lookup_name() -> str:
    if _lookup is not None:
        return _lookup.name
    return (os.getenv("REWAY_LOOKUP") or ("claude_web" if os.getenv("ANTHROPIC_API_KEY") else "open")).lower()


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "detector": _configured_detector_name(),
        "lookup": _configured_lookup_name(),
        "ocr": _configured_ocr_name(),
        "assistant": "langgraph/" + chat_llm().name,
        "region": "IN",
    }


@app.get("/api/categories")
def categories():
    cats = devices()["categories"]
    return {"categories": {k: v["label"] for k, v in cats.items()}, "hints": {k: v["hint"] for k, v in cats.items() if v.get("hint")}, "regions": REGIONS}


@app.post("/api/quote", response_model=Quote)
async def create_quote(request: Request, files: list[UploadFile] = File(default=[]), region: str = Form("IN"),
                       description: str = Form("", max_length=1000)):
    """Photos, a plain-words description, or both. The description is applied on top of what the photos show."""
    _rate_limit(request)
    description = description.strip()
    if not description and not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(400, f"Upload between 1 and {MAX_FILES} photos, or describe your equipment.")
    if len(files) > MAX_FILES:
        raise HTTPException(400, f"Upload at most {MAX_FILES} photos.")
    images: list[bytes] = []
    for f in files:
        data = await f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Each photo must be under 10 MB.")
        try:
            Image.open(io.BytesIO(data)).verify()
        except Exception:
            raise HTTPException(400, f"'{f.filename}' is not a valid image.")
        images.append(data)
    dets = []
    if images:
        try:
            dets = await run_in_threadpool(detector().detect, images)
        except Exception as e:  # don't leak provider errors to the client
            print("detector error:", repr(e))
            if not description:
                raise HTTPException(502, "Photo analysis failed. Please try again or add items manually.")
    items = [InventoryItem(category=d.category, count=d.count, condition=d.condition, note=d.note) for d in dets]
    confs = [d.confidence for d in dets]
    q = build_quote(items, detector=detector().name if images else "description", region=_region(region), confidences=confs)
    if description:
        try:
            _graph_models()
            res = await run_in_threadpool(G.run_turn, items, description, [])
            if res["changes"]:
                q = await reprice(q, res["items"], region)
                q.understood = res["changes"] + res["flags"]
            else:
                q.warnings.append("We could not apply your description. Please use the questions below.")
        except Exception as e:
            print("agent error:", repr(e))
            q.warnings.append("Description could not be parsed. Edit the table below.")
    store.save_quote(q)
    return q


class InventoryUpdate(BaseModel):
    items: list[InventoryItem]
    region: str = "IN"


_VARIANT_ONLY_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?\s*(?:ton|t|ah|inch|in|kg|va|kva|l|ltr)|front\s*load|top\s*load|semi\s*auto(?:matic)?|"
    r"single\s*door|double\s*door|iron(?:\s*body)?|plastic(?:\s*body)?|battery\s*only|without\s*battery|"
    r"all.?in.?one|aio|crt\s*tv|tv|scanner|fax|mouse|laptop\s*charger|led|lcd)$",
    re.I,
)


def _is_variant_only_model(text: str) -> bool:
    t = " ".join((text or "").strip().split())
    return bool(t and _VARIANT_ONLY_RE.match(t))


async def reprice(old: Quote, items: list[InventoryItem], region: str, confidences: list[float | None] | None = None) -> Quote:
    """Look up each working model (cached, concurrency-capped with per-item timeout) and fall back to category market."""
    sem = asyncio.Semaphore(2)

    async def find(it: InventoryItem):
        if it.category not in devices()["categories"]:
            return None
        if it.condition != "working":
            return None
        model_txt = it.model.strip()
        if _is_variant_only_model(model_txt):
            model_txt = ""  # pure variant ("1.5 ton", "100 AH") belongs to rate-card rules, not exact-model market scraping
        async with sem:
            try:
                async def _do():
                    if model_txt:
                        sp = await run_in_threadpool(lookup_cached, lookup_provider(), model_txt, it.category)
                        if sp and (sp.refurb or sp.market.get("usable")):
                            return sp
                        gen = await run_in_threadpool(generic_cached, lookup_provider(), it.category)
                        if gen and gen.market.get("usable"):
                            if sp:
                                sp.market = gen.market
                                return sp
                            return gen
                        return sp
                    return await run_in_threadpool(generic_cached, lookup_provider(), it.category)

                return await asyncio.wait_for(_do(), timeout=22.0)
            except asyncio.TimeoutError:
                print(f"lookup timeout for {it.category}:{model_txt or 'generic'}")
                from .lookup import CACHE_VERSION, _key
                if model_txt:
                    hit = store.get_model_cache(_key(model_txt, it.category), 30)
                    if hit and (hit.market.get("usable") or hit.refurb):
                        return hit
                return store.get_model_cache(f"{CACHE_VERSION}:generic:{it.category}", 30)
            except Exception as e:
                print("lookup error:", repr(e))
                return None

    specs = await asyncio.gather(*(find(it) for it in items))
    if confidences is None:
        old_by_cat: dict[str, list[float | None]] = defaultdict(list)
        for ln in old.lines:
            old_by_cat[ln.category].append(ln.confidence)
        confidences = [old_by_cat[it.category].pop(0) if old_by_cat.get(it.category) else None for it in items]
    q = build_quote(items, detector=old.detector.split("+")[0] + "+edited", region=_region(region),
                    confidences=confidences, quote_id=old.id, created=old.created, specs=list(specs))
    store.save_quote(q)
    return q


@app.put("/api/quote/{quote_id}/inventory", response_model=Quote)
async def update_inventory(quote_id: str, body: InventoryUpdate, request: Request):
    """Confirm/edit step: applies the client's answers (works? model? age?) and re-prices."""
    old = store.get_quote(quote_id)
    if not old:
        raise HTTPException(404, "Quote not found.")
    if len(body.items) > 50:
        raise HTTPException(400, "Too many lines.")
    if any(it.model.strip() or it.condition == "working" for it in body.items):
        _rate_limit(request)  # lookups cost time/money; cached ones are free but we keep it simple
    try:
        return await reprice(old, body.items, body.region)
    except ValueError as e:
        raise HTTPException(400, str(e))


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    history: list[dict] = []
    region: str = "IN"


class ChatOut(BaseModel):
    reply: str
    quote: Quote
    missing: list[dict]
    pending: bool = False          # True: changes are proposed and wait for the customer's confirmation
    turn: str = ""                 # persistent quote thread id passed back to /chat/confirm
    changes: list[str] = []
    flags: list[str] = []


class ConfirmIn(BaseModel):
    turn: str = Field(min_length=3, max_length=80)
    accept: bool
    region: str = "IN"


def _missing(q: Quote) -> list[dict]:
    return missing_info([InventoryItem(category=l.category, count=l.count, condition=l.condition, model=l.model, age_band=l.age_band) for l in q.lines])


@app.post("/api/quote/{quote_id}/chat", response_model=ChatOut)
async def chat(quote_id: str, body: ChatIn, request: Request):
    """Plain-words edits through the persistent LangGraph thread (thread_id = quote_id)."""
    old = store.get_quote(quote_id)
    if not old:
        raise HTTPException(404, "Quote not found.")
    _rate_limit(request)
    items = [InventoryItem(category=l.category, count=l.count, condition=l.condition, note=l.note, model=l.model, age_band=l.age_band)
             for l in old.lines]
    try:
        _graph_models()
        res = await run_in_threadpool(G.start_turn, quote_id, items, body.message, body.history)
    except Exception as e:
        print("agent error:", repr(e))
        raise HTTPException(503, "Text update is unavailable right now. Edit the table below.")
    return ChatOut(reply=res["reply"], quote=old, missing=_missing(old), pending=res["pending"],
                   turn=quote_id if res["pending"] else "", changes=res["changes"], flags=res["flags"])


@app.post("/api/quote/{quote_id}/chat/confirm", response_model=ChatOut)
async def chat_confirm(quote_id: str, body: ConfirmIn):
    old = store.get_quote(quote_id)
    if not old:
        raise HTTPException(404, "Quote not found.")
    if body.turn != quote_id or not await run_in_threadpool(G.pending, body.turn):
        raise HTTPException(409, "Nothing is waiting for confirmation.")
    try:
        res = await run_in_threadpool(G.resume_turn, body.turn, body.accept)
    except Exception as e:
        print("agent error:", repr(e))
        raise HTTPException(503, "Text update is unavailable right now. Edit the table below.")
    q = await reprice(old, res["items"], body.region) if body.accept else old
    return ChatOut(reply=res["reply"], quote=q, missing=_missing(q))


@app.post("/api/ocr", response_model=LabelInfo)
async def read_label(request: Request, file: UploadFile = File(...)):
    """Read brand/model from a photo of a device label. The image is not stored."""
    _rate_limit(request)
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Photo must be under 10 MB.")
    try:
        Image.open(io.BytesIO(data)).verify()
    except Exception:
        raise HTTPException(400, "Not a valid image.")
    try:
        return await run_in_threadpool(label_reader().read, data)
    except Exception as e:
        print("ocr error:", repr(e))
        raise HTTPException(503, "Label reading is unavailable right now. Please type the model instead.")


@app.get("/api/quote/{quote_id}", response_model=Quote)
def get_quote(quote_id: str):
    q = store.get_quote(quote_id)
    if not q:
        raise HTTPException(404, "Quote not found.")
    return q


@app.get("/api/quote/{quote_id}/report.pdf")
def report(quote_id: str):
    q = store.get_quote(quote_id)
    if not q:
        raise HTTPException(404, "Quote not found.")
    return Response(render_pdf(q), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="reway-estimate-{q.id}.pdf"'})


class LogisticsIn(BaseModel):
    pickup_location: str = Field(default="", max_length=200)
    distance_km: float | None = Field(default=None, gt=0, le=5000)
    include_loader: bool = False


@app.post("/api/quote/{quote_id}/logistics")
async def quote_logistics(quote_id: str, body: LogisticsIn):
    """Estimate pickup transport cost (Porter Delhi NCR or B2B surface PTL) to Reway HQ in Rajender Nagar, New Delhi."""
    q = store.get_quote(quote_id)
    if not q:
        raise HTTPException(404, "Quote not found.")
    try:
        return await run_in_threadpool(
            logistics.estimate,
            body.pickup_location,
            q.total_mass_kg,
            q.total_low_usd * q.fx_rate,
            q.total_high_usd * q.fx_rate,
            body.distance_km,
            body.include_loader,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/leads")
def create_lead(lead: LeadIn, request: Request):
    _rate_limit(request)
    q = store.get_quote(lead.quote_id)
    if not q:
        raise HTTPException(404, "Quote not found.")
    # Recompute logistics server-side when a pickup location or distance is supplied (prevents tampering).
    if lead.pickup_location.strip() or (lead.distance_km is not None and lead.distance_km > 0):
        try:
            est = logistics.estimate(
                lead.pickup_location,
                q.total_mass_kg,
                q.total_low_usd * q.fx_rate,
                q.total_high_usd * q.fx_rate,
                lead.distance_km,
            )
            lead = lead.model_copy(update={
                "pickup_location": est["pickup_location"],
                "distance_km": est["distance_km"],
                "logistics_vehicle": est["vehicle"],
                "logistics_low_inr": est["cost_low_inr"],
                "logistics_high_inr": est["cost_high_inr"],
            })
        except ValueError:
            pass
    return {"ok": True, "lead_id": store.save_lead(lead, q)}


@app.get("/api/leads")
def leads(x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    return store.list_leads()


# ---------------- admin: price book ----------------
def _admin(token: str) -> None:
    expected = os.getenv("ADMIN_TOKEN", "")
    if not expected or expected == "change-me" or not hmac.compare_digest(token, expected):
        raise HTTPException(403, "Forbidden.")


class PriceEntry(BaseModel):
    category: str
    model: str = Field(min_length=2, max_length=120)
    low: float = Field(gt=0, le=pricebook.MAX_PRICE)
    median: float = Field(gt=0, le=pricebook.MAX_PRICE)
    high: float = Field(gt=0, le=pricebook.MAX_PRICE)
    n: int = Field(default=1, ge=1, le=100000)
    source: str = Field(default="manual entry", max_length=120)


class PriceImport(BaseModel):
    csv: str = Field(max_length=2_000_000)
    apply: bool = False
    min_n: int = Field(default=3, ge=1, le=100)
    source: str = Field(default="Reway sales import", max_length=120)


@app.get("/api/admin/price-book")
def price_book_list(x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    return [dict(r, age_days=pricebook.age_days(r["updated"])) for r in store.all_price_book()]


@app.put("/api/admin/price-book")
def price_book_put(e: PriceEntry, x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    if e.category not in devices()["categories"]:
        raise HTTPException(400, "Unknown category.")
    if not (e.low <= e.median <= e.high):
        raise HTTPException(400, "Need low <= median <= high.")
    from .lookup import book_key
    store.put_price_book(e.category, book_key(e.model), e.model.strip(), e.low, e.median, e.high, e.n, e.source)
    return {"ok": True}


@app.delete("/api/admin/price-book")
def price_book_delete(category: str, model: str, x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    from .lookup import book_key
    return {"deleted": store.delete_price_book(category, book_key(model))}


@app.post("/api/admin/price-book/import")
def price_book_import(body: PriceImport, x_admin_token: str = Header(default="")):
    """Aggregate a sales CSV into price-book entries. apply=false previews; apply=true writes."""
    _admin(x_admin_token)
    rows, problems = pricebook.parse_sales_csv(body.csv)
    entries, skipped = pricebook.aggregate(rows, body.min_n)
    written = pricebook.apply_entries(entries, body.source) if body.apply else 0
    return {"rows": len(rows), "entries": entries, "skipped": skipped, "problems": problems[:50], "written": written}


class RateCardImport(BaseModel):
    csv: str = Field(max_length=500_000)
    currency: str = Field(default="INR", pattern=r"^[A-Za-z]{3}$")
    apply: bool = False


@app.post("/api/admin/market/refresh", status_code=202)
def market_refresh(x_admin_token: str = Header(default="")):
    """Start a second-hand market refresh now (runs in the background; see /api/admin/market/status)."""
    _admin(x_admin_token)
    import threading
    from . import refresh
    if refresh.status["running"]:
        return {"started": False, "status": refresh.status}
    threading.Thread(target=refresh.run_once, args=(lookup_provider(),), daemon=True).start()
    return {"started": True}


@app.get("/api/admin/market/status")
def market_status(x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    from . import refresh
    return refresh.status


@app.get("/api/admin/rate-card")
def rate_card_get(x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    return ratecard.load()


@app.post("/api/admin/rate-card/import")
def rate_card_import(body: RateCardImport, x_admin_token: str = Header(default="")):
    """Replace the rate card from a price-sheet CSV (columns: Item, price like '30/KG' or '4000/Piece'). apply=false previews."""
    _admin(x_admin_token)
    items, problems = ratecard.parse_sheet(body.csv)
    if body.apply and items:
        ratecard.save(items, body.currency, "admin import")
    return {"items": items, "problems": problems, "written": len(items) if body.apply and items else 0}


@app.post("/api/admin/rate-card/import-xlsx")
async def rate_card_import_xlsx(
    file: UploadFile = File(...),
    currency: str = Form("INR"),
    apply: bool = Form(False),
    x_admin_token: str = Header(default=""),
):
    """Import a multi-tab Excel master rate workbook (consolidates highest price across all tabs)."""
    _admin(x_admin_token)
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "Workbook must be under 10 MB.")
    try:
        items, other, problems = await run_in_threadpool(ratecard.parse_workbook, raw)
    except Exception as e:
        raise HTTPException(400, f"Could not parse workbook: {str(e)[:120]}")
    if apply and items:
        ratecard.save_consolidated(items, other, currency, f"admin xlsx ({file.filename})")
    return {
        "items": len(items),
        "other_rows": len(other),
        "problems": problems[:50],
        "written": len(items) if apply and items else 0,
    }


# ---------------- Bid-to-Cert B2B: EPR rates ----------------
class EprRateUpdate(BaseModel):
    active_rate_inr_kg: float = Field(ge=0, le=500)
    rate_floor_inr_kg: float | None = Field(default=None, ge=0, le=500)
    rate_market_inr_kg: float | None = Field(default=None, ge=0, le=500)
    rate_ceiling_inr_kg: float | None = Field(default=None, ge=0, le=500)
    source_note: str | None = Field(default=None, max_length=300)


@app.get("/api/epr/rates")
def epr_rates_get():
    return epr.list_rates()


@app.get("/api/overview")
def overview_get(x_admin_token: str = Header(default="")):
    """Populated summary payload for the Overview home dashboard (never leaks private deals or competitor tabs)."""
    from datetime import date
    rc = ratecard.load()
    featured_names = {
        "Laptop", "Desktop CPU", "Monitor (LCD)", "AC 1.5 ton", "Window AC",
        "Single Door Fridge", "Printer", "UPS Battery", "Copper Scrap", "Aluminium Scrap",
    }
    sample_items = [
        {"name": i["name"], "unit": i["unit"], "price": i["price"]}
        for i in rc.get("items", []) if i["name"] in featured_names
    ]
    sample_items.sort(key=lambda x: x["price"], reverse=True)
    is_admin = _is_valid_admin(x_admin_token)
    deals = deal_engine.list_deals(include_demo=True)
    visible_deals = deals if is_admin else [d for d in deals if d["is_demo"]]
    # Count usable cached category markets (read-only)
    cached_cats = 0
    with store._model_cache_conn() as c:
        for row in c.execute("SELECT body FROM model_cache WHERE key LIKE 'm2:generic:%'"):
            try:
                import json as _j
                if _j.loads(row["body"]).get("market", {}).get("usable"):
                    cached_cats += 1
            except Exception:
                continue
    rates = epr.list_rates()
    itew = next((r for r in rates if r["schedule_code"] == "ITEW_CORE"), None)
    days_dpdp = max(0, (date(2027, 5, 13) - date.today()).days)
    return {
        "categories_count": len(devices()["categories"]),
        "rate_card_count": len(rc.get("items", [])),
        "rate_card_updated": rc.get("updated", ""),
        "rate_card_sample": sample_items,
        "cached_markets": cached_cats,
        "epr_itew_floor": itew["rate_floor_inr_kg"] if itew else 34.0,
        "epr_targets": epr.EPR_TARGETS_BY_FY,
        "metal_ec_benchmarks": epr.METAL_EC_BENCHMARKS,
        "epr_litigation_note": epr.LITIGATION_NOTE,
        "epr_schedules": [
            {"code": r["schedule_code"], "group": r["category_group"], "label": r["label"],
             "floor": r["rate_floor_inr_kg"], "active": r["active_rate_inr_kg"], "ceiling": r["rate_ceiling_inr_kg"]}
            for r in rates if r["schedule_code"] != "NON_EPR"
        ],
        "dpdp_deadline": "2027-05-13",
        "days_to_dpdp": days_dpdp,
        "deals_count": len(visible_deals),
        "pipeline_inr": round(sum(d["active_bid_inr"] for d in visible_deals), 2),
        "pipeline_units": sum(d["total_units"] for d in visible_deals),
        "pipeline_kg": round(sum(d["total_mass_kg"] for d in visible_deals), 1),
    }


@app.put("/api/admin/epr-rates/{schedule_code}")
def epr_rates_put(schedule_code: str, body: EprRateUpdate, x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    try:
        updated = epr.update_rate(
            schedule_code,
            body.active_rate_inr_kg,
            body.rate_floor_inr_kg,
            body.rate_market_inr_kg,
            body.rate_ceiling_inr_kg,
            body.source_note,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not updated:
        raise HTTPException(404, "Schedule code not found.")
    return updated


# ---------------- Bid-to-Cert B2B: Deals & RFQ Desk ----------------
def _is_valid_admin(token: str) -> bool:
    expected = os.getenv("ADMIN_TOKEN", "")
    return bool(expected and expected != "change-me" and hmac.compare_digest(token, expected))


def _require_deal(deal_id: str, token: str, allow_demo: bool = True) -> dict:
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise HTTPException(404, "Deal not found.")
    if deal["is_demo"] and allow_demo:
        return deal
    _admin(token)
    return deal


@app.get("/api/deals")
def deals_list(x_admin_token: str = Header(default="")):
    if _is_valid_admin(x_admin_token):
        return deal_engine.list_deals(include_demo=True)
    return [d for d in deal_engine.list_deals(include_demo=True) if d["is_demo"]]


@app.post("/api/deals/demo")
def deals_demo(reset: bool = False):
    """Return (or recreate) the synthetic 120-asset multi-site corporate tender demo."""
    if not reset:
        existing = [d for d in deal_engine.list_deals(include_demo=True) if d["is_demo"]]
        if existing:
            return deal_engine.get_deal(existing[0]["id"])
    raw = rfq.build_sample_rfq_xlsx()
    parsed = rfq.parse_rfq("sample_rfq_120.xlsx", raw, default_site="Cyber City Gurugram")
    deal = deal_engine.create_deal(
        title="Acme India — Q4 IT Refresh Tender (120 Assets, 3 Sites)",
        raw_lines=parsed["lines"],
        assets=parsed["assets"],
        client_name="Acme Corp India (Sample Demo)",
        client_gstin="07AABCA1234F1Z5",
        is_demo=True,
        target_margin_pct=0.22,
        include_epr=True,
        wipe_mode="offsite",
        bid_mode="target",
        warnings=parsed["warnings"],
        notes="Synthetic 3-site demo tender (Gurugram, Noida, Pune). Safe to explore.",
    )
    return deal


@app.get("/api/deals/demo/sample.xlsx")
def deals_demo_xlsx():
    return Response(
        rfq.build_sample_rfq_xlsx(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="sample_rfq_120.xlsx"'},
    )


@app.post("/api/deals/upload")
async def deals_upload(
    file: UploadFile = File(...),
    title: str = Form("Corporate ITAD Tender"),
    client_name: str = Form(""),
    client_gstin: str = Form(""),
    default_site: str = Form("New Delhi"),
    include_epr: bool = Form(True),
    wipe_mode: str = Form("offsite"),
    target_margin_pct: float = Form(0.22),
    live_lookup: bool = Form(True),
    x_admin_token: str = Header(default=""),
):
    _admin(x_admin_token)
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "RFQ file must be under 10 MB.")
    try:
        parsed = await run_in_threadpool(rfq.parse_rfq, file.filename or "rfq.xlsx", raw, default_site)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Could not parse RFQ file: {str(e)[:120]}")
    lookup_summary = None
    if live_lookup:
        lookup_summary = await run_in_threadpool(
            deal_engine.warm_market_cache, parsed["lines"], lookup_provider(), False
        )
    try:
        deal = await run_in_threadpool(
            deal_engine.create_deal,
            title or (file.filename or "Corporate ITAD Tender"),
            parsed["lines"],
            parsed["assets"],
            client_name,
            client_gstin,
            False,
            target_margin_pct,
            include_epr,
            "active",
            wipe_mode,
            "target",
            parsed["warnings"],
            f"Imported from {file.filename} ({parsed['sheet']}, {parsed['row_count']} rows)",
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if lookup_summary is not None:
        deal["lookup_summary"] = lookup_summary
    return deal


@app.get("/api/deals/{deal_id}")
def deal_get(deal_id: str, x_admin_token: str = Header(default="")):
    return _require_deal(deal_id, x_admin_token)


class DealConfigIn(BaseModel):
    bid_mode: str | None = None
    target_margin_pct: float | None = Field(default=None, ge=0.0, le=0.65)
    include_epr: bool | None = None
    epr_mode: str | None = None
    wipe_mode: str | None = None
    seller_type: str | None = None
    hsn_scope: str | None = None
    server_mode: str | None = None
    line_updates: list[dict] | None = None
    live_lookup: bool | None = None


def _line_edits_need_lookup(existing: dict, prepared_lines: list[dict]) -> bool:
    old_by_id = {ln["id"]: ln for ln in existing["lines"]}
    for pl in prepared_lines:
        old = old_by_id.get(pl["id"])
        if not old:
            continue
        if (pl["category"] != old["category"] or pl["model"].strip() != old["model"].strip() or pl["condition"] != old["condition"]) and pl["condition"] == "working":
            return True
    return False


@app.put("/api/deals/{deal_id}/config")
async def deal_config_put(deal_id: str, body: DealConfigIn, x_admin_token: str = Header(default="")):
    existing = _require_deal(deal_id, x_admin_token)
    try:
        bm, tm, ie, em, wm, st, hs, sm, raw_lines = deal_engine.prepare_reprice(
            existing,
            bid_mode=body.bid_mode,
            target_margin_pct=body.target_margin_pct,
            include_epr=body.include_epr,
            epr_mode=body.epr_mode,
            wipe_mode=body.wipe_mode,
            line_updates=body.line_updates,
            seller_type=body.seller_type,
            hsn_scope=body.hsn_scope,
            server_mode=body.server_mode,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

    lookup_summary = None
    should_lookup = (body.live_lookup is True) or (body.live_lookup is None and bool(body.line_updates) and _line_edits_need_lookup(existing, raw_lines))
    if should_lookup:
        old_by_id = {ln["id"]: ln for ln in existing["lines"]}
        if body.live_lookup is True:
            targets = raw_lines
        else:
            targets = [
                pl for pl in raw_lines
                if pl["condition"] == "working" and (
                    pl["category"] != old_by_id[pl["id"]]["category"]
                    or pl["model"].strip() != old_by_id[pl["id"]]["model"].strip()
                    or pl["condition"] != old_by_id[pl["id"]]["condition"]
                )
            ]
        lookup_summary = await run_in_threadpool(
            deal_engine.warm_market_cache, targets, lookup_provider(), False
        )
    try:
        updated = await run_in_threadpool(
            deal_engine.reprice_deal,
            deal_id,
            bm, tm, ie, em, wm, body.line_updates, st, hs, sm,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not updated:
        raise HTTPException(404, "Deal not found.")
    if lookup_summary is not None:
        updated["lookup_summary"] = lookup_summary
    return updated


@app.post("/api/deals/{deal_id}/refresh-prices")
async def deal_refresh_prices(deal_id: str, x_admin_token: str = Header(default="")):
    """Run live Indian resale lookups for all working lines in a deal and reprice it."""
    existing = _require_deal(deal_id, x_admin_token)
    lookup_summary = await run_in_threadpool(
        deal_engine.warm_market_cache, existing["lines"], lookup_provider(), True
    )
    updated = await run_in_threadpool(deal_engine.reprice_deal, deal_id)
    if not updated:
        raise HTTPException(404, "Deal not found.")
    updated["lookup_summary"] = lookup_summary
    return updated


class DealStatusIn(BaseModel):
    status: str


@app.put("/api/deals/{deal_id}/status")
def deal_status_put(deal_id: str, body: DealStatusIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return deal_engine.update_status(deal_id, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/export/buyer.xlsx")
def deal_export_buyer_xlsx(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        exports.render_buyer_xlsx(deal),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="reway-bid-{deal["ref_code"]}.xlsx"'},
    )


@app.get("/api/deals/{deal_id}/export/proposal.pdf")
def deal_export_proposal_pdf(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        exports.render_proposal_pdf(deal),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="reway-proposal-{deal["ref_code"]}.pdf"'},
    )


@app.get("/api/deals/{deal_id}/export/memo.pdf")
def deal_export_memo_pdf(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        exports.render_internal_memo_pdf(deal),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="reway-internal-memo-{deal["ref_code"]}.pdf"'},
    )


@app.get("/api/deals/{deal_id}/export/brsr.csv")
def deal_export_brsr_csv(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        certificates.render_brsr_csv(deal["id"]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="reway-brsr-scope3-{deal["ref_code"]}.csv"'},
    )


# ---------------- Bid-to-Cert B2B: Audit Ledger & Certificates ----------------
@app.get("/api/deals/{deal_id}/audit")
def deal_audit(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return {
        "reconciliation": audit.reconciliation(deal["id"]),
        "slips": audit.list_slips(deal["id"]),
        "certificates": certificates.list_certificates(deal["id"]),
    }


@app.get("/api/deals/{deal_id}/assets")
def deal_assets_get(deal_id: str, status: str = "", x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return audit.list_assets(deal["id"], status_filter=status)


class AssetUpsertIn(BaseModel):
    serial_no: str = Field(min_length=1, max_length=80)
    category: str = "laptop"
    model: str = ""
    site: str = "New Delhi"
    status: str = "picked_up"
    asset_tag: str = ""
    drive_serial: str = ""
    intake_weight_kg: float | None = Field(default=None, ge=0, le=50000)
    notes: str = ""
    verified_by: str = ""
    validated_by: str = ""
    key_escrow_purged: bool = False
    mdm_status: str = "clear"


@app.post("/api/deals/{deal_id}/assets")
def deal_assets_upsert(deal_id: str, body: AssetUpsertIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return audit.upsert_asset(
            deal_id, body.serial_no, body.category, body.model, body.site,
            body.status, body.asset_tag, body.drive_serial, body.intake_weight_kg, body.notes,
            verified_by=body.verified_by, validated_by=body.validated_by,
            key_escrow_purged=body.key_escrow_purged, mdm_status=body.mdm_status,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


class ShredIn(BaseModel):
    serial_no: str = Field(min_length=1, max_length=80)
    method: str = "Physical Shredding (DIN 66399 H-4)"
    ref: str = ""


@app.post("/api/deals/{deal_id}/assets/shred")
def deal_asset_shred(deal_id: str, body: ShredIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return audit.record_shred(deal_id, body.serial_no, body.method, body.ref)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.get("/api/deals/{deal_id}/sample-wipe.csv")
def deal_sample_wipe_csv(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        audit.build_sample_wipe_csv(deal["id"]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="blancco-sample-{deal["ref_code"]}.csv"'},
    )


@app.post("/api/deals/{deal_id}/wipe-log")
async def deal_wipe_log_upload(deal_id: str, file: UploadFile = File(...), x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File must be under 10 MB.")
    try:
        return audit.ingest_wipe_log(deal_id, file.filename or "wipe.csv", data)
    except ValueError as e:
        raise HTTPException(400, str(e))


class WeighbridgeIn(BaseModel):
    site: str = ""
    slip_no: str = ""
    gross_kg: float = Field(default=0.0, ge=0, le=500000)
    tare_kg: float = Field(default=0.0, ge=0, le=500000)
    net_kg: float = Field(default=0.0, ge=0, le=500000)
    ocr_raw: str = ""
    gst_einvoice_irn: str = ""
    electricity_kwh: float = Field(default=0.0, ge=0, le=1_000_000)
    photo_exif_status: str = ""
    photo_sha256: str = ""


@app.post("/api/deals/{deal_id}/weighbridge")
def deal_weighbridge_add(deal_id: str, body: WeighbridgeIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return audit.add_weighbridge_slip(
            deal_id, body.site, body.slip_no, body.gross_kg, body.tare_kg, body.net_kg, body.ocr_raw,
            gst_einvoice_irn=body.gst_einvoice_irn, electricity_kwh=body.electricity_kwh,
            photo_exif_status=body.photo_exif_status, photo_sha256=body.photo_sha256,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/deals/{deal_id}/weighbridge/ocr")
async def deal_weighbridge_ocr(deal_id: str, file: UploadFile = File(...), x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Image must be under 10 MB.")
    try:
        raw_text = await run_in_threadpool(read_document_text, data)
        parsed = audit.parse_weighbridge_text(raw_text)
        forensics = await run_in_threadpool(audit.inspect_photo_exif, data)
        return {**parsed, "ocr_raw": raw_text[:500], "photo_forensics": forensics}
    except Exception as e:
        raise HTTPException(503, f"OCR unavailable: {str(e)[:100]}")


class IssueCertIn(BaseModel):
    cert_type: str = "dpdp_cod"
    issued_by: str = "Reway Compliance"


@app.post("/api/deals/{deal_id}/certificates")
def deal_issue_cert(deal_id: str, body: IssueCertIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return certificates.issue_certificate(deal_id, body.cert_type, body.issued_by)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/certificates/{cert_id}/pdf")
def cert_pdf(cert_id: str, request: Request):
    cert = certificates.get_certificate(cert_id)
    if not cert:
        raise HTTPException(404, "Certificate not found.")
    verify_url = str(request.base_url).rstrip("/") + f"/verify/{cert_id}"
    return Response(
        certificates.render_certificate_pdf(cert_id, verify_url),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{cert["batch_no"]}.pdf"'},
    )


@app.get("/api/verify/{cert_id}")
def verify_cert_api(cert_id: str):
    res = certificates.public_verify(cert_id)
    if not res:
        raise HTTPException(404, "Certificate not found.")
    return res


@app.get("/verify/{cert_id}")
def verify_cert_page(cert_id: str):
    return FileResponse(STATIC / "verify.html")


# ---------------- Bid-to-Cert B2B: Actual-vs-Bid Calibration ----------------
class ActualIn(BaseModel):
    category: str
    actual_qty: int = Field(ge=0, le=100000)
    actual_kg: float = Field(ge=0, le=500000)
    actual_realized_inr: float = Field(ge=0, le=100_000_000)
    actual_logistics_inr: float = Field(default=0.0, ge=0, le=10_000_000)
    actual_wipe_inr: float = Field(default=0.0, ge=0, le=10_000_000)
    notes: str = Field(default="", max_length=200)


@app.post("/api/deals/{deal_id}/actuals")
def deal_actual_add(deal_id: str, body: ActualIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return calibration.record_actual(
            deal_id, body.category, body.actual_qty, body.actual_kg,
            body.actual_realized_inr, body.actual_logistics_inr, body.actual_wipe_inr, body.notes,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/actuals")
def deal_actuals_get(deal_id: str, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    return calibration.variance_report(deal_id)


@app.get("/api/calibration")
def calibration_overview(x_admin_token: str = Header(default="")):
    _admin(x_admin_token)
    return calibration.variance_report(None)


# ---------------- Phase 2-4: GST RCM/TDS, Battery/Black Mass, Assay, Dual-Weighment & Portal Transfers ----------------
@app.get("/api/deals/{deal_id}/tax")
def deal_tax_get(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return {"tax_summary": deal.get("tax_summary", {}), "documents": gst_ops.list_tax_docs(deal_id)}


class RcmBundleIn(BaseModel):
    buyer_gstin: str = ""
    supplier_name: str = ""
    supplier_state: str = "07"
    buyer_state: str = "07"


@app.post("/api/deals/{deal_id}/tax/rcm-bundle")
def deal_tax_rcm_bundle(deal_id: str, body: RcmBundleIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return gst_ops.build_rcm_bundle(deal_id, body.buyer_gstin, body.supplier_name, body.supplier_state, body.buyer_state)
    except ValueError as e:
        raise HTTPException(400, str(e))


class CreditNoteIn(BaseModel):
    doc_type: str = "credit_note"
    amount_inr: float = Field(gt=0, le=100_000_000)
    reason: str = "Post-supply assay / short-weight adjustment (Sec. 15(3)(b))"
    ref_invoice_no: str = ""


@app.post("/api/deals/{deal_id}/tax/credit-note")
def deal_tax_credit_note(deal_id: str, body: CreditNoteIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return gst_ops.create_credit_note(deal_id, body.doc_type, body.amount_inr, body.reason, body.ref_invoice_no)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/tax/gstr7.csv")
def deal_tax_gstr7(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        gst_ops.render_gstr7_csv(deal_id),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="gstr7-{deal["ref_code"]}.csv"'},
    )


@app.get("/api/battery/benchmarks")
def battery_benchmarks_get():
    return {"benchmarks": battery_ops.BLACK_MASS_BENCHMARKS, "recycled_content": battery_ops.RECYCLED_CONTENT_SCHEDULE}


@app.get("/api/deals/{deal_id}/batteries")
def deal_batteries_get(deal_id: str, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    return {"lots": battery_ops.list_lots(deal_id), "benchmarks": battery_ops.BLACK_MASS_BENCHMARKS, "recycled_content": battery_ops.RECYCLED_CONTENT_SCHEDULE}


class BatteryLotIn(BaseModel):
    lot_ref: str = "BATT-01"
    chemistry: str = "LCO"
    net_kg: float = Field(gt=0, le=500000)
    facility_tier: str = "R2"
    black_mass_kg: float = Field(default=0.0, ge=0, le=500000)
    soc_pct: float = Field(default=25.0, ge=0, le=100)
    voltage_v: float = Field(default=0.0, ge=0, le=2000)
    temp_c: float = Field(default=25.0, ge=-20, le=200)
    discharge_verified: bool = False
    fire_sep_ok: bool = False
    destination: str = "domestic"
    form10_no: str = ""
    un_code: str = "UN 3480"
    un383_qr_ready: bool = False


@app.post("/api/deals/{deal_id}/batteries")
def deal_batteries_add(deal_id: str, body: BatteryLotIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return battery_ops.add_lot(
            deal_id, body.lot_ref, body.chemistry, body.net_kg, body.facility_tier,
            body.black_mass_kg, body.soc_pct, body.voltage_v, body.temp_c,
            body.discharge_verified, body.fire_sep_ok, body.destination,
            body.form10_no, body.un_code, body.un383_qr_ready,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/assays")
def deal_assays_get(deal_id: str, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    return assay_ops.list_assays(deal_id)


class AssayIn(BaseModel):
    form6_lot_ref: str = "F6-01"
    metal: str = "Cu"
    gross_lot_kg: float = Field(gt=0, le=500000)
    moisture_pct: float = Field(default=0.0, ge=0, le=80)
    provisional_inr: float = Field(default=0.0, ge=0, le=100_000_000)
    final_assay_inr: float = Field(default=0.0, ge=0, le=100_000_000)
    tc_rc_fee_inr: float = Field(default=0.0, ge=0, le=10_000_000)
    umpire_status: str = "none"
    payout_date: str = ""
    rcm_paid_date: str = ""
    assay_settled_date: str = ""
    epr_sold_date: str = ""


@app.post("/api/deals/{deal_id}/assays")
def deal_assays_add(deal_id: str, body: AssayIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return assay_ops.add_assay(
            deal_id, body.form6_lot_ref, body.metal, body.gross_lot_kg, body.moisture_pct,
            body.provisional_inr, body.final_assay_inr, body.tc_rc_fee_inr, body.umpire_status,
            body.payout_date, body.rcm_paid_date, body.assay_settled_date, body.epr_sold_date,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/weighments")
def deal_weighments_get(deal_id: str, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    return assay_ops.list_weighments(deal_id)


class DualWeighmentIn(BaseModel):
    site: str = "Pickup Site"
    site_dispatch_kg: float = Field(gt=0, le=500000)
    plant_receipt_kg: float = Field(ge=0, le=500000)
    seal_no: str = ""
    eway_bill_no: str = ""
    eway_valid_until: str = ""
    notes: str = ""


@app.post("/api/deals/{deal_id}/weighments")
def deal_weighments_add(deal_id: str, body: DualWeighmentIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return assay_ops.add_weighment(
            deal_id, body.site, body.site_dispatch_kg, body.plant_receipt_kg,
            body.seal_no, body.eway_bill_no, body.eway_valid_until, body.notes,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/epr-transfers")
def deal_epr_transfers_get(deal_id: str, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    return audit.list_epr_transfers(deal_id)


class EprTransferIn(BaseModel):
    transfer_ref: str = "EPR-TR-01"
    schedule_code: str = "ITEW_CORE"
    weight_kg: float = Field(gt=0, le=500000)
    buyer_gstin: str = ""
    gst_einvoice_irn: str = ""
    seller_otp_ok: bool = False
    buyer_pubkey_ok: bool = False
    cto_valid_on_date: bool = False
    status: str = "draft"


@app.post("/api/deals/{deal_id}/epr-transfers")
def deal_epr_transfers_add(deal_id: str, body: EprTransferIn, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    try:
        return audit.add_epr_transfer(
            deal_id, body.transfer_ref, body.schedule_code, body.weight_kg, body.buyer_gstin,
            body.gst_einvoice_irn, body.seller_otp_ok, body.buyer_pubkey_ok, body.cto_valid_on_date, body.status,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/deals/{deal_id}/audit/sample-20pct.csv")
def deal_audit_sample_csv(deal_id: str, x_admin_token: str = Header(default="")):
    deal = _require_deal(deal_id, x_admin_token)
    return Response(
        audit.build_audit_sample_csv(deal_id),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="cpcb-audit-20pct-{deal["ref_code"]}.csv"'},
    )


@app.get("/api/deals/{deal_id}/export/brsr-valuechain.json")
def deal_brsr_valuechain_json(deal_id: str, x_admin_token: str = Header(default="")):
    _require_deal(deal_id, x_admin_token)
    return certificates.render_brsr_46kpi_json(deal_id)
