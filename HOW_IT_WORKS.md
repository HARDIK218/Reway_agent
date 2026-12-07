# Reway Instant Quote: how it works (end to end)

**One line:** a client uploads photos of old IT equipment and gets, in about a minute, an itemised offer range, a CO2 saving, a compliance preview and a PDF. Reway's team then gets a qualified lead.

## What the client sees (6 steps)
1. **Upload photos** of the equipment (up to 12, 10 MB each). Photos are analysed and never stored.
2. **Draft inventory.** An open-source vision model (OWLv2) finds and counts devices: laptops, phones, monitors, servers and so on. It cannot judge condition, so it never guesses it.
3. **A few quick questions per item.** *Does it power on?* (yes / no / not sure), *model* (type it, or photograph the label and OCR reads it), *roughly how old?* Or the client simply types it in plain words in the chat box ("the 3 laptops are Latitude 5420s, all working") and an open-source LLM fills the form.
4. **Look-up of the model.** Weight and year come from a web search; a working model found in Reway's price book gets its resale price.
5. **Price calculation.** Plain code, no AI, so it is explainable and repeatable:
   - **Reway rate card (your price sheet)** is the base: a flat price per piece (laptop, AC, UPS...) or per kg (LCD monitor, e-waste). It is Reway's payout, so no extra margin is taken. Sizes and types (AC tonnage, front/top load) are read from the customer's words; if missing, the lowest rate is used and the quote says so.
   - **Working device with a price-book match:** resale price, minus refurbishing and data wiping, minus the 30% margin, if that beats the rate card.
   - **Devices with no rate-card row** (e.g. circuit boards, Bluetooth devices): value of recoverable metals at live World Bank prices, minus processing and hazard handling.
   - Amounts are shown in **INR** at the live USD/INR rate (Frankfurter, ECB data).
6. **Result and lead.** The client sees offer range, CO2e avoided, compliance preview (certificate of recycling / data destruction), and downloads a PDF. They can leave contact details, which creates a lead for Reway sales.

## Why clients can trust it
- The AI only **reads** (photos, labels, text). It never sets a price and never sees Reway's margin.
- Every AI output is validated and range-checked; customers confirm anything it read.
- Prices come from Reway's data; metals from World Bank public data.
- Every quote states: **the final offer is confirmed by physical inspection at intake.** This covers dishonest or mistaken condition answers.

## What Reway staff do
- **Leads:** `GET /api/leads` with header `X-Admin-Token`.
- **Rate card:** update `tools/import_rate_card.py <csv or Google Sheet link> --apply` or `POST /api/admin/rate-card/import`.
- **Price book:** upload sales history (`tools/build_price_book.py sales.csv --apply`) or use `/api/admin/price-book`. The more real sales, the sharper the offers.
- **Business numbers** (margin, refurb cost, processing cost, metal recovery) live in `reway_agent/data/prices.json`.

## Honest status (tell the client up front)
- Rate card currency is assumed INR and treated as Reway's payout (no further margin): confirm both.
- Prices in the price book are **rough estimates until Reway loads its own sales data.**
- Detector is zero-shot: good on laptops, phones, monitors; weaker on servers and desktops (it flags "please confirm count").
- Metal composition and recovery rates are placeholders pending Reway's real intake data.
- Chat assistant runs on a free LLM tier and can be rate limited; the form always works without it.

## Run it
```bash
cp .env.example .env     # set ADMIN_TOKEN (long random) and GROQ_API_KEY
./run.sh                 # http://localhost:8000   (or: docker compose up --build)
```

## v3: agentic intake, sourced CO2, item-specific compliance

**Intake agent (LangGraph, `reway_agent/intake_graph.py`)**
guard -> extract -> verify -> variants -> readback -> confirm (waits for the client) -> ask.
- guard: code rules + Meta's open Llama Prompt Guard 2 block injection attempts before any model runs.
- extract / verify: open-weight models on Groq (gpt-oss-120b, falling back to qwen3 / gpt-oss-20b on rate limits). Verify re-reads the message and fixes misses (splits, removals, counts).
- confirm: chat edits are shown as "Here is what I understood" and applied only when the client clicks Yes. Conversation state is saved in SQLite.
- Measured on 30 realistic cases (`tools/eval_intake.py`): old single-pass agent 19/30 (5 of the misses were rate-limit errors), graph 28/30, median ~9 s per turn.

**CO2 (`reway_agent/co2.py`, `data/co2_factors.json`)**: a low-high range with a breakdown: reuse (manufacturing footprint avoided), metals (Al, steel, Cu, Au savings vs primary), refrigerant recovered from ACs/fridges (IPCC AR5 GWP). Every factor has a source; unsourced ones are marked ESTIMATE.

**Compliance (`reway_agent/compliance.py`)**: for India, the rules triggered by the items in the quote (E-Waste Rules 2022, Battery Waste Management Rules 2022, DPDP Act 2023, refrigerant recovery, CRT glass), each marked "source checked" or "confirm with counsel", with the evidence Reway provides.

**KPIs shown to the client**: offer range (INR), CO2e avoided range, kg diverted from landfill, % of units reused, devices needing data wipe, hazardous units, compliance rules triggered.

## Reway master rate list (2026-12-05)
Every tab of the Google Sheet (Scrap Uncle, PWL, 6R, Sheet7, Karo Sambhav, EWRH, Anubhav-EWaste, Compiled; Adatte is blank)
is merged into ONE list: 60 items, each at the best price any tab offers (per-kg vs per-piece compared by typical weight).
`data/rate_card.json` stores one price per item (plus which tab it came from, for staff only; clients never see other
recyclers' names). Side-by-side comparison is not kept. 23 device categories were added so every sheet item can be quoted
(telephones, cartridges, hard disks, RAM, chargers, copper/aluminium scrap, tube lights, water dispensers...).
Bluetooth devices have no price in any tab, so they still use the generic estimate.
The rate is the floor: a unit marked working is offered its resale value when higher (exact-model market price, or the
generic estimate scaled by age), so "Powers on? = Yes" and a younger age raise the offer; not working / not sure = the rate.
Re-import after editing the sheet: `python tools/import_rate_card.py <sheet link> --apply`.
Staff view: `datasets/reway_master_rate_list.csv`.

## Live second-hand market check (2026-12-05)
For a working unit the agent researches the Indian second-hand market (`reway_agent/market.py`):
1. 3 web searches (4 for a device type without a model): "second hand", "refurbished", "used ... for sale".
2. Reads up to 8 listing pages (max 2 per site), only where the site's robots.txt allows it. OLX blocks automated
   requests, so it is skipped.
3. Takes each shop's own structured product data (schema.org JSON-LD: name, price, condition). Code checks the name is
   this exact model ("Latitude 5420", not "5430" or "11 Pro"), drops new-condition offers, and keeps used/refurbished.
   Pages without structured data: prices in the text are labelled by an open LLM (used / refurb / new / EMI / accessory),
   then the same code checks apply (struck-through MRPs, EMI amounts and estimator figures are removed in code).
4. Statistics in code: at most 3 listings per site, outliers removed (3x IQR), then 10th/25th/50th/75th/90th percentiles.
   At least 3 listings are needed to use it; fewer are shown as "too few to use".
Pricing: exact model -> middle half of its listings; no model -> the device type's market, with age choosing the part
(under 3 yrs: median to 90th percentile; 3-6: middle half; over 6: 10th-25th). That sale price, minus refurbishing cost
and Reway's margin (data/prices.json), is the offer, never below Reway's rate list. Not working / not sure -> the rate.
Every listing used is shown with its link in the quote and the PDF. Results are cached for 7 days (first check ~1-2 min).
