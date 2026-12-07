"""Nightly second-hand market refresh, so clients get cached market prices instead of waiting 1-2 minutes.

Refreshes every device type in market.GENERIC, then the models clients asked about in the last 30 days (most asked first).
Runs one product at a time with a pause between them: polite to the websites and inside Groq's free-tier limits.
Started by the app (REWAY_MARKET_REFRESH=off disables it), from the admin endpoint, or `python tools/refresh_market.py`.
"""
import os
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import market, store
from .lookup import generic_cached, lookup_cached

TZ = ZoneInfo(os.getenv("REWAY_TZ", "Asia/Kolkata"))
HOUR = int(os.getenv("REWAY_MARKET_REFRESH_HOUR", "2"))      # 02:00 local: quiet hours for the sites and for clients
PAUSE_S = float(os.getenv("REWAY_MARKET_REFRESH_PAUSE", "20"))

status: dict = {"running": False, "last_started": "", "last_finished": "", "last_result": None, "next_run": ""}
_lock = threading.Lock()


def run_once(provider, categories: list[str] | None = None, models: int = 30, pause_s: float = PAUSE_S, sleep=time.sleep) -> dict:
    """Refresh device-type markets and recently requested models. Returns a summary; never raises for one bad product."""
    if not _lock.acquire(blocking=False):
        return {"skipped": "a refresh is already running"}
    try:
        status.update(running=True, last_started=datetime.now(TZ).isoformat(timespec="seconds"))
        out = {"types": {}, "models": {}, "errors": []}
        todo = [("type", c, c) for c in (categories or list(market.GENERIC))]
        todo += [("model", r["category"], r["query"]) for r in store.recent_model_requests(limit=models)] if models else []
        for k, (kind, cat, q) in enumerate(todo):
            try:
                sp = generic_cached(provider, cat, refresh=True) if kind == "type" else \
                    lookup_cached(provider, q, cat, refresh=True, record=False)
                n = sp.market.get("n", 0) if sp else 0
                usable = bool(sp and sp.market.get("usable"))
                out["types" if kind == "type" else "models"][q] = {"listings": n, "usable": usable}
            except Exception as e:                       # one site or model failing must not stop the run
                out["errors"].append(f"{q}: {repr(e)[:120]}")
            if k < len(todo) - 1:
                sleep(pause_s)
        out["usable_types"] = sum(v["usable"] for v in out["types"].values())
        out["usable_models"] = sum(v["usable"] for v in out["models"].values())
        status.update(last_result=out)
        return out
    finally:
        status.update(running=False, last_finished=datetime.now(TZ).isoformat(timespec="seconds"))
        _lock.release()


def next_run(now: datetime | None = None) -> datetime:
    now = now or datetime.now(TZ)
    t = now.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def start_scheduler(get_provider) -> threading.Thread | None:
    """Background thread: sleep until the next HOUR:00 local time, refresh, repeat."""
    if os.getenv("REWAY_MARKET_REFRESH", "on").lower() == "off":
        return None

    def loop():
        while True:
            t = next_run()
            status["next_run"] = t.isoformat(timespec="seconds")
            time.sleep(max(1.0, (t - datetime.now(TZ)).total_seconds()))
            try:
                res = run_once(get_provider())
                print("market refresh:", {k: v for k, v in res.items() if k in ("usable_types", "usable_models", "errors")})
            except Exception as e:
                print("market refresh failed:", repr(e)[:200])

    th = threading.Thread(target=loop, name="market-refresh", daemon=True)
    th.start()
    return th
