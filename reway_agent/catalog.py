"""Loads the device catalog and price tables (editable JSON, no code changes needed)."""
import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
KG_CATEGORIES = frozenset({"copper_cable", "copper_scrap", "aluminium_scrap"})


@lru_cache(maxsize=1)
def devices() -> dict:
    return json.loads((DATA_DIR / "devices.json").read_text())


@lru_cache(maxsize=1)
def prices() -> dict:
    return json.loads((DATA_DIR / "prices.json").read_text())


def category_ids() -> list[str]:
    return list(devices()["categories"])
