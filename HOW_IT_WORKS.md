# How Reway Bid-to-Cert Works — Complete Architecture & Technical Guide

> **Watch the videos:**
> - **Silent full live screen recording (3:03, Excel preview + upload + photo preview + upload):** [`reway_full_demo_silent.mp4`](./reway_full_demo_silent.mp4) (`1440×810`, H.264, 19.2 MB)
> - **Narrated walkthrough (5:23):** [`reway_upwork_demo.mp4`](./reway_upwork_demo.mp4) (`1920×1080`, H.264/AAC, 50.5 MB)

Reway **Bid-to-Cert** is a full-stack B2B **ITAD (IT Asset Disposition) & E-Waste Operations Platform** built for the Indian market (`INR`). It takes messy multi-site corporate Excel/CSV asset registers from initial RFQ intake all the way through **margin-safe pricing, India GST & EPR compliance, serialized data-wipe reconciliation, smelter assay true-ups, and QR-verifiable DPDP/BRSR certificates** — plus a walk-in **Quick Lot Estimate** tool with photo detection, OCR, live resale lookup, CO2e impact estimation, and pickup logistics calculation.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph UI["Frontend — Single-Page B2B Workspace (reway_agent/static/)"]
        OV["Overview Snapshot\n(KPIs, Economics Bridge, EPR Table 3)"]
        DK["Deals Workbench\n(Excel RFQ, 3 Tiers, GST, Sliders, Lines)"]
        AU["Compliance Vault\n(Wipes, Weighbridge, EPR Gate, Batteries)"]
        AC["Actuals & Variance\n(Bid vs Actual, Smelter Assays, CCC)"]
        QQ["Quick Quote\n(Photos / Text, Market Proof, Freight)"]
        VP["Public QR Portal\n(/verify/{cert_id} — redacted)"]
    end

    subgraph API["Backend — FastAPI (reway_agent/app.py)"]
        AUTH["X-Admin-Token Gate\n(Demo open · Private protected)"]
        B2B["Bid-to-Cert Core\n(rfq · deal_engine · epr · gst_ops\naudit · battery_ops · assay_ops\ncertificates · calibration · exports)"]
        EST["Quick Quote Pipeline\n(detectors · ocr · intake_graph\nagent · market · lookup · ratecard\nengine · co2 · compliance · logistics)"]
    end

    subgraph DATA["Storage & External Feeds"]
        DB[("SQLite (reway.db)\n19 tables + hash-chained audit_events")]
        WEB["Live Indian Resale Feeds\n(OpenLookup + JSON-LD + nightly refresh)"]
        GEO["Logistics & Geocoding\n(Porter NCR / Surface PTL / OSRM / Nominatim)"]
        LLM["Optional AI Backends\n(Groq LangGraph + Prompt Guard 2\nVLM / Claude / OWLv2 / Tesseract)"]
    end

    UI --> API
    B2B --> DB
    EST --> DB
    B2B --> WEB
    EST --> WEB
    B2B --> GEO
    EST --> GEO
    EST --> LLM
    VP --> B2B
```

**Core design principles:**
- **Deterministic pricing & hard guardrails:** LLMs are never shown prices, margins, or costs and cannot alter them. Every financial figure, tax rule, compliance gate, and hash digest is computed deterministically in Python and validated with Pydantic.
- **Buyer-safe data isolation:** Allowlisted exports (`buyer.xlsx`, `proposal.pdf`, `brsr-valuechain.json`, `/api/verify/{cert_id}`) strictly strip internal margins, refurbishment costs, raw IRN digits, serial numbers (on public verification), competitor references, and source sheet names.
- **Zero-bloat frontend:** Plain HTML, CSS, and vanilla JavaScript (`app.js`, `b2b.js`) using a safe DOM builder (`el()` + `textContent`, zero `innerHTML` with API data), with contextual **How this page works** guides on every screen.
- **SQLite portability:** 19 tables in a single local database (`REWAY_DB`), zero external queue or broker required.

---

## 2. End-to-End Workflows

### A. Corporate Tender Desk (`Deals` — Excel/CSV → Margin-Safe Bid)

1. **Multi-sheet RFQ Parsing ([`rfq.py`](./reway_agent/rfq.py))**
   - Accepts `.xlsx`, `.xlsm`, or `.csv` uploads from ServiceNow, Intune, ManageEngine, or manual spreadsheets.
   - Scores worksheets across the top rows so it picks the real asset register over longer `Instructions` or cover tabs.
   - Separates `weight_kg` from `qty` (`parse_weight_kg()`), strips summary/TOTAL rows, normalizes headers via alias mapping, splits simple bundles (e.g., `"5 Dell Lat 5420 & 5 monitors"`), and extracts serial numbers (`serial_no`, `drive_serial`, `asset_tag`) into the asset ledger.
   - Classifies 46 device categories (including laptops like *Yoga*, *ZenBook*, *VivoBook*, *Spectre*, *Envy*, *Legion*, *ROG*, *ZBook*, *Precision*, *Chromebook*; desktops like *iMac*, *Mac Mini*, *ThinkStation*, *NUC*; appliances, batteries, servers, peripherals, and per-kg scrap).
   - Quarantines unrecognizable descriptions as `review_required` (`₹0`, `0 kg`) instead of misclassifying them into another category, and flags BIOS/MDM/Activation locks and missing age/model/condition fields.

2. **Live Indian Resale Lookup ([`deal_engine.py`](./reway_agent/deal_engine.py), [`market.py`](./reway_agent/market.py), [`lookup.py`](./reway_agent/lookup.py))**
   - Cleans spec noise (`i7`, `16GB RAM`, `Grade A`, etc.) via `clean_lookup_query()` and skips variant-only descriptors (`"1.5 ton"`, `"100 AH"`, `"front load"`).
   - On upload and explicit **Refresh live prices** (and on working-line edits), `warm_market_cache()` runs concurrent Indian used-market lookups bounded by a strict `as_completed(..., timeout=total_budget)` budget so slow sites never hang requests.
   - Caches exact-model and category IQR price statistics in `model_cache` (with a nightly background refresher in [`refresh.py`](./reway_agent/refresh.py)).

3. **Line-Level & Deal-Level P&L Engine ([`deal_engine.py`](./reway_agent/deal_engine.py), [`epr.py`](./reway_agent/epr.py), [`logistics.py`](./reway_agent/logistics.py))**
   - For every line item:
     ```text
     gross_recovery = working resale (live India market / refurb listing / seed)
                      OR master rate-card / scrap floor (damaged / unknown / old)
     epr_credit     = total_kg × (1 - pkg_weight_pct/100) × active CPCB EPR ₹/kg
     direct_costs   = refurb_cost + wipe_cost (offsite/onsite/shred/none)
                      + hazard_handling + site_freight_allocation
     max_break_even = gross_recovery + epr_credit - direct_costs
     bid(tier)      = max_break_even × (1 - margin_pct)
     ```
   - **Three bid tiers:** `Aggressive` (`10%` margin), `Target` (`22%` margin), `Safe` (`32%` margin), updating total ₹ offer, projected profit, and stacked cost-profit bars instantly.
   - **Server part-out mode:** `server_mode="partout"` applies a `+28%` remarketing uplift (`SERVER_PARTOUT_UPLIFT = 1.28`) to working servers relative to `"whole"` units to reflect late-2026 DRAM/component pricing.
   - **Packaging weight exclusion:** `pkg_weight_pct` (`0–70%`, API) excludes boxed packaging weight from EPR credit weight.
   - **MDM / cloud enrollment lock haircut:** `mdm_status` (`enrolled_abm`, `android_ent`, `autopilot`, `bitlocker_escrow`) applies a progressive haircut (`25% + 1.5%/day`), dropping to scrap floor at `≥30 days` locked.
   - **Multi-site freight anchored at Rajender Nagar HQ (New Delhi, `110060`):**
     - `≤ 65 km` (Delhi NCR): Porter intracity 2W/3W/Eeco/mini-truck slabs by total lot kg (optional live `PORTER_API_KEY` hook).
     - `> 65 km` (intercity): Indian B2B Surface PTL cargo per-kg slabs with docket & fuel surcharge.
     - Resolves built-in NCR/major city coordinates & PIN prefixes instantly, falling back to Nominatim/OSRM driving distance or 1.28× Haversine.
   - **Downside sensitivity & stress simulator:** Four deterministic shocks (*30% damaged/locked*, *−15% resale drop*, *₹0 EPR realization*, *+25% freight overrun*) plus interactive arrival-damage and market-drop sliders.

4. **Strict Reprice Validation (`prepare_reprice()`)**
   - Rejects invalid `bid_mode`, `epr_mode`, `wipe_mode`, `condition`, `age_band`, `seller_type`, `hsn_scope`, `server_mode`, `mdm_status`, or non-numeric `qty` with HTTP `400` (never silent `200` or `500`), recomputes line `risk_flags` and deal `warnings` dynamically after every edit, and keeps tier toggles instant without re-scraping.

5. **Buyer-Safe vs Confidential Exports ([`exports.py`](./reway_agent/exports.py))**
   - **Buyer Bid XLSX (`buyer.xlsx`)** — clean allowlisted client quote sheet.
   - **Proposal PDF (`proposal.pdf`)** — client-facing commercial bid summary.
   - **Internal Deal Memo PDF (`memo.pdf`)** — confidential full waterfall, margins, costs, and risks.
   - **BRSR CSV (`brsr.csv`) & 9-Attribute JSON (`brsr-valuechain.json`)** — ESG disclosures isolating Principle 2 (EPR) from Principle 6 (own waste).

---

### B. India GST Operations ([`gst_ops.py`](./reway_agent/gst_ops.py))

Covers late-2026 / Jan 2027 Indian e-waste & metal-scrap GST workflows (`HSN 8549` e-waste & `Ch. 72–81` / `7404` scrap):
- **Registered supplier (`> ₹2.5L` ex-GST):** Computes **2% GST TDS** and exports monthly **GSTR-7 CSV** (`GET /api/deals/{id}/tax/gstr7.csv`).
- **Unregistered supplier (1 Nov 2026 RCM):** Computes **18% cash-ledger reverse charge** + 30-day working-capital carry @ 12%, and generates a **Self-Invoice (`Sec. 31(3)(f)`)**, **Payment Voucher (`Sec. 31(3)(g)`)**, and NIC-style **Inward RCM e-Invoice JSON draft** (`RegRev: "Y"`, `RcmInward: "Y"`, mandatory 1 Jan 2027 for `> ₹5 Cr` buyers).
- **Post-supply adjustments (`Sec. 15(3)(b)`):** Creates credit and debit notes for short-weight or smelter assay true-ups (`POST /api/deals/{id}/tax/credit-note`), logged directly to the audit chain.

---

### C. Compliance Vault & Verification ([`audit.py`](./reway_agent/audit.py), [`certificates.py`](./reway_agent/certificates.py))

1. **Serialized Asset Ledger & Data Wipe Matching**
   - Tracks every asset through `expected → picked_up → weighed → wiped / shredded / missing / extra`.
   - Parses Blancco, BitRaser, Certus, or generic wipe CSVs (matching on `drive_serial`, `serial_no`, or `asset_tag`) and tracks **NIST SP 800-88 Rev.2 / IEEE 2883** metadata (`verified_by`, `validated_by`, `key_escrow_purged`).
   - Supports physical shredding (`DIN 66399 H-4`) with optional evidence-photo SHA-256 hash.

2. **Weighbridge Reconciliation & Photo Forensics**
   - Auto-calculates `net_kg = gross_kg - tare_kg`, supports OCR slip scanning (`RST NO`, `SLIP NO`, comma-formatted weights), and runs basic EXIF/SHA-256 checks (`inspect_photo_exif()`).
   - Flags **`> 5%` variance** (CPCB audit escalation threshold) and **`> 10%`** (critical), tracks **GST e-Invoice IRN linkage** (mandatory EPR gate since Jul 2026), records plant **`kWh/MT`**, and computes the **5-year CPCB retention date**.

3. **Append-Only SHA-256 Hash-Chained Audit Log**
   - Every deal event (wipe upload, shred, weighbridge slip, credit note, transfer lock, battery lot, certificate issue) hashes `prev_hash + event payload` into `audit_events`. Any post-hoc modification or deletion breaks `chain.valid`.

4. **Two-Sided EPR Portal Transfer Gate & 20% Audit Pack**
   - `POST /api/deals/{id}/epr-transfers` **hard-blocks** `locked_ready` / `transferred` unless **all four** gates pass: GST e-Invoice IRN linked, transaction-date CTO validity confirmed, seller OTP ok, and buyer public-key ok.
   - `GET /api/deals/{id}/audit/sample-20pct.csv` exports a ready-to-submit 20% CPCB audit sample with metadata, sampled serials, Rev.2 fields, IRN status, and `kWh/MT`.

5. **QR-Verifiable Certificates & Redacted Public Verification**
   - Issues **DPDP CoD** (`DPDP Rules 2025` + `NIST SP 800-88 Rev.2 / IEEE 2883`), **Form-6 Recycling Cert**, and **BRSR Pack** ReportLab PDFs with embedded QR codes pointing to `/verify/{cert_id}`.
   - `public_verify()` returns validity, SHA-256 digest match, sanitized vs pending counts, weight variance, and CO2e range — **redacting serial numbers, prices, margins, and raw IRN strings** (exposing only boolean `einvoice_linked`).
   - **BRSR anti-double-counting split:** Keeps Principle 2 (`ewaste_itew_ceew_kg` + separate `battery_bwmr_kg` footnote) isolated from raw Ch. 72–81 scrap and Principle 6 (`0.0 kg` own operational waste).

---

### D. Battery / Black Mass & IATA DGR 67th Ed. ([`battery_ops.py`](./reway_agent/battery_ops.py))

- Indicative editable benchmarks for `LCO` (`₹980/kg`), `NMC` (`₹620/kg`), `LFP` (`₹88/kg`), and `PbA` (`₹115/kg`), plus BWMR Rule 4(14) recycled-content schedules.
- **Hard regulatory block (`HTTP 400`):** Refuses `destination="export"` for Li-ion (`LCO`/`NMC`/`LFP`) lots with `black_mass_kg > 0` under **DGFT Notification No. 49/2026-27 (10 Nov 2026)**.
- Flags `iata_soc_over_30pct` (`SoC > 30%`), `un383_qr_missing`, `discharge_log_pending`, `fire_separation_check` (3m rule), `thermal_alert_over_45c`, and `form10_manifest_pending`.

---

### E. Actuals, Variance, Smelter Assays & Dual-Weighment ([`calibration.py`](./reway_agent/calibration.py), [`assay_ops.py`](./reway_agent/assay_ops.py))

- **Bid-vs-Actual Variance:** Compares real intake quantities, weights, gross realized proceeds, and actual freight/wipe bills against original category bids. Surfaces calibration suggestions whenever variance reaches **`±10%`**, across a single deal or portfolio-wide (`GET /api/calibration`).
- **Smelter Assay Settlement & Cash-Conversion Cycle (CCC):** Records metal (`Au`, `Cu`, `Al`, `Fe`, `Li`, `Co`, `Ni`, `Mn`), moisture-adjusted dry weight, provisional vs final split assay, `TC/RC` refining deductions, `avg_ccc_days`, `open_unsettled_inr`, and sets `suggest_credit_note = True` when `|variance_pct| ≥ 5%`.
- **Dual-Weighment & e-Way Bill Dispute Check:** Compares site dispatch weight vs plant receipt weight (`dispute_flag = True` at `> 5%` short-weight) and marks expired e-Way Bills before payout.

---

### F. Walk-In Quick Lot Estimate (`Quick Quote`)

A complete secondary workflow for smaller walk-in lots (5–50 items):
1. **Image Detection & Label OCR ([`detectors/`](./reway_agent/detectors), [`ocr.py`](./reway_agent/ocr.py))** — Supports pluggable vision backends (`claude` → OpenAI-compatible `vlm` → local `owlv2` → `none`) and label OCR (`claude` → `vlm` → `tesseract` → `none`). Raw photos are processed transiently and not retained after quoting.
2. **Constrained Conversational Intake ([`intake_graph.py`](./reway_agent/intake_graph.py), [`agent.py`](./reway_agent/agent.py))** — A LangGraph state graph:
   ```text
   guard (regex + Prompt Guard 2) → extract (LLM) → verify (2nd LLM pass)
         → variants (code) → readback → confirm (interrupt) → ask
   ```
   The model can only emit Pydantic-validated `update_item`, `add_item`, or `remove_item` actions, never sees prices, and cannot mutate quotes until applied.
3. **Hybrid Valuation ([`engine.py`](./reway_agent/engine.py), [`ratecard.py`](./reway_agent/ratecard.py), [`pricebook.py`](./reway_agent/pricebook.py))** — Matches working models to live Indian resale medians/IQRs and falls back to the 60-item master rate card (default or `.xlsx` import in Settings). Negative values represent handling fees.
4. **CO2e Impact & India Compliance ([`co2.py`](./reway_agent/co2.py), [`compliance.py`](./reway_agent/compliance.py))** — Computes conservative ranges across *reuse displacement*, *recovered metals* (`Al`, `Fe`, `Cu`, `Au`), and *refrigerant GWP by age* (`R-22`/`R-134a` vs `R-32`/`R-410A`/`R-600a`), plus source-checked India compliance rules (E-Waste Rules 2022, BWMR, DPDP Rules 2025, GST RCM/TDS, DGFT 49/2026-27, IATA `≤30% SoC`).
5. **Pickup Estimator & PDF Quote ([`logistics.py`](./reway_agent/logistics.py), [`report.py`](./reway_agent/report.py))** — Computes pickup cost to Rajender Nagar HQ by PIN/city/kg and generates a downloadable PDF + server-recomputed pickup request lead.

---

## 3. Module Map (`reway_agent/`)

| Module | Responsibility |
|---|---|
| `app.py` | FastAPI HTTP routes, Pydantic schemas, `X-Admin-Token` auth, static serving |
| `rfq.py` | Multi-sheet `.xlsx`/`.csv` parser, header aliasing, bundle splitting, serial extraction |
| `deal_engine.py` | B2B P&L engine, bid tiers, GST RCM/TDS summary, MDM locks, server part-out, `warm_market_cache()` |
| `epr.py` | CPCB Table 3 EPR schedules (`ITEW_CORE`/`PERIPH` ₹34–₹112, `CEEW_LARGE`/`LAMP_HG` ₹22–₹74, `CEEW_SMALL`/`LSEEW` ₹23–₹76), legacy migration, metal EC benchmarks |
| `gst_ops.py` | RCM self-invoice/voucher/inward e-Invoice JSON, `Sec. 15(3)(b)` credit/debit notes, `GSTR-7` CSV |
| `audit.py` | Asset ledger, wipe CSV matcher, weighbridge reconciliation, EXIF check, hash chain, EPR transfer gate, 20% audit CSV |
| `certificates.py` | ReportLab DPDP CoD / Form-6 / BRSR PDFs with QR codes, redacted `public_verify()`, BRSR P2/P6 CSV & 9-attribute JSON |
| `battery_ops.py` | BWMR battery/black-mass lots, DGFT 49/2026-27 export block, IATA 67th Ed. `SoC ≤30%` & UN 38.3 QR checks |
| `assay_ops.py` | Smelter split-assay settlement, `TC/RC`, CCC days, unsettled cash, dual-weighment & e-Way Bill expiry checks |
| `calibration.py` | Actual-vs-bid tracking by category, `±10%` variance calibration prompts |
| `exports.py` | Allowlisted buyer-safe `.xlsx` & Proposal PDF, confidential Internal Deal Memo PDF |
| `logistics.py` | Rajender Nagar HQ freight estimator (Porter NCR slabs / Surface PTL / OSRM / optional Porter API) |
| `market.py` / `lookup.py` / `refresh.py` | Live Indian resale scraping, JSON-LD parsing, IQR statistics, `model_cache`, nightly refresh |
| `ratecard.py` / `pricebook.py` / `catalog.py` / `fx.py` | 46 categories, 60-item master rate card, `.xlsx` import, metal recovery tables, USD/INR FX |
| `intake_graph.py` / `agent.py` / `llm.py` | LangGraph intake graph, Prompt Guard 2, constrained JSON tool actions |
| `detectors/` / `ocr.py` | Pluggable vision object detectors and sticker/weighbridge OCR |
| `engine.py` / `co2.py` / `compliance.py` / `report.py` | Quick Quote pricing, CO2e ranges, India compliance checklist, Quick Quote PDF |
| `store.py` / `schemas.py` | SQLite connection helper (`REWAY_DB`), shared Pydantic models |
| `static/` | `index.html`, `verify.html`, `b2b.js`, `app.js`, `styles.css` |

---

## 4. Key API Endpoints

| Area | Method & Path | Auth |
|---|---|---|
| Overview & Health | `GET /api/health`, `GET /api/overview`, `GET /api/categories` | Public |
| Deals & RFQ | `POST /api/deals/demo`, `GET /api/deals`, `POST /api/deals/upload`, `GET /api/deals/{id}`, `PUT /api/deals/{id}/config`, `POST /api/deals/{id}/refresh-prices`, `PUT /api/deals/{id}/status` | Demo public · Private `X-Admin-Token` |
| Exports | `GET /api/deals/{id}/export/buyer.xlsx`, `proposal.pdf`, `memo.pdf`, `brsr.csv`, `brsr-valuechain.json` | Demo public · Private `X-Admin-Token` |
| GST Ops | `GET /api/deals/{id}/tax`, `POST /api/deals/{id}/tax/rcm-bundle`, `POST /api/deals/{id}/tax/credit-note`, `GET /api/deals/{id}/tax/gstr7.csv` | Demo public · Private `X-Admin-Token` |
| Compliance Vault | `GET /api/deals/{id}/audit`, `GET/POST /api/deals/{id}/assets`, `POST /api/deals/{id}/assets/shred`, `POST /api/deals/{id}/wipe-log`, `POST /api/deals/{id}/weighbridge`, `POST /api/deals/{id}/weighbridge/ocr` | Demo public · Private `X-Admin-Token` |
| Portal Gate & Audit | `GET/POST /api/deals/{id}/epr-transfers`, `GET /api/deals/{id}/audit/sample-20pct.csv` | Demo public · Private `X-Admin-Token` |
| Certificates & QR | `POST /api/deals/{id}/certificates`, `GET /api/certificates/{cert_id}/pdf`, `GET /api/verify/{cert_id}`, `GET /verify/{cert_id}` | Verify & PDF public |
| Batteries & Assays | `GET /api/battery/benchmarks`, `GET/POST /api/deals/{id}/batteries`, `GET/POST /api/deals/{id}/assays`, `GET/POST /api/deals/{id}/weighments` | Benchmarks public · Deal `X-Admin-Token` (demo open) |
| Actuals & Calibration | `GET/POST /api/deals/{id}/actuals`, `GET /api/calibration` | `/calibration` requires `X-Admin-Token` |
| Admin Settings | `GET /api/epr/rates`, `PUT /api/admin/epr-rates/{code}`, `POST /api/admin/rate-card/import-xlsx` | `PUT`/`POST` require `X-Admin-Token` |

---

## 5. Running Locally & Verification

```bash
cp .env.example .env          # set ADMIN_TOKEN (and optional GROQ_API_KEY / VLM / PORTER_API_KEY)
.venv/bin/uvicorn reway_agent.app:app --host 127.0.0.1 --port 8001
```

Verification suite (current state: **`84 passed`**):

```bash
.venv/bin/python -m pytest -q
node --check reway_agent/static/app.js
node --check reway_agent/static/b2b.js
```

### Important Caveats
- Regulatory rates and GST/EPR/battery thresholds reflect **late-2026 Indian guidelines** (CPCB Table 3, 1 Nov 2026 GST RCM/TDS, 1 Jan 2027 inward RCM e-Invoice, DGFT 49/2026-27, IATA DGR 67th Ed., DPDP Rules 2025) as **editable, auditable benchmarks** — verify live CPCB portal rates and litigation status (e.g., Delhi HC interim orders) before binding commercial bids.
- Issued PDF certificates carry a non-binding prototype disclaimer; bind authorized signatories, CTO numbers, and CPCB registration IDs prior to statutory issuance.
- Metal recovery seeds and default refurb/wipe/processing costs should be calibrated against your real plant actuals using the **Actuals & Variance** tab.
