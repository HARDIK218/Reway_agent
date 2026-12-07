"""Seed the price book with ROUGH ESTIMATES (not Reway sales data).

Figures are approximate US refurbished-market prices (USD, working, used-good grade) from general
market knowledge, not looked up per model. They exist so the tool gives sensible ranges on common
models before real sales exist. Quotes using them carry a warning. Replace with real data via
tools/build_price_book.py; real imports overwrite the same model keys.

Usage: python tools/seed_price_book.py [--apply]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from reway_agent import store
from reway_agent.lookup import book_key

SOURCE = "ESTIMATE (not Reway sales data)"
# category, model, low, median, high
ROWS = [
    ("laptop", "Dell Latitude 5420", 220, 300, 400), ("laptop", "Dell Latitude 7490", 130, 180, 250),
    ("laptop", "Dell Latitude 5400", 150, 210, 290), ("laptop", "Dell XPS 13 9310", 330, 450, 600),
    ("laptop", "HP EliteBook 840 G5", 110, 160, 230), ("laptop", "HP EliteBook 840 G8", 260, 360, 480),
    ("laptop", "HP ProBook 450 G7", 150, 210, 290), ("laptop", "Lenovo ThinkPad T480", 110, 160, 230),
    ("laptop", "Lenovo ThinkPad T14", 240, 330, 440), ("laptop", "Lenovo ThinkPad X1 Carbon Gen 8", 280, 380, 500),
    ("laptop", "MacBook Air M1", 380, 470, 580), ("laptop", "MacBook Air 2017", 150, 210, 290),
    ("laptop", "MacBook Pro 13 2019", 250, 340, 450), ("laptop", "MacBook Pro 14 M1 Pro", 800, 980, 1200),
    ("smartphone", "iPhone 11", 130, 180, 240), ("smartphone", "iPhone 12", 200, 270, 350),
    ("smartphone", "iPhone 13", 290, 370, 470), ("smartphone", "iPhone X", 90, 130, 180),
    ("smartphone", "iPhone 8", 50, 80, 120), ("smartphone", "Samsung Galaxy S10", 90, 130, 180),
    ("smartphone", "Samsung Galaxy S21", 160, 220, 300), ("smartphone", "Samsung Galaxy A52", 90, 130, 180),
    ("smartphone", "Google Pixel 6", 120, 170, 230),
    ("tablet", "iPad 9th Generation", 150, 210, 280), ("tablet", "iPad Air 2", 60, 90, 130),
    ("tablet", "Samsung Galaxy Tab A7", 60, 90, 130),
    ("monitor_lcd", "Dell P2419H", 40, 65, 95), ("monitor_lcd", "Dell U2415", 55, 85, 125),
    ("monitor_lcd", "HP EliteDisplay E243", 35, 55, 85), ("monitor_lcd", "LG 27UL500", 90, 130, 180),
    ("desktop_pc", "Dell OptiPlex 7010", 50, 85, 130), ("desktop_pc", "Dell OptiPlex 3070", 90, 140, 200),
    ("desktop_pc", "HP EliteDesk 800 G3", 80, 125, 180), ("desktop_pc", "Lenovo ThinkCentre M720", 90, 140, 200),
    ("server", "Dell PowerEdge R640", 350, 600, 950), ("server", "Dell PowerEdge R730", 150, 280, 450),
    ("server", "HP ProLiant DL380 Gen9", 130, 250, 400),
    ("network_gear", "Cisco Catalyst 2960-24TT", 25, 45, 75), ("network_gear", "Cisco Catalyst 2960X-24PS", 60, 110, 170),
    ("network_gear", "Ubiquiti UniFi AP AC Pro", 45, 70, 100),
    ("printer", "HP LaserJet Pro M404dn", 60, 100, 150), ("printer", "Brother HL-L2350DW", 40, 65, 95),
]

if __name__ == "__main__":
    for cat, model, lo, med, hi in ROWS:
        if "--apply" in sys.argv:
            store.put_price_book(cat, book_key(model), model, lo, med, hi, 1, SOURCE)
    print(f"{len(ROWS)} estimates", "written" if "--apply" in sys.argv else "(dry run; add --apply)")
