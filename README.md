# Reway Instant Quote (prototype)

Upload photos of old IT equipment, then get a detected inventory, value range, CO2e estimate, compliance preview and a PDF report. A lead form sends the sales team a qualified inventory.

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env            # set REWAY_DETECTOR / ANTHROPIC_API_KEY / ADMIN_TOKEN
.venv/bin/uvicorn reway_agent.app:app --reload
.venv/bin/python -m pytest -q
```

Open http://localhost:8000.

## Running without any paid API (open-source stack)

| Job | Open-source piece | Notes |
|---|---|---|
| Photo -> inventory | OWLv2 zero-shot (`pip install torch transformers`) | Counts boxes; cannot judge condition (the client answers that) |
| Label photo -> model | Tesseract (`brew install tesseract`, `pip install pytesseract`) | Works on clean labels; always shown to the user to confirm |
| Model -> weight, year | `ddgs` web search snippets (`REWAY_LOOKUP=open`) | Unofficial search scraping: can return nothing on a given try |
| Model -> refurbished price | **Reway price book** (see below) | Search snippets rarely hold prices, so prices come only from Reway's own data. No entry means generic estimates |

## Chat assistant (open-source model on Hugging Face)

Customers can type what they know instead of filling the form. `agent.py` asks an open-source chat model (default `Qwen/Qwen2.5-7B-Instruct`
through Hugging Face Inference Providers, `llm.py`) to emit JSON edits (`update_item` / `add_item` / `remove_item`), validated by pydantic;
`engine.py` then re-prices. The model never sees prices or margins. Needs `HF_TOKEN` in `.env`; without it `/api/quote/{id}/chat` returns 503
and the form still works. Model is swappable with `REWAY_LLM_MODEL`.

## How a quote is priced (v2)

1. Vision draft inventory, then the client answers per item: **powers on?**, **model** (typed or from a label photo via `/api/ocr`), **age**.
2. For each model, `lookup.py` asks Claude (web search tool) for specs and refurbished-market prices. Output is range-checked and cached in SQLite (30 days). `REWAY_LOOKUP=claude_web|stub`.
3. `engine.py` (plain code, no LLM): working + refurb price -> resale path; otherwise material path from the Pink Sheet metal prices. Offer = net x (1 - 30% margin), where net is after refurb/processing/wipe/hazard costs. Negative net is shown as a handling fee.
4. `python -I tools/update_prices.py datasets/raw/pink_sheet/CMO-Historical-Data-Monthly.xlsx` refreshes metal prices. Values marked PLACEHOLDER in `prices.json` (refurb cost %, refiner payable share, Pd/Co/Fe prices, seed composition) need Reway's real numbers.

## Rate card (Reway's price sheet)

`reway_agent/data/rate_card.json` holds flat per-piece / per-kg prices from Reway's sheet (`tools/import_rate_card.py <csv|sheet link> --currency INR --apply`). `ratecard.py` maps device categories to rows (variants like AC tonnage come from the customer's text; assumed mappings are flagged on the quote). The card is a payout: no margin is applied. The price book below only overrides it for working devices with a matched model. Display currency is `display_currency` in `prices.json`, converted at the live Frankfurter rate (`fx.py`, fallback constants if offline).

## Price book (Reway's own resale prices)

Working devices are priced from `price_book`, built from Reway's real sales. Open/scraped data was tried and rejected (search snippets rarely hold prices; the Kaggle eBay phone set is too noisy and lumps models).

```bash
# CSV columns: category,model,price[,date][,condition]   (template: tools/sales_template.csv)
.venv/bin/python tools/build_price_book.py sales.csv                       # dry run: shows entries, skipped models, bad rows
.venv/bin/python tools/build_price_book.py sales.csv --apply --source "Reway sales 2026"
```

Aggregation: working units sold in the last 365 days, outliers trimmed (1.5xIQR, when n>=5), models with fewer than 3 sales skipped, P20/median/P80 stored.
The same flow is available over the API behind `X-Admin-Token` (`ADMIN_TOKEN`, set a real one): `GET/PUT/DELETE /api/admin/price-book`, `POST /api/admin/price-book/import` (`apply=false` previews).
Safeguards in `engine.py`: fewer than 5 sales widens the range by 15%; prices older than 180 days add a quote warning. No match means generic seed estimates.

## Detector backends (`REWAY_DETECTOR`)

| Name | Needs | Notes |
|---|---|---|
| `mock` | nothing | Deterministic fake output for demos and tests |
| `claude` | `ANTHROPIC_API_KEY` | Vision with structured output |
| `owlv2` | `torch`, `transformers` | Open-source zero-shot detector; counts boxes; condition always `unknown`. **Not yet tested here** |

Default: `claude` if an API key is set, else `owlv2` if torch+transformers are installed, else **no detector** (the API returns 503 and the user adds items manually). `mock` only runs when `REWAY_DETECTOR=mock` is set explicitly, so fake inventories can never reach a client.

## Calibrating the numbers

All values are **seed estimates** in `reway_agent/data/devices.json` (mass, metal content, resale ranges, embodied CO2) and `prices.json` (metal prices, recovery rates, margins). Replace them with World Bank Pink Sheet prices and Reway's own intake and sales history before quoting customers.

## Layout

- `detectors/`: pluggable photo to inventory backends
- `engine.py`: per-item routing (resell / recycle / hazard), value range, CO2 and metals
- `compliance.py`, `report.py`: certificate preview and PDF
- `app.py`, `store.py`, `static/index.html`: API, SQLite (quotes and leads; photos are never stored) and UI

## Next steps

1. Run the `claude` backend on real Reway dock photos and measure count and condition accuracy.
2. Log every user correction (`PUT /inventory`) as labeled data. Auto-label with Grounding DINO and SAM, then fine-tune RT-DETR.
3. Replace the resale placeholders with Reway's sales history.
4. Add pallet and bulk handling, then a client dashboard.
