"""SQLite persistence for quotes and leads. Photos are never stored."""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .schemas import LeadIn, Quote

DB_PATH = Path(os.getenv("REWAY_DB", Path(__file__).parent.parent / "reway.db"))


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15.0)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=10000")
    c.execute("CREATE TABLE IF NOT EXISTS quotes (id TEXT PRIMARY KEY, created TEXT, body TEXT)")
    c.execute("""CREATE TABLE IF NOT EXISTS leads (id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, quote_id TEXT,
                 name TEXT, email TEXT, company TEXT, phone TEXT, notes TEXT, total_low REAL, total_high REAL,
                 pickup_location TEXT DEFAULT '', distance_km REAL, logistics_vehicle TEXT DEFAULT '',
                 logistics_low REAL, logistics_high REAL)""")
    cols = {r[1] for r in c.execute("PRAGMA table_info(leads)").fetchall()}
    for col, spec in (("pickup_location", "TEXT DEFAULT ''"), ("distance_km", "REAL"),
                      ("logistics_vehicle", "TEXT DEFAULT ''"), ("logistics_low", "REAL"), ("logistics_high", "REAL"),
                      ("currency", "TEXT DEFAULT 'USD'"), ("total_low_inr", "REAL"), ("total_high_inr", "REAL")):
        if col not in cols:
            c.execute(f"ALTER TABLE leads ADD COLUMN {col} {spec}")
    return c


def save_quote(q: Quote) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO quotes VALUES (?,?,?)", (q.id, q.created, q.model_dump_json()))


def get_quote(quote_id: str) -> Quote | None:
    with _conn() as c:
        row = c.execute("SELECT body FROM quotes WHERE id=?", (quote_id,)).fetchone()
    return Quote(**json.loads(row["body"])) if row else None


def save_lead(lead: LeadIn, q: Quote) -> int:
    with _conn() as c:
        low_inr = round(q.total_low_usd * q.fx_rate, 2)
        high_inr = round(q.total_high_usd * q.fx_rate, 2)
        cur = c.execute(
            "INSERT INTO leads (created, quote_id, name, email, company, phone, notes, total_low, total_high, "
            "pickup_location, distance_km, logistics_vehicle, logistics_low, logistics_high, currency, total_low_inr, total_high_inr) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), lead.quote_id, lead.name, lead.email,
             lead.company, lead.phone, lead.notes, q.total_low_usd, q.total_high_usd,
             lead.pickup_location, lead.distance_km, lead.logistics_vehicle, lead.logistics_low_inr, lead.logistics_high_inr,
             q.currency, low_inr, high_inr))
        return cur.lastrowid


def list_leads() -> list[dict]:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM leads ORDER BY id DESC")]


def _model_cache_conn() -> sqlite3.Connection:
    c = _conn()
    c.execute("CREATE TABLE IF NOT EXISTS model_cache (key TEXT PRIMARY KEY, fetched_at TEXT, body TEXT)")
    return c


def get_model_cache(key: str, max_age_days: int):
    from .schemas import ModelSpecs
    with _model_cache_conn() as c:
        row = c.execute("SELECT fetched_at, body FROM model_cache WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    age = datetime.now(timezone.utc) - datetime.fromisoformat(row["fetched_at"])
    return ModelSpecs(**json.loads(row["body"])) if age.days <= max_age_days else None


def put_model_cache(key: str, specs) -> None:
    with _model_cache_conn() as c:
        c.execute("INSERT OR REPLACE INTO model_cache VALUES (?,?,?)", (key, specs.fetched_at or datetime.now(timezone.utc).isoformat(timespec="seconds"), specs.model_dump_json()))


def _book_conn() -> sqlite3.Connection:
    c = _conn()
    c.execute("""CREATE TABLE IF NOT EXISTS price_book (category TEXT, model_key TEXT, model TEXT, low REAL, median REAL, high REAL,
                 n INTEGER, source TEXT, updated TEXT, PRIMARY KEY (category, model_key))""")
    return c


def put_price_book(category: str, model_key: str, model: str, low: float, median: float, high: float, n: int, source: str) -> None:
    with _book_conn() as c:
        c.execute("INSERT OR REPLACE INTO price_book VALUES (?,?,?,?,?,?,?,?,?)",
                  (category, model_key, model, low, median, high, n, source, datetime.now(timezone.utc).isoformat(timespec="seconds")))


def price_book_rows(category: str) -> list[dict]:
    with _book_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM price_book WHERE category=?", (category,))]


def all_price_book() -> list[dict]:
    with _book_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM price_book ORDER BY category, model")]


def delete_price_book(category: str, model_key: str) -> int:
    with _book_conn() as c:
        return c.execute("DELETE FROM price_book WHERE category=? AND model_key=?", (category, model_key)).rowcount


def _requests_conn() -> sqlite3.Connection:
    c = _conn()
    c.execute("CREATE TABLE IF NOT EXISTS model_requests (category TEXT, query TEXT, last_requested TEXT, n INTEGER, "
              "PRIMARY KEY (category, query))")
    return c


def note_model_request(category: str, query: str) -> None:
    """Remember which models clients ask about, so the nightly market refresh keeps those prices fresh."""
    with _requests_conn() as c:
        c.execute("INSERT INTO model_requests VALUES (?,?,?,1) ON CONFLICT(category, query) DO UPDATE SET "
                  "last_requested=excluded.last_requested, n=n+1",
                  (category, query.strip()[:120], datetime.now(timezone.utc).isoformat(timespec="seconds")))


def recent_model_requests(days: int = 30, limit: int = 30) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    with _requests_conn() as c:
        rows = c.execute("SELECT category, query, n FROM model_requests WHERE last_requested >= ? ORDER BY n DESC, last_requested DESC "
                         "LIMIT ?", (since, limit)).fetchall()
    return [dict(r) for r in rows]
