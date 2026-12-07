"""Exchange rates (units of currency per 1 USD). Live from the free Frankfurter API (ECB data), cached, with a safe fallback."""
import os
import time

import httpx

FALLBACK = {"USD": 1.0, "INR": 88.0, "EUR": 0.86, "GBP": 0.75, "AED": 3.6725}   # used only if the live fetch fails
SYMBOL = {"USD": "$", "INR": "₹", "EUR": "€", "GBP": "£", "AED": "AED "}
TTL = 6 * 3600
_cache: dict[str, tuple[float, float]] = {}


def rate(code: str) -> float:
    code = code.upper()
    if code == "USD":
        return 1.0
    hit = _cache.get(code)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    if not os.getenv("REWAY_FX_OFFLINE"):
        try:
            r = httpx.get("https://api.frankfurter.dev/v1/latest", params={"base": "USD", "symbols": code}, timeout=3.0)
            v = float(r.json()["rates"][code])
            if 0 < v < 100000:
                _cache[code] = (time.time(), v)
                return v
        except Exception as e:
            print("fx fetch failed, using fallback:", repr(e))
    return hit[1] if hit else FALLBACK.get(code, 1.0)


def symbol(code: str) -> str:
    return SYMBOL.get(code.upper(), code.upper() + " ")
