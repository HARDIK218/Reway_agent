"""Import Reway's rate card from a Google Sheets link (shared as 'anyone with the link'), an .xlsx workbook, or a single CSV.

Usage: python tools/import_rate_card.py <sheet-url | file.xlsx | file.csv> [--currency INR] [--apply]
A sheet link or .xlsx reads EVERY tab: each tab is one price source, rows are mapped to items (ratecard.ROW_MAP),
and the quote pays the highest rate across tabs. A CSV is one source. Dry run by default.
"""
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from reway_agent import ratecard


def read(src: str) -> str:
    m = re.search(r"/spreadsheets/d/([\w-]+)", src)
    if m:
        src = f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv"
    if src.startswith("http"):
        return urllib.request.urlopen(src, timeout=20).read().decode("utf-8-sig")
    return Path(src).read_text(encoding="utf-8-sig")


def read_workbook(src: str) -> bytes:
    m = re.search(r"/spreadsheets/d/([\w-]+)", src)
    if m:
        return urllib.request.urlopen(f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=xlsx", timeout=30).read()
    return Path(src).read_bytes()


def workbook(src: str, cur: str, apply: bool) -> None:
    raw = read_workbook(src)
    items, other, problems = ratecard.parse_workbook(raw)
    for i in items:
        print(f"  {i['name']:<24} " + "; ".join(f"{q['source']} {q['price']:,.2f}/{q['unit']}" for q in i["quotes"]))
    print(f"  {len(other)} rows with no device category kept under 'other':", ", ".join(sorted({o['row'] for o in other})))
    for p in problems:
        print("  SKIPPED:", p)
    if apply:
        Path(__file__).with_name("rate_card_source.xlsx").write_bytes(raw)
        ratecard.save_consolidated(items, other, cur, "Google Sheet (all tabs)" if src.startswith("http") else src)
        print(f"{len(items)} items from {len({q['source'] for i in items for q in i['quotes']})} tabs saved ({cur}).")
    else:
        print(f"{len(items)} items (dry run; add --apply)")


if __name__ == "__main__":
    if "/spreadsheets/d/" in sys.argv[1] or sys.argv[1].endswith(".xlsx"):
        cur = sys.argv[sys.argv.index("--currency") + 1] if "--currency" in sys.argv else "INR"
        workbook(sys.argv[1], cur, "--apply" in sys.argv)
        sys.exit()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cur = sys.argv[sys.argv.index("--currency") + 1] if "--currency" in sys.argv else "INR"
    args = [a for a in args if a != cur]
    items, problems = ratecard.parse_sheet(read(args[0]))
    for i in items:
        print(f"  {i['name']:<40} {cur} {i['price']:>9,.2f} / {i['unit']}")
    for p in problems:
        print("  SKIPPED:", p)
    if "--apply" in sys.argv:
        ratecard.save(items, cur, args[0] if not args[0].startswith("http") else "Google Sheet")
        print(f"{len(items)} items saved ({cur}).")
    else:
        print(f"{len(items)} items (dry run; add --apply)")
