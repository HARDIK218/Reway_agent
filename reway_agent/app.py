"""Reway instant-quote API. Run:  uvicorn reway_agent.app:app --reload"""
from contextlib import asynccontextmanager
import hmac
import uuid
import io
import os
import asyncio
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import store
from .lookup import generic_cached, get_provider, lookup_cached
from .ocr import get_reader
from .catalog import devices
from .compliance import REGIONS
from .detectors import get_detector
from .agent import missing_info, run_agent
from . import logistics, pricebook, ratecard
from . import intake_graph as G
from .engine import build_quote
from .llm import get_llm
from .report import render_pdf
from .schemas import InventoryItem, LabelInfo, LeadIn, Quote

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


@app.get("/api/health")
def health():
    return {"ok": True, "detector": detector().name, "lookup": lookup_provider().name, "ocr": label_reader().name, "assistant": "langgraph/" + chat_llm().name, "region": "IN"}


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
            q.warnings.append("The assistant is unavailable, so your description was not applied. Please use the questions below.")
    store.save_quote(q)
    return q


class InventoryUpdate(BaseModel):
    items: list[InventoryItem]
    region: str = "IN"


async def reprice(old: Quote, items: list[InventoryItem], region: str) -> Quote:
    """Look up each model (cached) and rebuild the quote. Shared by the form and the chat assistant."""
    async def find(it: InventoryItem):
        if it.category not in devices()["categories"]:
            return None
        try:
            if it.model.strip():                       # exact model: its own second-hand market
                return await run_in_threadpool(lookup_cached, lookup_provider(), it.model, it.category)
            if it.condition == "working":              # no model: the market for this type of device
                return await run_in_threadpool(generic_cached, lookup_provider(), it.category)
            return None
        except Exception as e:
            print("lookup error:", repr(e))
            return None

    specs = await asyncio.gather(*(find(it) for it in items))
    q = build_quote(items, detector=old.detector.split("+")[0] + "+edited", region=_region(region),
                    quote_id=old.id, created=old.created, specs=list(specs))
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
    if any(it.model.strip() for it in body.items):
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
        raise HTTPException(503, "The assistant is unavailable right now. Please use the form below.")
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
        raise HTTPException(503, "The assistant is unavailable right now. Please use the form below.")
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
def create_lead(lead: LeadIn):
    q = store.get_quote(lead.quote_id)
    if not q:
        raise HTTPException(404, "Quote not found.")
    return {"ok": True, "lead_id": store.save_lead(lead, q)}


@app.get("/api/leads")
def leads(x_admin_token: str = Header(default="")):
    token = os.getenv("ADMIN_TOKEN", "")
    if not token or token == "change-me" or not hmac.compare_digest(x_admin_token, token):
        raise HTTPException(403, "Forbidden.")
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
