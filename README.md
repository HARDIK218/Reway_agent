# Reway Bid-to-Cert (India B2B ITAD Deal Desk & Compliance Vault)

Reway turns messy multi-site corporate Excel/CSV IT asset tenders into **margin-safe bids** (live India second-hand resale + metal recovery + editable CPCB EPR credits − refurb − wipe − multi-site logistics) and closes won deals with **DPDP Rules 2025 & SEBI BRSR Core QR-verifiable certificates**.

- **Silent Full Live Screen Recording (3:03, Excel + Photo Upload):** [`reway_full_demo_silent.mp4`](./reway_full_demo_silent.mp4)
- **Narrated Portfolio Video (5:23, 1080p):** [`reway_upwork_demo.mp4`](./reway_upwork_demo.mp4)
- **Full Technical & Architecture Guide:** [`HOW_IT_WORKS.md`](./HOW_IT_WORKS.md)

The original photo/chat **Quick Lot Estimate** workflow is preserved as a secondary tab.

## Quick Start

```bash
cp .env.example .env       # set ADMIN_TOKEN (long random string) and GROQ_API_KEY
./run.sh                   # http://localhost:8000  (or: docker compose up --build)
```

Open **http://localhost:8000** and click **Load Sample 120-Asset Tender** (no login needed for the synthetic demo). Connect your `ADMIN_TOKEN` via **Staff Portal** to upload private corporate RFQs, edit CPCB EPR rates, import multi-tab `.xlsx` master rate cards, view leads, or trigger live market refreshes.

## Key Capabilities

1. **Deals & RFQ Desk (`rfq.py`, `deal_engine.py`, `epr.py`, `exports.py`)**
   - Parses messy `.xlsx` / `.csv` asset registers (ServiceNow, Intune, ManageEngine, tally sheets), grouping lines for pricing while preserving serial numbers for DPDP reconciliation.
   - True Deal P&L in **INR**: Resale / Rate-card floor + editable CPCB Schedule-I EPR credits (`epr_rates` SQLite table) − refurb − on-site/off-site/shred wipe − **per-site freight** (Porter NCR / B2B Surface PTL to Rajender Nagar HQ).
   - 3 Bid Tiers (*Aggressive 10%*, *Target 22%*, *Safe 32%*) + 4 downside stress tests.
   - **Allowlisted buyer-safe exports** (`.xlsx` bid sheet + Proposal PDF) never leak margins, internal costs, EPR internals, or source sheet names. Confidential Internal Deal Memo PDF keeps the full waterfall.
2. **Audit Ledger & DPDP/BRSR Closure Pack (`audit.py`, `certificates.py`, `/verify/{cert_id}`)**
   - Serialized asset ledger (`expected → wiped / shredded / missing / extra`), Blancco/BitRaser/generic wipe CSV ingestion, weighbridge slip recording/OCR, and append-only SHA-256 hash-chained audit events.
   - Flags pending data-bearing serials and >±10% weighbridge variance before certification.
   - Issues ReportLab PDFs with **QR codes** linking to the redacted public `/verify/{cert_id}` authenticity page, plus SEBI BRSR Core Scope 3 Cat. 5 CSV.
3. **Actuals & Calibration (`calibration.py`)**
   - Tracks real intake weights, realized resale/scrap proceeds, and actual freight/wipe costs against bid baselines, surfacing >±10% variance calibration suggestions.
4. **Quick Lot Estimate (legacy tab)**
   - Photo detection (`claude` → `vlm` → `owlv2` → `none`), label OCR (`claude` → `vlm` → `tesseract` → `none`), LangGraph conversational intake (`intake_graph.py`), live Indian second-hand market checks (`market.py` + nightly `refresh.py`), 60-item consolidated rate card (`ratecard.py`), CO2e ranges (`co2.py`), and India compliance rules (`compliance.py`).

## Environment Variables

| Variable | Purpose |
|---|---|
| `ADMIN_TOKEN` | Required (`X-Admin-Token`) for private deals, leads, EPR rate edits, `.xlsx` rate card import, price book, and manual market refresh |
| `GROQ_API_KEY` | Enables LangGraph intake chat, Prompt Guard 2, and LLM fallback labelling in `market.py` |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` / `HF_TOKEN` / `REWAY_VLM_URL` | Optional OpenAI-compatible VLM backend for accurate photo detection & label OCR (replaces OWLv2/Tesseract) |
| `ANTHROPIC_API_KEY` | Optional Claude vision/OCR/lookup backend (`REWAY_DETECTOR=claude`) |
| `PORTER_API_KEY` | Optional live Porter Enterprise API quotes inside `logistics.py` |
| `REWAY_ALLOW_ESTIMATE_PRICEBOOK=1` | Opt in to legacy US USD `ESTIMATE` rows in `price_book` (disabled by default so live India market + rate card govern) |

## Tests

```bash
.venv/bin/python -m pytest -q
node --check reway_agent/static/app.js
node --check reway_agent/static/b2b.js
```

## Notes & Calibration

- Default EPR rates in `epr_rates` reflect Rule 15(9) / G.S.R. 164(E) (30%–100% EC band) as **editable benchmarks** — verify current CPCB portal prices and litigation status before binding bids.
- Metal prices in `reway_agent/data/prices.json` use World Bank Pink Sheet `2026M11` for `Au`, `Ag`, `Cu`, `Al`; `Pd`, `Fe`, `Co`, margins, and refurb/wipe/processing costs are uncalibrated defaults.
- Certificates emitted by this prototype carry a non-binding disclaimer; bind authorized signatories and CPCB registration IDs before statutory issuance.
