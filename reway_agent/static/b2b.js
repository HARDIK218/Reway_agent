/* Reway B2B Workspace — safe DOM builder (textContent only, no innerHTML) */
(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, props = {}, ...kids) => {
    const e = document.createElement(tag);
    Object.assign(e, props);
    kids.forEach(k => { if (k !== null && k !== undefined && k !== "") e.append(k); });
    return e;
  };
  const svgIcon = (paths, size = 15) => {
    const ns = "http://www.w3.org/2000/svg";
    const s = document.createElementNS(ns, "svg");
    s.setAttribute("width", String(size));
    s.setAttribute("height", String(size));
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("fill", "none");
    s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "2");
    s.setAttribute("stroke-linecap", "round");
    s.setAttribute("stroke-linejoin", "round");
    paths.forEach(([tag, attrs]) => {
      const n = document.createElementNS(ns, tag);
      Object.entries(attrs).forEach(([k, v]) => n.setAttribute(k, String(v)));
      s.appendChild(n);
    });
    return s;
  };
  const ICONS = {
    rupee: [["path", { d: "M6 3h12" }], ["path", { d: "M6 8h12" }], ["path", { d: "m6 13 8.5 8" }], ["path", { d: "M6 13h3" }], ["path", { d: "M9 13c6.667 0 6.667-10 0-10" }]],
    layers: [["polygon", { points: "12 2 2 7 12 12 22 7 12 2" }], ["polyline", { points: "2 17 12 22 22 17" }], ["polyline", { points: "2 12 12 17 22 12" }]],
    shield: [["path", { d: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" }], ["path", { d: "m9 12 2 2 4-4" }]],
    clock: [["circle", { cx: 12, cy: 12, r: 10 }], ["polyline", { points: "12 6 12 12 16 14" }]],
  };

  const inr = v => {
    const raw = Number(v || 0);
    const n = (raw < 0 ? -1 : 1) * Math.round(Math.abs(raw));
    return (n < 0 ? "−₹" : "₹") + Math.abs(n).toLocaleString("en-IN");
  };
  const shortAmt = v => {
    const abs = Math.abs(Number(v || 0));
    if (abs >= 1e5) return `₹${(abs / 1e5).toFixed(1)}L`;
    if (abs >= 1e3) return `₹${(abs / 1e3).toFixed(1)}k`;
    return `₹${Math.round(abs)}`;
  };
  const plural = (n, word, plur = word + "s") => `${Number(n).toLocaleString("en-IN")} ${Number(n) === 1 ? word : plur}`;
  const compactInr = v => {
    const n = Number(v || 0);
    const abs = Math.abs(n);
    const sign = n < 0 ? "−" : "";
    if (abs >= 1e7) return `${sign}₹${(abs / 1e7).toFixed(2)} Cr`;
    if (abs >= 1e5) return `${sign}₹${(abs / 1e5).toFixed(2)} L`;
    return inr(n);
  };
  const authHeaders = () => {
    const tok = ($("admin-token") && $("admin-token").value.trim()) || sessionStorage.getItem("reway_admin_tok") || "";
    return tok ? { "X-Admin-Token": tok } : {};
  };

  let activeDeal = null;
  let allDeals = [];
  let overviewData = null;
  let activeAudit = null;
  let assetFilter = "";
  let allAuditAssets = [];
  let assetPage = 1;
  const ASSET_PAGE_SIZE = 15;
  let lineFilter = "all";
  let calScope = "deal";
  let catMap = { review_required: "Unmapped" };
  let linesDirty = false;
  let currentMode = "overview";

  const TITLES = {
    overview: "Overview",
    desk: "Deals",
    audit: "Compliance",
    actuals: "Actuals",
    quick: "Quick Quote",
  };

  const PAGE_INFO = {
    overview: {
      title: "Overview — Operations Snapshot",
      purpose: "Your starting dashboard showing live tender value, Indian rate-card floors, CPCB EPR rates, and pickup weight across sites before you open an individual deal.",
      you: [
        "Check the four top cards for pipeline bid value, loaded rate-card size, ITEW EPR floor, and days left until the DPDP enforcement deadline.",
        "Review Active tender economics to see where money comes from (resale and EPR) versus where it leaves (refurb, wipe, hazard, freight).",
        "Click any row inside Recent deals to jump straight into its full line-by-line pricing sheet.",
        "Click Upload RFQ in the top bar for a new Excel tender, or Load sample to reset the 120-asset Gurugram / Noida / Pune demo.",
        "Open Quick Quote in the left menu for smaller walk-in lots instead of full corporate tenders.",
      ],
      reway: [
        "Auto-loads the 120-asset sample tender when the portal has no deals yet so every chart and table starts populated.",
        "Aggregates unit counts, weights (kg), and target bid value across the deals you have access to.",
        "Reads live floor prices from your active master rate card (default or imported workbook in Settings).",
        "Displays CPCB Rule 15(9) / G.S.R. 164(E) EPR schedules showing floor, active, and ceiling rates inside the 30%–100% EC band.",
      ],
      glossary: [
        ["Target bid", "Total ex-GST buyback offer assuming the balanced 22% margin tier."],
        ["Floor (₹)", "Minimum scrap or category baseline per unit or per kg from your master rate card."],
        ["Position in band", "Where the active EPR rate sits between statutory floor (30%) and ceiling (100%)."],
        ["Demo / Connected", "Bottom-left indicator showing whether you are viewing the public sample or unlocked private deals via Settings."],
      ],
      privacy: "Private client deals, supplier sheet names, and internal costs stay hidden until you connect ADMIN_TOKEN in Settings.",
      next: { mode: "desk", label: "Go to Deals →" },
    },
    desk: {
      title: "Deals — Corporate Tender Workbench",
      purpose: "Turn messy multi-site Excel or CSV RFQs (even mixed descriptions, bundles, or missing columns) into a defensible INR bid with risk checks and buyer-ready exports.",
      you: [
        "Click Upload RFQ to drop an .xlsx, .xlsm, or .csv asset register (or open Sample XLSX to see an example sheet first).",
        "Compare the three bid strategy cards (Aggressive 10%, Target 22%, Safe 32%) — each displays live ₹ offer and projected profit.",
        "Toggle Include EPR credits, pick the EPR band (Floor / Active / Market / Ceiling), and choose the required sanitization method (Off-site, On-site, Shred, or None).",
        "Fix any flagged rows inline (for example, map an Unmapped item or enter an exact model like 'Dell Latitude 5420'), then click Save & reprice.",
        "Download Bid XLSX or Proposal PDF to send to the client, and use Internal Memo only for your own sign-off team.",
      ],
      reway: [
        "Detects header rows, normalizes site names and quantities, splits simple bundles ('5 laptops & 5 monitors'), and holds unknown rows at ₹0 as Unmapped.",
        "Matches working hardware to cached Indian resale listings (falling back to generic benchmarks or rate-card floor) and applies partial BIOS-lock haircuts when noted.",
        "Adds CPCB EPR credits and deducts refurbishment, data-wipe, hazard handling, and per-site truck freight routed to Rajender Nagar HQ.",
        "Runs four downside stress tests (30% damaged on arrival, −15% resale drop, ₹0 EPR realization, +25% freight overrun) so losses show up in red before you submit.",
        "Strips internal profit, refurb cost, wipe fees, and competitor references from buyer Bid XLSX and Proposal PDF exports.",
      ],
      glossary: [
        ["Wide market spread", "Category listings span 4× or more between low and high prices — enter an exact model to tighten the quote."],
        ["BIOS lock risk", "Applies a 55% resale haircut only to the locked fraction (for example, 3 of 10 units)."],
        ["Unmapped", "Item could not be classified cleanly; held at ₹0 and 0 kg until you pick a category and reprice."],
        ["Costs tooltip", "Hover over any amount in the Costs column to see exact refurb, wipe, hazard, and freight allocation."],
      ],
      privacy: "Buyer Bid XLSX and Proposal PDF never expose your margin, cost breakdown, or internal warnings. Keep Internal Memo private.",
      next: { mode: "audit", label: "Next: Compliance →" },
    },
    audit: {
      title: "Compliance — Serialization, Wipes & Certificates",
      purpose: "Reconcile what was actually picked up, wiped, and weighed against the original tender, then issue tamper-evident certificates with public QR verification.",
      you: [
        "Upload a Blancco, BitRaser, or generic wipe CSV (or click Load sample wipe to test matching with 2 drives intentionally left pending).",
        "Click Scan slip photo on a weighbridge ticket (e.g. RST WB-2041) or type Gross and Tare weights in kg — Net weight calculates automatically.",
        "Add or update individual asset serials below, or click Shred on any non-wiping drive to record physical destruction.",
        "Click DPDP CoD, Form-6, or BRSR Pack to issue PDF certificates and share each Verify ↗ link with the client's auditor.",
      ],
      reway: [
        "Matches wipe report rows to each expected asset/drive serial number and lists every remaining data-bearing drive that still needs wiping or shredding.",
        "Compares total weighbridge net weight (kg) against the Excel estimate and raises a warning if variance exceeds ±10%.",
        "Scales BRSR Pack landfill and CO2e totals to actual weighbridge net weight once a slip is recorded.",
        "Appends every wipe, shred, weighbridge, and certificate action to a SHA-256 hash-chained log so tampering breaks verification immediately.",
      ],
      glossary: [
        ["DPDP CoD", "Certificate of Data Destruction showing sanitized vs pending counts against the DPDP Act checklist."],
        ["Form-6", "Authorized e-waste recycling manifest tied to batch number, net weight, and site."],
        ["BRSR Pack", "ESG report pack (PDF + CSV) summarizing CO2e avoided and material recovery scaled to weighbridge weight."],
        ["Audit chain", "Integrity check confirming no historical event row was edited or deleted after issuance."],
      ],
      privacy: "Public Verify links redact serial numbers, pricing, and deal margins — auditors see only validity, counts, weight, and SHA-256 hash.",
      next: { mode: "actuals", label: "Next: Actuals →" },
    },
    actuals: {
      title: "Actuals — Post-Deal Variance & Calibration",
      purpose: "Close the loop after a lot is liquidated: record real weights, realized ₹ sales, and actual vendor bills to see where bids ran too high or too low.",
      you: [
        "Pick a category from the active deal and enter actual unit qty and actual weight (kg).",
        "Enter Gross realized (₹) along with actual freight paid and actual wipe / shred bills — the Net actual pill updates live before you save.",
        "Click Save settlement to log the row and compare it against the original bid baseline.",
        "Toggle between This deal and All deals (across your portfolio) to spot recurring margin drift.",
      ],
      reway: [
        "Calculates Net actual = Gross realized − Actual freight − Actual wipe / shred cost.",
        "Measures variance in both ₹ and % relative to the bid baseline for that exact category.",
        "Updates the Category comparison chart so you can visually spot over-bids (red) versus outperformance (green).",
        "Flags any category off by ±10% or more and recommends whether to raise or lower future pricing assumptions.",
      ],
      glossary: [
        ["Bid total", "Original sum you offered for that category inside the active deal."],
        ["Net actual", "Cash left after subtracting real freight and sanitization bills from gross sale proceeds."],
        ["Variance", "Net actual minus Bid total. Positive means better than bid; negative means margin compression."],
        ["All deals scope", "Combines history across every closed deal (requires admin token in Settings)."],
      ],
      privacy: "Settlement records and vendor bills are strictly internal and never appear on buyer exports or public Verify links.",
      next: { mode: "quick", label: "Next: Quick Quote →" },
    },
    quick: {
      title: "Quick Quote — Walk-In & Small Lot Estimator",
      purpose: "Estimate smaller corporate or walk-in lots (5–50 devices) directly from photos or a short text list, refine details, check transport cost, and capture pickup requests.",
      you: [
        "Drop up to 12 photos (JPG, PNG, WEBP) or type a short list — or click a preset like Office IT, Server rack, or Appliances.",
        "In the full-width Inventory table, confirm Powers on?, add a model or upload a sticker photo, and select device age.",
        "Click Update offer (or use the Text update bar above the table to apply plain-English edits like 'remove keyboards').",
        "Review Environmental impact and the India compliance checklist, then enter a pickup PIN/city to calculate freight and request pickup.",
      ],
      reway: [
        "Identifies equipment types from uploaded photos or text and extracts model numbers from label photos without keeping raw image files.",
        "Checks live Indian used-market listings for working models and falls back to your master rate-card floor so quotes stay realistic.",
        "Computes conservative CO2e avoided ranges (reuse, metals, refrigerant), lists triggered Indian e-waste rules, and builds a downloadable PDF.",
        "Calculates pickup freight from your locality/PIN to Reway HQ (Rajender Nagar, New Delhi) and recomputes net payout server-side on submission.",
      ],
      glossary: [
        ["Resell / refurbish", "Working electronics priced from secondary-market listings after refurb margin."],
        ["Reway rate card", "Floor scrap/buyback rate applied when devices are broken, old, or lack a confirmed model."],
        ["Market proof", "Expandable link under each Offer showing real Indian listing count, median, IQR range, and source URLs."],
        ["Data wipe tag", "Marks storage-bearing items that require NIST SP 800-88 sanitization before resale."],
      ],
      privacy: "Uploaded photos are processed transiently and not stored after quoting. Shareable quote links contain only the itemized estimate.",
      next: { mode: "desk", label: "Back to Deals →" },
    },
  };

  function setLinesDirty(flag) {
    linesDirty = flag;
    const badge = $("d-lines-dirty");
    const btn = $("btn-save-lines");
    if (badge) badge.classList.toggle("hidden", !flag);
    if (btn) btn.classList.toggle("pulse-dirty", flag);
  }

  function closeInfo() {
    $("info-modal").classList.add("hidden");
    $("info-btn").classList.remove("on");
  }

  function renderInfo() {
    const info = PAGE_INFO[currentMode] || PAGE_INFO.overview;
    $("info-title").textContent = info.title;
    $("info-purpose").textContent = info.purpose;
    $("info-you").replaceChildren(...info.you.map(t => el("li", { textContent: t })));
    $("info-reway").replaceChildren(...info.reway.map(t => el("li", { textContent: t })));
    $("info-glossary").replaceChildren(...(info.glossary || []).map(([k, v]) =>
      el("div", { className: "info-glossary-row" },
        el("b", { style: "color:var(--ink);", textContent: k }),
        el("span", { className: "mut", style: "color:var(--ink-2);", textContent: v })
      )
    ));
    $("info-privacy").textContent = info.privacy || "";
    const nx = $("info-next");
    if (info.next) {
      nx.textContent = info.next.label;
      nx.classList.remove("hidden");
      nx.onclick = () => { closeInfo(); setMode(info.next.mode); };
    } else {
      nx.classList.add("hidden");
    }
  }

  function openInfo() {
    renderInfo();
    $("info-modal").classList.remove("hidden");
    $("info-btn").classList.add("on");
  }

  $("info-btn").addEventListener("click", () => {
    if ($("info-modal").classList.contains("hidden")) openInfo();
    else closeInfo();
  });
  $("info-close").addEventListener("click", closeInfo);
  $("info-modal").addEventListener("click", e => { if (e.target === $("info-modal")) closeInfo(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeInfo(); });

  fetch("/api/categories").then(r => r.json()).then(d => {
    catMap = { review_required: "Unmapped", ...(d.categories || {}) };
    const asCat = $("as-cat");
    if (asCat) {
      asCat.replaceChildren(...Object.entries(d.categories || {}).map(([k, v]) => el("option", { value: k, textContent: v })));
    }
  }).catch(() => {});

  function setMode(mode) {
    currentMode = mode;
    closeInfo();
    const map = {
      overview: "view-overview",
      desk: "view-desk",
      audit: "view-audit",
      actuals: "view-actuals",
      quick: "view-quick",
    };
    Object.entries(map).forEach(([k, id]) => {
      const sec = $(id);
      if (sec) sec.classList.toggle("hidden", k !== mode);
    });
    document.querySelectorAll(".mode-tab").forEach(btn => {
      btn.classList.toggle("on", btn.getAttribute("data-mode") === mode);
    });
    $("page-title").textContent = TITLES[mode] || "Reway";

    // Contextual topbar RFQ actions: show only on Overview & Deals
    const rfqBar = $("topbar-rfq-actions");
    if (rfqBar) rfqBar.classList.toggle("hidden", !(mode === "overview" || mode === "desk"));

    const refPill = $("active-ref-pill");
    if (refPill) {
      const showRef = activeDeal && (mode === "desk" || mode === "audit" || mode === "actuals");
      refPill.classList.toggle("hidden", !showRef);
      if (showRef) refPill.textContent = activeDeal.ref_code;
    }
    if (mode === "overview") renderOverview();
    if (mode === "audit") {
      const has = Boolean(activeDeal);
      $("audit-empty").classList.toggle("hidden", has);
      $("audit-body").classList.toggle("hidden", !has);
      if (has) loadAudit();
    }
    if (mode === "actuals") loadActuals();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  document.querySelectorAll(".mode-tab").forEach(btn => {
    btn.addEventListener("click", () => setMode(btn.getAttribute("data-mode")));
  });
  document.querySelectorAll("[data-jump]").forEach(btn => {
    btn.addEventListener("click", () => setMode(btn.getAttribute("data-jump")));
  });
  const brandLink = document.querySelector("[data-nav='overview']");
  if (brandLink) brandLink.addEventListener("click", e => { e.preventDefault(); setMode("overview"); });
  $("btn-audit-go-desk").addEventListener("click", () => setMode("desk"));
  if ($("ov-upload-btn")) $("ov-upload-btn").addEventListener("click", () => $("rfq-file").click());

  function statCard(label, value, foot, iconKey, iconCls = "") {
    return el("div", { className: "stat-card" },
      el("div", { className: "stat-top" },
        el("span", { textContent: label }),
        el("span", { className: "stat-icon " + iconCls, "aria-hidden": "true" }, svgIcon(ICONS[iconKey] || ICONS.layers))
      ),
      el("div", { className: "stat-val num", textContent: value }),
      el("div", { className: "stat-foot", textContent: foot })
    );
  }

  function barRow(label, amountText, pct, cls = "", sub = "") {
    return el("div", { className: "bar-row" },
      el("div", { className: "bar-head" },
        el("span", {}, el("span", { textContent: label }), sub ? el("span", { className: "sub", textContent: sub }) : ""),
        el("b", { className: "num", textContent: amountText })
      ),
      el("div", { className: "bar-track" },
        el("div", { className: "bar-fill " + cls, style: `width:${Math.max(1.5, Math.min(100, pct))}%` })
      )
    );
  }

  function eprTrackCell(floor, active, ceiling) {
    const hi = Math.max(ceiling || 1, active || 1, floor || 1);
    const loPct = Math.max(0, Math.min(100, (100 * floor) / hi));
    const actPct = Math.max(0, Math.min(100, (100 * active) / hi));
    const bandLbl = active <= floor ? "Floor" : (active >= ceiling ? "Ceiling" : `${Math.round((100 * (active - floor)) / Math.max(ceiling - floor, 1))}% up`);
    return el("td", { style: "min-width:170px;" },
      el("div", { className: "epr-pos-wrap" },
        el("div", { className: "epr-track", style: "flex:1;", title: `Floor ₹${floor} · Active ₹${active} · Ceiling ₹${ceiling}` },
          el("div", { className: "epr-track-fill", style: `left:${loPct}%;width:${Math.max(2, 100 - loPct)}%` }),
          el("div", { className: "epr-track-dot", style: `left:${actPct}%` })
        ),
        el("span", { className: "epr-pos-lbl", textContent: bandLbl })
      )
    );
  }

  function renderOverview() {
    const ov = overviewData;
    if (ov) {
      $("ov-kpis").replaceChildren(
        statCard("Active bid pipeline", compactInr(ov.pipeline_inr), `${plural(ov.deals_count, "deal")} · ${plural(ov.pipeline_units, "unit")} · ${Number(ov.pipeline_kg).toLocaleString("en-IN")} kg`, "rupee", "blue"),
        statCard("Master rate card", plural(ov.rate_card_count, "item"), `${plural(ov.categories_count, "category", "categories")} · ${plural(ov.cached_markets, "market feed")}`, "layers"),
        statCard("CPCB EPR floor", `₹${ov.epr_itew_floor}/kg`, "ITEW schedule · editable in Settings", "shield", "slate"),
        statCard("DPDP deadline", `${ov.days_to_dpdp} days`, `Enforcement: ${ov.dpdp_deadline}`, "clock", "amber")
      );
      $("ov-rc-count").textContent = plural(ov.rate_card_count, "item");
      $("ov-rc-body").replaceChildren(...(ov.rate_card_sample || []).map(it => {
        const px = Number(it.price || 0);
        const rounded = `₹${Math.round(px).toLocaleString("en-IN")}`;
        return el("tr", {},
          el("td", { textContent: it.name }),
          el("td", {}, el("span", { className: "tag slate", textContent: it.unit === "KG" ? "per kg" : "per unit" })),
          el("td", { className: "tr num", style: "font-weight:650;", title: Number.isInteger(px) ? "" : `Exact: ₹${px.toFixed(2)}`, textContent: rounded })
        );
      }));
      $("ov-epr-body").replaceChildren(...(ov.epr_schedules || []).map(rt =>
        el("tr", {},
          el("td", { className: "mono", style: "font-weight:600;", textContent: rt.code }),
          el("td", {}, el("span", { className: "tag slate", textContent: rt.group })),
          el("td", { className: "mut", textContent: rt.label }),
          eprTrackCell(Number(rt.floor), Number(rt.active), Number(rt.ceiling)),
          el("td", { className: "tr num", textContent: `₹${rt.floor}` }),
          el("td", { className: "tr num", style: "font-weight:680;color:var(--brand);", textContent: `₹${rt.active}` }),
          el("td", { className: "tr num mut", textContent: `₹${rt.ceiling}` })
        )
      ));
    }

    const dBody = $("ov-deals-body");
    if (dBody) {
      dBody.replaceChildren(...(allDeals.length ? allDeals.map(d =>
        el("tr", { className: "clickable", onclick: () => openDeal(d.id) },
          el("td", { className: "mono", textContent: d.ref_code }),
          el("td", {},
            el("b", { className: "ellipsis", title: d.title, textContent: d.title }),
            d.is_demo ? el("span", { className: "tag slate", style: "margin-left:6px;", textContent: "Sample" }) : ""
          ),
          el("td", { className: "tr num", textContent: String(d.total_units) }),
          el("td", { className: "tr num mut", textContent: `${Number(d.total_mass_kg).toLocaleString("en-IN")} kg` }),
          el("td", { className: "tr num" },
            el("div", { style: "font-weight:680;", textContent: inr(d.active_bid_inr) }),
            el("div", { className: "mut", style: "font-size:10.5px;text-transform:capitalize;", textContent: `${d.bid_mode} tier` })
          ),
          el("td", {}, el("span", { className: "tag dot " + (d.status === "won" || d.status === "closed" ? "" : (d.status === "lost" ? "hz" : "slate")), textContent: d.status.replace(/_/g, " ") }))
        )
      ) : [el("tr", {}, el("td", { colSpan: 6, className: "mut tc", style: "padding:24px;", textContent: "No deals loaded yet. Click Upload RFQ or Load sample." }))]));
    }

    const wf = $("ov-waterfall");
    const sb = $("ov-site-bars");
    if (activeDeal && wf && sb) {
      const d = activeDeal;
      const eprVal = d.include_epr ? d.total_epr_inr : 0;
      const denom = Math.max(d.total_gross_inr + eprVal, 1);
      const pctOf = v => `${(100 * Math.abs(v) / denom).toFixed(1)}%`;
      const wfSub = $("ov-wf-sub");
      if (wfSub) wfSub.textContent = `${d.ref_code} · total recovery + EPR = ${inr(denom)}`;
      const wfRows = [
        ["Gross recovery (resale / floor)", inr(d.total_gross_inr), (100 * d.total_gross_inr) / denom, "", pctOf(d.total_gross_inr), ""],
        ["CPCB EPR credits", d.include_epr ? `+${inr(eprVal)}` : "₹0", (100 * eprVal) / denom, "blue", d.include_epr ? pctOf(eprVal) : "off", ""],
        ["Refurbishment", `−${inr(d.total_refurb_inr)}`, (100 * d.total_refurb_inr) / denom, "neg", pctOf(d.total_refurb_inr), ""],
        ["Wipe & hazard handling", `−${inr(d.total_wipe_inr + d.total_hazard_inr)}`, (100 * (d.total_wipe_inr + d.total_hazard_inr)) / denom, "amber", pctOf(d.total_wipe_inr + d.total_hazard_inr), ""],
        ["Multi-site pickup freight", `−${inr(d.total_logistics_inr)}`, (100 * d.total_logistics_inr) / denom, "amber", pctOf(d.total_logistics_inr), ""],
        ["Break-even max bid", inr(d.max_break_even_inr), (100 * Math.max(0, d.max_break_even_inr)) / denom, "slate", pctOf(d.max_break_even_inr), "wf-sub"],
        [`Selected bid (${d.bid_mode})`, inr(d.active_bid_inr), (100 * Math.max(0, d.active_bid_inr)) / denom, "", pctOf(d.active_bid_inr), "wf-final"],
      ];
      wf.replaceChildren(
        el("table", { className: "wf-table" },
          el("tbody", {},
            ...wfRows.map(([lbl, amt, pct, cls, share, trCls]) =>
              el("tr", { className: trCls },
                el("td", { textContent: lbl }),
                el("td", { className: "wf-bar-cell" },
                  el("div", { className: "bar-track", style: "height:7px;" },
                    el("div", { className: "bar-fill " + cls, style: `width:${pct > 0 ? Math.max(1.5, Math.min(100, pct)) : 0}%` })
                  )
                ),
                el("td", { className: "tr mut num", style: "font-size:11.5px;width:54px;", textContent: share }),
                el("td", { className: "tr num", style: "font-weight:650;white-space:nowrap;", textContent: amt })
              )
            )
          )
        )
      );
      const maxKg = Math.max(...(d.sites || []).map(s => s.kg), 1);
      $("ov-sites-meta").textContent = `${plural(d.sites.length, "site")} · ${Number(d.total_mass_kg).toLocaleString("en-IN")} kg`;
      sb.replaceChildren(...(d.sites || []).map(s => {
        const ratePerKg = s.kg > 0 ? (s.cost_mid_inr / s.kg).toFixed(1) : "0.0";
        const modeTag = s.mode === "b2b_ptl" ? "Surface PTL" : "Porter NCR";
        return el("div", { className: "bar-row" },
          el("div", { className: "bar-head" },
            el("span", {},
              el("b", { textContent: s.site }),
              el("span", { className: "tag " + (s.mode === "b2b_ptl" ? "blue" : "slate"), style: "margin-left:6px;font-size:10px;padding:1px 6px;", textContent: modeTag }),
              el("div", { className: "mut", style: "font-size:11px;", textContent: `${Number(s.distance_km).toLocaleString("en-IN")} km · ₹${ratePerKg}/kg · ${s.vehicle}` })
            ),
            el("b", { className: "num", style: "white-space:nowrap;", textContent: `${Number(s.kg).toLocaleString("en-IN")} kg · ${inr(s.cost_mid_inr)}` })
          ),
          el("div", { className: "bar-track" },
            el("div", { className: "bar-fill " + (s.mode === "b2b_ptl" ? "blue" : ""), style: `width:${Math.max(2, Math.min(100, (100 * s.kg) / maxKg))}%` })
          )
        );
      }));
    }
  }

  async function loadOverview() {
    try {
      const r = await fetch("/api/overview", { headers: authHeaders() });
      if (r.ok) {
        overviewData = await r.json();
        renderOverview();
      }
    } catch {}
  }

  async function loadDealsList() {
    const box = $("deals-list");
    try {
      const r = await fetch("/api/deals", { headers: authHeaders() });
      allDeals = r.ok ? await r.json() : [];
      if (box) {
        box.replaceChildren(...allDeals.map(d =>
          el("button", {
            type: "button",
            className: "deal-pill" + (activeDeal && activeDeal.id === d.id ? " on" : ""),
            onclick: () => openDeal(d.id),
          },
            el("b", { textContent: d.ref_code }),
            el("span", { className: "ellipsis", title: d.title, textContent: d.title }),
            el("span", { className: "tag dot " + (d.status === "won" || d.status === "closed" ? "" : "slate"), textContent: d.status.replace(/_/g, " ") })
          )
        ));
      }
      renderOverview();
    } catch {}
  }

  function syncStaffBadge(connected) {
    const side = $("staff-mode-label");
    if (side) side.textContent = connected ? "Staff" : "Demo";
    const badge = $("admin-state-badge");
    if (badge) {
      badge.textContent = connected ? "Connected" : "Read-only demo";
      badge.className = connected ? "tag dot" : "tag slate dot";
    }
  }

  async function ensureDemoAndBoot() {
    const savedTok = sessionStorage.getItem("reway_admin_tok") || "";
    if (savedTok && $("admin-token")) {
      $("admin-token").value = savedTok;
    }
    try {
      const r = await fetch("/api/deals", { headers: authHeaders() });
      allDeals = r.ok ? await r.json() : [];
      if (!allDeals.length) {
        const dr = await fetch("/api/deals/demo", { method: "POST" });
        if (dr.ok) {
          activeDeal = await dr.json();
          allDeals = [activeDeal];
        }
      } else {
        const full = await fetch(`/api/deals/${encodeURIComponent(allDeals[0].id)}`, { headers: authHeaders() });
        if (full.ok) activeDeal = await full.json();
      }
      syncStaffBadge(Boolean(savedTok && allDeals.some(d => !d.is_demo)));
      renderDeal();
      loadDealsList();
    } catch {}
    await loadOverview();
    loadAdminEpr();
    if (new URLSearchParams(window.location.search).get("q")) setMode("quick");
    else setMode("overview");
  }

  async function loadDemoDeal(reset = false) {
    $("btn-load-demo").disabled = true;
    $("rfq-status").textContent = "Loading sample tender…";
    try {
      const r = await fetch("/api/deals/demo" + (reset ? "?reset=true" : ""), { method: "POST" });
      if (!r.ok) throw new Error("Failed to load sample.");
      activeDeal = await r.json();
      $("rfq-status").textContent = "";
      renderDeal();
      await loadDealsList();
      await loadOverview();
      setMode("desk");
    } catch (e) {
      $("rfq-status").textContent = e.message;
    } finally {
      $("btn-load-demo").disabled = false;
    }
  }

  async function openDeal(id) {
    const r = await fetch(`/api/deals/${encodeURIComponent(id)}`, { headers: authHeaders() });
    if (!r.ok) { $("rfq-status").textContent = "Connect admin token in Settings to open private deals."; return; }
    activeDeal = await r.json();
    renderDeal();
    loadDealsList();
    setMode("desk");
  }

  function kpi(label, val, sub = "") {
    return el("div", { className: "kpi" },
      el("div", { className: "kpi-top" }, el("span", { textContent: label })),
      el("b", { className: "num", textContent: val }),
      sub ? el("small", { textContent: sub }) : ""
    );
  }

  function renderTierCard(id, bidVal, maxBe, denom) {
    const card = $(id);
    if (!card) return;
    const profit = maxBe - bidVal;
    const pct = denom > 0 ? ((100 * profit) / denom).toFixed(1) : "0.0";
    const valNode = card.querySelector("[data-val]");
    const subNode = card.querySelector("[data-sub]");
    if (valNode) valNode.textContent = inr(bidVal);
    if (subNode) subNode.textContent = `Profit ${inr(profit)} · ${pct}% of recovery`;
  }

  function renderDeal() {
    if (!activeDeal) {
      $("deal-empty").classList.remove("hidden");
      $("deal-workspace").classList.add("hidden");
      return;
    }
    $("deal-empty").classList.add("hidden");
    $("deal-workspace").classList.remove("hidden");
    setLinesDirty(false);

    const d = activeDeal;
    const eprVal = d.include_epr ? d.total_epr_inr : 0;
    const grossTotal = d.total_gross_inr + eprVal;
    const projProfit = d.max_break_even_inr - d.active_bid_inr;
    const projMarginPct = grossTotal > 0 ? Math.round(1000 * projProfit / grossTotal) / 10 : 0;

    $("d-deal-heading").replaceChildren(
      el("h2", { textContent: d.title }),
      el("span", { className: "tag mono slate", textContent: d.ref_code }),
      el("span", { className: "tag dot " + (d.status === "won" || d.status === "closed" ? "" : (d.status === "lost" ? "hz" : "slate")), textContent: d.status.replace(/_/g, " ") }),
      d.is_demo ? el("span", { className: "tag slate", textContent: "Sample" }) : ""
    );

    $("d-bid-val").textContent = inr(d.active_bid_inr);
    $("d-profit").textContent = `Projected profit ${inr(projProfit)} (${projMarginPct}% of recovery)`;
    $("d-meta").textContent = `${plural(d.total_units, "unit")} · ${Number(d.total_mass_kg).toLocaleString("en-IN")} kg · ${plural(d.sites.length, "site")}`;
    const refPill = $("active-ref-pill");
    if (refPill && (currentMode === "desk" || currentMode === "audit" || currentMode === "actuals")) {
      refPill.classList.remove("hidden");
      refPill.textContent = d.ref_code;
    }

    renderTierCard("tier-agg", d.bid_aggressive_inr ?? d.active_bid_inr, d.max_break_even_inr, grossTotal);
    renderTierCard("tier-tgt", d.bid_target_inr ?? d.active_bid_inr, d.max_break_even_inr, grossTotal);
    renderTierCard("tier-safe", d.bid_safe_inr ?? d.active_bid_inr, d.max_break_even_inr, grossTotal);

    $("d-status-sel").value = d.status;
    $("d-epr-toggle").checked = Boolean(d.include_epr);
    $("d-epr-mode").value = d.epr_mode || "active";
    $("d-wipe-mode").value = d.wipe_mode;
    document.querySelectorAll(".tier-card").forEach(btn => {
      btn.classList.toggle("on", btn.getAttribute("data-tier") === d.bid_mode);
    });

    $("exp-xlsx").href = `/api/deals/${d.id}/export/buyer.xlsx`;
    $("exp-prop").href = `/api/deals/${d.id}/export/proposal.pdf`;
    $("exp-memo").href = `/api/deals/${d.id}/export/memo.pdf`;
    $("exp-brsr").href = `/api/deals/${d.id}/export/brsr.csv`;
    $("exp-wipe-sample").href = `/api/deals/${d.id}/sample-wipe.csv`;

    [["exp-xlsx", `bid-${d.ref_code}.xlsx`], ["exp-prop", `proposal-${d.ref_code}.pdf`],
     ["exp-memo", `memo-${d.ref_code}.pdf`], ["exp-brsr", `brsr-${d.ref_code}.csv`]].forEach(([id, fname]) => {
      const a = $(id);
      a.onclick = async ev => {
        if (d.is_demo) return;
        ev.preventDefault();
        const r = await fetch(a.href, { headers: authHeaders() });
        if (!r.ok) { $("rfq-status").textContent = "Connect admin token in Settings."; return; }
        const blob = await r.blob();
        const u = URL.createObjectURL(blob);
        const link = el("a", { href: u, download: fname });
        document.body.append(link); link.click(); link.remove();
        setTimeout(() => URL.revokeObjectURL(u), 2000);
      };
    });

    $("d-kpis").replaceChildren(
      kpi("Gross recovery", inr(d.total_gross_inr), "Resale or floor"),
      kpi("CPCB EPR", d.include_epr ? inr(eprVal) : "₹0", d.include_epr ? `${d.epr_mode || "active"} band` : "Excluded"),
      kpi("Refurbishment", inr(-d.total_refurb_inr)),
      kpi("Wipe & hazard", inr(-(d.total_wipe_inr + d.total_hazard_inr)), `${d.wipe_mode} mode`),
      kpi("Freight", inr(-d.total_logistics_inr), plural(d.sites.length, "route")),
      kpi("Break-even max", inr(d.max_break_even_inr), "Before profit margin")
    );

    $("d-warnings").replaceChildren(...(d.warnings || []).map(w =>
      el("div", { className: "note warn" }, el("span", { textContent: w }))
    ));

    const maxAbsProf = Math.max(...(d.stress || []).map(sc => Math.abs(sc.profit_inr || 0)), 1);
    const tierCap = d.bid_mode ? d.bid_mode.charAt(0).toUpperCase() + d.bid_mode.slice(1) : "Selected";
    $("d-stress").replaceChildren(...(d.stress || []).map(sc => {
      const pct = Math.max(2, Math.min(100, (100 * Math.abs(sc.profit_inr || 0)) / maxAbsProf));
      const label = String(sc.scenario || "").startsWith("Base Case (") ? `Base Case (${tierCap} Bid)` : sc.scenario;
      return el("div", { className: "stress-card" + (sc.negative ? " neg" : "") },
        el("div", { className: "stress-head" },
          el("b", { textContent: label }),
          el("b", { className: "num", style: `color:${sc.negative ? "var(--red)" : "var(--brand)"}`, textContent: inr(sc.profit_inr) })
        ),
        el("div", { className: "bar-track", style: "height:6px;margin-bottom:5px;" },
          el("div", { className: "bar-fill " + (sc.negative ? "neg" : ""), style: `width:${pct}%` })
        ),
        el("div", { className: "mut", style: "font-size:11.5px;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;" },
          el("span", { textContent: sc.note || "" }),
          sc.impact_inr ? el("span", { className: "num", textContent: `Shock: ${inr(sc.impact_inr)}` }) : ""
        )
      );
    }));

    $("d-sites").replaceChildren(...(d.sites || []).map(s =>
      el("div", { className: "ticket-row" },
        el("div", {},
          el("div", { style: "display:flex;align-items:center;gap:6px;flex-wrap:wrap;" },
            el("b", { textContent: s.site }),
            el("span", { className: "tag " + (s.mode === "b2b_ptl" ? "blue" : "slate"), textContent: s.vehicle })
          ),
          el("div", { className: "mut", style: "font-size:11.5px;margin-top:2px;", textContent: `${Number(s.kg).toLocaleString("en-IN")} kg · ${Number(s.distance_km).toLocaleString("en-IN")} km → Rajender Nagar HQ` })
        ),
        el("b", { className: "num", textContent: inr(s.cost_mid_inr) })
      )
    ));

    $("d-lines-msg").textContent = "";
    let footQty = 0, footKg = 0, footGross = 0, footEpr = 0, footCosts = 0, footBidTotal = 0;
    $("d-lines").replaceChildren(...(d.lines || []).map(ln => {
      const costs = ln.refurb_cost_inr + ln.wipe_cost_inr + ln.hazard_cost_inr + ln.freight_alloc_inr;
      const lineBidTot = ln.bid_unit_inr * ln.qty;
      footQty += ln.qty;
      footKg += Number(ln.total_kg || 0);
      footGross += ln.gross_used_inr;
      footEpr += ln.epr_inr;
      footCosts += costs;
      footBidTotal += lineBidTot;

      const chips = el("div", { className: "cost-chips" });
      if (ln.refurb_cost_inr > 0) chips.append(el("span", { className: "cost-chip", textContent: `Refurb ${shortAmt(ln.refurb_cost_inr)}` }));
      if (ln.wipe_cost_inr > 0) chips.append(el("span", { className: "cost-chip", textContent: `Wipe ${shortAmt(ln.wipe_cost_inr)}` }));
      if (ln.hazard_cost_inr > 0) chips.append(el("span", { className: "cost-chip", textContent: `Hz ${shortAmt(ln.hazard_cost_inr)}` }));
      if (ln.freight_alloc_inr > 0) chips.append(el("span", { className: "cost-chip", textContent: `Frt ${shortAmt(ln.freight_alloc_inr)}` }));

      const flags = el("div", { style: "display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end;margin-top:4px;" });
      (ln.risk_flags || []).forEach(f => {
        const cls = (f.includes("bios") || f.includes("unrecognized") || f.includes("review_required")) ? "hz" : "amb";
        flags.append(el("span", { className: "tag " + cls, textContent: f.replace(/_/g, " ") }));
      });

      const catSel = el("select", { style: "font-weight:600;color:var(--ink);" });
      Object.entries(catMap).forEach(([k, v]) => catSel.append(el("option", { value: k, textContent: v, selected: k === ln.category })));
      const modelInp = el("input", { type: "text", className: "cell-model", value: ln.model || "", placeholder: "Add model / spec", style: "margin-top:2px;" });
      const siteInp = el("input", { type: "text", value: ln.site || "" });
      const qtyInp = el("input", { type: "number", min: 1, max: 10000, value: ln.qty, className: "num tr", style: "width:60px;" });
      const condSel = el("select", {});
      [["working", "Working"], ["damaged", "Damaged"], ["unknown", "Unknown"]].forEach(([v, t]) => condSel.append(el("option", { value: v, textContent: t, selected: v === ln.condition })));
      const ageSel = el("select", { className: "mut", style: "margin-top:2px;font-size:11.5px;" });
      [["unknown", "Age: —"], ["lt3", "<3 yrs"], ["3to6", "3–6 yrs"], ["gt6", ">6 yrs"]].forEach(([v, t]) => ageSel.append(el("option", { value: v, textContent: t, selected: v === ln.age_band })));

      [catSel, modelInp, siteInp, qtyInp, condSel, ageSel].forEach(ctrl => {
        ctrl.addEventListener("change", () => setLinesDirty(true));
        if (ctrl.tagName === "INPUT") ctrl.addEventListener("input", () => setLinesDirty(true));
      });

      const tr = el("tr", {},
        el("td", { className: "top" }, catSel, modelInp, el("div", { className: "mut", style: "font-size:11px;padding-left:6px;margin-top:2px;", textContent: ln.source_note })),
        el("td", { className: "top" }, siteInp, el("div", { className: "mut", style: "font-size:11px;padding-left:6px;margin-top:2px;", textContent: `${Number(ln.total_kg || 0).toFixed(1)} kg` })),
        el("td", { className: "top tr" }, qtyInp),
        el("td", { className: "top" }, condSel, ageSel),
        el("td", { className: "top tr num" },
          el("div", { style: "font-weight:620;", textContent: inr(ln.gross_used_inr) }),
          el("div", { className: "mut", style: "font-size:11px;", textContent: `EPR ${inr(ln.epr_inr)}` })
        ),
        el("td", { className: "top tr num" },
          el("div", { style: "font-weight:600;", textContent: inr(costs) }),
          chips
        ),
        el("td", { className: "top tr" },
          el("div", { className: "num", style: "font-weight:720;font-size:13.5px;", textContent: inr(ln.bid_unit_inr) }),
          el("div", { className: "mut num", style: "font-size:11px;", textContent: `Line ${inr(lineBidTot)}` }),
          flags
        )
      );
      tr._searchText = `${ln.label || ""} ${catMap[ln.category] || ""} ${ln.model || ""} ${ln.site || ""} ${ln.source_note || ""}`.toLowerCase();
      tr._flags = ln.risk_flags || [];
      tr._category = ln.category;
      tr._getUpdate = () => ({
        id: ln.id,
        category: catSel.value,
        model: modelInp.value.trim(),
        site: siteInp.value.trim() || "New Delhi",
        qty: Math.max(1, parseInt(qtyInp.value) || 1),
        condition: condSel.value,
        age_band: ageSel.value,
      });
      return tr;
    }));
    const foot = $("d-lines-foot");
    if (foot) {
      foot.replaceChildren(
        el("tr", {},
          el("td", { textContent: `Total (${plural((d.lines || []).length, "line")})` }),
          el("td", { className: "mut num", textContent: `${footKg.toFixed(1)} kg` }),
          el("td", { className: "tr num", textContent: String(footQty) }),
          el("td", {}),
          el("td", { className: "tr num" },
            el("div", { textContent: inr(footGross) }),
            el("div", { className: "mut", style: "font-size:11px;font-weight:500;", textContent: `EPR ${inr(footEpr)}` })
          ),
          el("td", { className: "tr num", textContent: inr(footCosts) }),
          el("td", { className: "tr num", textContent: inr(footBidTotal) })
        )
      );
    }
    applyLineFilters();

    const catSelAct = $("act-cat");
    if (catSelAct) {
      const uniq = [...new Map((d.lines || []).map(l => [l.category, l.label])).entries()];
      catSelAct.replaceChildren(...uniq.map(([k, v]) => el("option", { value: k, textContent: v })));
    }
  }

  function applyLineFilters() {
    const q = ($("d-lines-search") ? $("d-lines-search").value.trim().toLowerCase() : "");
    [...$("d-lines").children].forEach(tr => {
      const txtOk = !q || (tr._searchText || "").includes(q);
      const flags = tr._flags || [];
      let flagOk = true;
      if (lineFilter === "flagged") flagOk = flags.length > 0 || tr._category === "review_required";
      else if (lineFilter === "review_required") flagOk = tr._category === "review_required";
      else if (lineFilter !== "all") flagOk = flags.includes(lineFilter);
      tr.classList.toggle("hidden", !(txtOk && flagOk));
    });
  }
  if ($("d-lines-search")) $("d-lines-search").addEventListener("input", applyLineFilters);
  document.querySelectorAll("#d-lines-filters .filter-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      lineFilter = btn.getAttribute("data-lf") || "all";
      document.querySelectorAll("#d-lines-filters .filter-tab").forEach(b => b.classList.toggle("on", b === btn));
      applyLineFilters();
    });
  });

  async function updateDealConfig(patch) {
    if (!activeDeal) return;
    const r = await fetch(`/api/deals/${activeDeal.id}/config`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(patch),
    });
    if (!r.ok) { $("rfq-status").textContent = "Connect admin token in Settings."; return; }
    activeDeal = await r.json();
    renderDeal();
    await loadDealsList();
    await loadOverview();
  }

  document.querySelectorAll(".tier-card").forEach(btn => {
    btn.addEventListener("click", () => updateDealConfig({ bid_mode: btn.getAttribute("data-tier") }));
  });
  $("d-epr-toggle").addEventListener("change", e => updateDealConfig({ include_epr: e.target.checked }));
  $("d-epr-mode").addEventListener("change", e => updateDealConfig({ epr_mode: e.target.value }));
  $("d-wipe-mode").addEventListener("change", e => updateDealConfig({ wipe_mode: e.target.value }));
  $("btn-save-lines").addEventListener("click", async () => {
    if (!activeDeal) return;
    const updates = [...$("d-lines").children].filter(tr => tr._getUpdate).map(tr => tr._getUpdate());
    $("d-lines-msg").textContent = "Repricing…";
    await updateDealConfig({ line_updates: updates });
    $("d-lines-msg").textContent = "Updated.";
  });
  $("d-status-sel").addEventListener("change", async e => {
    if (!activeDeal) return;
    const r = await fetch(`/api/deals/${activeDeal.id}/status`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ status: e.target.value }),
    });
    if (r.ok) { activeDeal = await r.json(); renderDeal(); await loadDealsList(); await loadOverview(); }
  });

  $("btn-load-demo").addEventListener("click", () => loadDemoDeal(false));
  $("btn-load-demo-empty").addEventListener("click", () => loadDemoDeal(false));
  $("btn-go-audit").addEventListener("click", () => setMode("audit"));

  $("btn-upload-rfq").addEventListener("click", () => $("rfq-file").click());
  $("btn-upload-rfq-empty").addEventListener("click", () => $("rfq-file").click());
  $("rfq-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    fd.append("title", f.name.replace(/\.(xlsx|xlsm|csv)$/i, ""));
    $("rfq-status").textContent = "Parsing RFQ workbook…";
    try {
      const r = await fetch("/api/deals/upload", { method: "POST", headers: authHeaders(), body: fd });
      const j = await r.json();
      if (r.status === 403) throw new Error("Connect admin token in Settings to upload private RFQs.");
      if (!r.ok) throw new Error(j.detail || "Upload failed.");
      activeDeal = j;
      $("rfq-status").textContent = "";
      renderDeal();
      await loadDealsList();
      await loadOverview();
      setMode("desk");
    } catch (err) {
      $("rfq-status").textContent = err.message;
    }
    e.target.value = "";
  });

  /* ---------- Compliance ---------- */
  function syncWbNet() {
    const g = parseFloat($("wb-gross").value);
    const t = parseFloat($("wb-tare").value);
    const hint = $("wb-net-hint");
    if (!Number.isNaN(g) && !Number.isNaN(t) && g >= t && g > 0) {
      const net = Math.round((g - t) * 10) / 10;
      $("wb-net").value = String(net);
      if (hint) hint.textContent = `Auto-calculated: ${g} − ${t} = ${net} kg`;
    } else if (hint) {
      hint.textContent = "";
    }
  }
  $("wb-gross").addEventListener("input", syncWbNet);
  $("wb-tare").addEventListener("input", syncWbNet);

  async function loadAudit() {
    if (!activeDeal) return;
    const r = await fetch(`/api/deals/${activeDeal.id}/audit`, { headers: authHeaders() });
    if (!r.ok) return;
    activeAudit = await r.json();
    const rec = activeAudit.reconciliation;

    $("aud-kpis").replaceChildren(
      kpi("Expected assets", String(rec.expected_assets), `${rec.data_bearing_count} data-bearing`),
      kpi("Sanitized", `${rec.sanitized_count}/${rec.data_bearing_count}`, rec.dpdp_ready ? "DPDP ready" : `${rec.pending_wipe_count} pending`),
      kpi("Weighbridge", rec.slip_count ? `${Number(rec.weighbridge_net_kg).toLocaleString("en-IN")} kg` : "—", rec.weight_variance_pct == null ? `Est. ${rec.expected_kg} kg` : `${rec.weight_variance_pct > 0 ? "+" : ""}${rec.weight_variance_pct}% vs est.`),
      kpi("Audit chain", rec.chain.valid ? "Verified" : "Check required", plural(rec.chain.count, "logged event"))
    );

    const meter = $("aud-recon-meter");
    if (meter) {
      const denom = Math.max(rec.data_bearing_count || 0, 1);
      const donePct = rec.data_bearing_count ? (100 * rec.sanitized_count) / denom : 100;
      const pendPct = Math.max(0, 100 - donePct);
      meter.replaceChildren(
        el("div", { className: "bar-head", style: "margin-bottom:4px;" },
          el("span", { style: "font-weight:600;", textContent: "Sanitization progress" }),
          el("span", { className: "num mut", textContent: `${Math.round(donePct)}% complete (${rec.sanitized_count} of ${rec.data_bearing_count})` })
        ),
        el("div", { className: "recon-bar" },
          el("i", { style: `width:${donePct}%;background:var(--brand-2);` }),
          pendPct > 0 ? el("i", { style: `width:${pendPct}%;background:#f59e0b;` }) : ""
        )
      );
    }

    const warnBox = $("aud-alerts");
    warnBox.replaceChildren();
    if (rec.pending_wipe_count > 0) {
      warnBox.append(el("div", { className: "note warn" },
        el("span", { textContent: `${rec.pending_wipe_count} drive(s) pending wipe or shred: ${rec.pending_serials.slice(0, 6).join(", ")}${rec.pending_serials.length > 6 ? "…" : ""}` })));
    }
    if (rec.weight_flag) {
      warnBox.append(el("div", { className: "note warn" },
        el("span", { textContent: `Weighbridge variance (${rec.weight_variance_pct}%) exceeds ±10% tolerance.` })));
    }

    $("wb-slips").replaceChildren(...(activeAudit.slips.length ? activeAudit.slips.map(sl =>
      el("div", { className: "ticket-row" },
        el("div", {},
          el("b", { textContent: `${sl.slip_no || "Slip"}` }),
          el("div", { className: "mut", style: "font-size:11.5px;", textContent: `${sl.site || "—"} · Gross ${sl.gross_kg} kg − Tare ${sl.tare_kg} kg` })
        ),
        el("b", { className: "num", textContent: `${Number(sl.net_kg).toLocaleString("en-IN")} kg` })
      )
    ) : [el("div", { className: "mut", style: "font-size:12px;", textContent: "No weighbridge slips recorded yet." })]));

    $("aud-certs").replaceChildren(...(activeAudit.certificates.length ? activeAudit.certificates.map(c =>
      el("div", { className: "ticket-row" },
        el("div", {},
          el("b", { textContent: c.batch_no }),
          el("div", { className: "mut mono", textContent: `${c.cert_type} · ${c.sha256_hash.slice(0, 12)}…` })
        ),
        el("div", { style: "display:flex;gap:6px;" },
          el("a", { href: `/verify/${c.id}`, target: "_blank", rel: "noopener noreferrer", className: "btn ghost sm", textContent: "Verify ↗" }),
          el("a", { href: `/api/certificates/${c.id}/pdf`, className: "btn sec sm", textContent: "PDF" })
        )
      )
    ) : [el("div", { className: "mut", textContent: "No certificates issued yet." })]));

    await loadAssets();
  }

  function renderAssetsTable() {
    const q = ($("as-search") ? $("as-search").value.trim().toLowerCase() : "");
    const filtered = !q ? allAuditAssets : allAuditAssets.filter(a => {
      const cat = catMap[a.category] || a.category || "";
      return `${a.serial_no} ${a.drive_serial || ""} ${cat} ${a.site || ""} ${a.status || ""}`.toLowerCase().includes(q);
    });
    const total = filtered.length;
    const totalPages = Math.max(1, Math.ceil(total / ASSET_PAGE_SIZE));
    assetPage = Math.max(1, Math.min(assetPage, totalPages));
    const start = (assetPage - 1) * ASSET_PAGE_SIZE;
    const pageRows = filtered.slice(start, start + ASSET_PAGE_SIZE);

    const lbl = $("as-count-label");
    if (lbl) lbl.textContent = total ? `Showing ${start + 1}–${Math.min(start + ASSET_PAGE_SIZE, total)} of ${total}` : "0 matching assets";

    $("aud-assets").replaceChildren(...(pageRows.length ? pageRows.map(a => {
      const tagCls = (a.status === "wiped" || a.status === "shredded") ? "" : (a.status === "missing" ? "hz" : (a.status === "expected" ? "slate" : "blue"));
      return el("tr", {},
        el("td", { className: "mono", textContent: a.serial_no }),
        el("td", { className: "mono mut", textContent: a.drive_serial || "—" }),
        el("td", { textContent: catMap[a.category] || a.category }),
        el("td", { textContent: a.site }),
        el("td", {}, el("span", { className: "tag dot " + tagCls, textContent: a.status.replace(/_/g, " ") })),
        el("td", { className: "mut mono", textContent: a.wipe_report_ref || "—" }),
        el("td", { className: "tr" },
          a.status !== "wiped" && a.status !== "shredded"
            ? el("button", {
                type: "button", className: "ghost sm", textContent: "Mark shredded",
                onclick: async () => {
                  await fetch(`/api/deals/${activeDeal.id}/assets/shred`, {
                    method: "POST", headers: { "Content-Type": "application/json", ...authHeaders() },
                    body: JSON.stringify({ serial_no: a.serial_no, ref: "SHR-" + a.serial_no.slice(-4) }),
                  });
                  loadAudit();
                }
              })
            : ""
        )
      );
    }) : [el("tr", {}, el("td", { colSpan: 7, className: "mut tc", style: "padding:22px;", textContent: "No assets match this filter." }))]));

    const pager = $("aud-pager");
    if (pager) {
      pager.replaceChildren(
        el("span", { textContent: `Page ${assetPage} of ${totalPages}` }),
        el("div", { className: "pager-btns" },
          el("button", {
            type: "button", className: "sec sm", textContent: "← Prev", disabled: assetPage <= 1,
            onclick: () => { assetPage--; renderAssetsTable(); }
          }),
          el("button", {
            type: "button", className: "sec sm", textContent: "Next →", disabled: assetPage >= totalPages,
            onclick: () => { assetPage++; renderAssetsTable(); }
          })
        )
      );
    }
  }

  async function loadAssets() {
    if (!activeDeal) return;
    const r = await fetch(`/api/deals/${activeDeal.id}/assets${assetFilter ? "?status=" + assetFilter : ""}`, { headers: authHeaders() });
    if (!r.ok) return;
    allAuditAssets = await r.json();
    assetPage = 1;
    renderAssetsTable();
  }

  if ($("as-search")) $("as-search").addEventListener("input", () => { assetPage = 1; renderAssetsTable(); });

  document.querySelectorAll("#asset-filters .filter-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      assetFilter = btn.getAttribute("data-af") || "";
      document.querySelectorAll("#asset-filters .filter-tab").forEach(b => b.classList.toggle("on", b === btn));
      loadAssets();
    });
  });

  $("btn-wipe-upload").addEventListener("click", () => $("wipe-file").click());
  $("wipe-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f || !activeDeal) return;
    const fd = new FormData();
    fd.append("file", f);
    const r = await fetch(`/api/deals/${activeDeal.id}/wipe-log`, { method: "POST", headers: authHeaders(), body: fd });
    const j = await r.json();
    $("aud-msg").textContent = r.ok ? `Matched ${j.matched}, failed ${j.failed}, unmatched ${j.unmatched_count}.` : (j.detail || "Upload failed.");
    e.target.value = "";
    loadAudit();
  });

  $("btn-run-sample-wipe").addEventListener("click", async () => {
    if (!activeDeal) return;
    const csvRes = await fetch(`/api/deals/${activeDeal.id}/sample-wipe.csv`, { headers: authHeaders() });
    const blob = await csvRes.blob();
    const fd = new FormData();
    fd.append("file", blob, "wipe-sample.csv");
    const r = await fetch(`/api/deals/${activeDeal.id}/wipe-log`, { method: "POST", headers: authHeaders(), body: fd });
    const j = await r.json();
    $("aud-msg").textContent = r.ok ? `Sample wipe loaded: matched ${j.matched} (2 drives intentionally left pending).` : (j.detail || "Failed.");
    loadAudit();
  });

  $("btn-wb-ocr").addEventListener("click", () => $("wb-file").click());
  $("wb-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f || !activeDeal) return;
    $("wb-ocr-msg").textContent = "Reading slip photo…";
    const fd = new FormData();
    fd.append("file", f);
    try {
      const r = await fetch(`/api/deals/${activeDeal.id}/weighbridge/ocr`, { method: "POST", headers: authHeaders(), body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Could not read slip.");
      if (j.slip_no) $("wb-slip").value = j.slip_no;
      if (j.gross_kg) $("wb-gross").value = j.gross_kg;
      if (j.tare_kg) $("wb-tare").value = j.tare_kg;
      if (j.net_kg) $("wb-net").value = j.net_kg;
      else syncWbNet();
      $("wb-ocr-msg").textContent = `Extracted ${j.slip_no || "slip"} · ${j.net_kg || $("wb-net").value || "—"} kg`;
    } catch (err) {
      $("wb-ocr-msg").textContent = err.message;
    }
    e.target.value = "";
  });

  $("btn-as-add").addEventListener("click", async () => {
    if (!activeDeal) return;
    const serial = $("as-serial").value.trim();
    if (!serial) { $("aud-msg").textContent = "Enter a serial number first."; return; }
    const r = await fetch(`/api/deals/${activeDeal.id}/assets`, {
      method: "POST", headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        serial_no: serial,
        drive_serial: $("as-drive").value.trim(),
        category: $("as-cat").value || "laptop",
        site: $("as-site").value.trim() || "New Delhi",
        status: $("as-status").value || "picked_up",
      }),
    });
    const j = await r.json();
    $("aud-msg").textContent = r.ok ? `Saved asset ${j.serial_no}.` : (j.detail || "Failed.");
    if (r.ok) { $("as-serial").value = ""; $("as-drive").value = ""; }
    loadAudit();
  });

  $("btn-wb-add").addEventListener("click", async () => {
    if (!activeDeal) return;
    const gross = parseFloat($("wb-gross").value) || 0;
    const tare = parseFloat($("wb-tare").value) || 0;
    const net = parseFloat($("wb-net").value) || (gross > tare ? Math.round((gross - tare) * 10) / 10 : 0);
    const body = {
      site: $("wb-site").value.trim() || "New Delhi HQ",
      slip_no: $("wb-slip").value.trim() || "WB-1001",
      gross_kg: gross,
      tare_kg: tare,
      net_kg: net,
    };
    const r = await fetch(`/api/deals/${activeDeal.id}/weighbridge`, {
      method: "POST", headers: { "Content-Type": "application/json", ...authHeaders() }, body: JSON.stringify(body),
    });
    const j = await r.json();
    $("aud-msg").textContent = r.ok ? `Saved slip ${j.slip_no} (${j.net_kg} kg).` : (j.detail || "Failed.");
    if (r.ok) { $("wb-slip").value = ""; $("wb-gross").value = ""; $("wb-tare").value = ""; $("wb-net").value = ""; $("wb-net-hint").textContent = ""; }
    loadAudit();
  });

  document.querySelectorAll("[data-issue-cert]").forEach(btn => {
    btn.addEventListener("click", async () => {
      if (!activeDeal) return;
      const r = await fetch(`/api/deals/${activeDeal.id}/certificates`, {
        method: "POST", headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ cert_type: btn.getAttribute("data-issue-cert") }),
      });
      const j = await r.json();
      $("aud-msg").textContent = r.ok ? `Issued ${j.batch_no}.` : (j.detail || "Failed.");
      loadAudit();
    });
  });

  /* ---------- Actuals ---------- */
  function syncActPreview() {
    const rev = parseFloat($("act-rev").value) || 0;
    const log = parseFloat($("act-log").value) || 0;
    const wipe = parseFloat($("act-wipe").value) || 0;
    const net = rev - log - wipe;
    const pill = $("act-preview");
    if (!pill) return;
    pill.textContent = `Net actual: ${inr(net)}`;
    pill.className = "tag num " + (rev === 0 && log === 0 && wipe === 0 ? "slate" : (net < 0 ? "hz" : ""));
  }
  ["act-rev", "act-log", "act-wipe"].forEach(id => {
    if ($(id)) $(id).addEventListener("input", syncActPreview);
  });

  document.querySelectorAll("#cal-scope .filter-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      calScope = btn.getAttribute("data-scope") || "deal";
      document.querySelectorAll("#cal-scope .filter-tab").forEach(b => b.classList.toggle("on", b === btn));
      loadActuals();
    });
  });

  async function loadActuals() {
    const url = calScope === "all" ? "/api/calibration" : (activeDeal ? `/api/deals/${activeDeal.id}/actuals` : "");
    if (!url) {
      $("act-kpis").replaceChildren();
      $("act-bars").replaceChildren(el("div", { className: "mut", textContent: "Select a deal or switch to All deals." }));
      $("act-rows").replaceChildren();
      $("act-sugg").replaceChildren();
      return;
    }
    const r = await fetch(url, { headers: authHeaders() });
    if (r.status === 403) {
      $("act-msg").textContent = "Connect admin token in Settings to view All deals calibration.";
      $("act-bars").replaceChildren(el("div", { className: "mut", textContent: "Admin token required for All deals view." }));
      return;
    }
    if (!r.ok) return;
    const rep = await r.json();
    const s = rep.summary;
    $("act-kpis").replaceChildren(
      kpi("Entries", String(s.records)),
      kpi("Bid total", inr(s.total_bid_inr)),
      kpi("Gross realized", inr(s.total_realized_inr)),
      kpi("Net margin", inr(s.net_margin_inr), `${s.margin_pct}% of realized`)
    );
    $("act-sugg").replaceChildren(...(rep.suggestions || []).map(sg =>
      el("div", { className: "note " + (sg.direction === "raise" ? "info" : "warn") }, el("span", { textContent: sg.message }))
    ));

    const byCat = rep.by_category || [];
    const maxBar = Math.max(...byCat.flatMap(b => [Math.abs(b.bid_inr || 0), Math.abs(b.net_actual_inr || 0)]), 1);
    $("act-bars").replaceChildren(...(byCat.length ? byCat.map(b =>
      el("div", { style: "margin-bottom:12px;" },
        el("div", { className: "bar-head", style: "margin-bottom:4px;" },
          el("b", { textContent: catMap[b.category] || b.category }),
          el("span", { className: "tag " + ((b.variance_pct || 0) < 0 ? "hz" : ""), textContent: `${(b.variance_pct || 0) > 0 ? "+" : ""}${b.variance_pct || 0}%` })
        ),
        el("div", { className: "mut", style: "font-size:11px;display:flex;justify-content:space-between;" },
          el("span", { textContent: "Bid baseline" }),
          el("span", { className: "num", textContent: inr(b.bid_inr) })
        ),
        el("div", { className: "bar-track", style: "height:6px;margin:2px 0 5px;" },
          el("div", { className: "bar-fill slate", style: `width:${Math.max(2, (100 * Math.abs(b.bid_inr)) / maxBar)}%` })
        ),
        el("div", { className: "mut", style: "font-size:11px;display:flex;justify-content:space-between;" },
          el("span", { textContent: "Net actual" }),
          el("span", { className: "num", textContent: inr(b.net_actual_inr) })
        ),
        el("div", { className: "bar-track", style: "height:6px;margin-top:2px;" },
          el("div", { className: "bar-fill " + (b.net_actual_inr < b.bid_inr ? "neg" : ""), style: `width:${Math.max(2, (100 * Math.abs(b.net_actual_inr)) / maxBar)}%` })
        )
      )
    ) : [el("div", { className: "mut", style: "padding:12px 0;", textContent: "No settlement entries recorded yet. Save a row below to see bid-vs-actual bars." })]));

    $("act-rows").replaceChildren(...(rep.rows.length ? rep.rows.map(rw =>
      el("tr", {},
        el("td", { textContent: catMap[rw.category] || rw.category }),
        el("td", { className: "tr num", textContent: `${rw.actual_qty} / ${rw.expected_qty}` }),
        el("td", { className: "tr num", textContent: `${rw.actual_kg} / ${rw.expected_kg}` }),
        el("td", { className: "tr num", textContent: inr(rw.bid_total_inr) }),
        el("td", { className: "tr num", style: "font-weight:600;", textContent: inr(rw.net_actual_inr) }),
        el("td", { className: "tr num", style: `font-weight:680;color:${rw.variance_inr < 0 ? "var(--red)" : "var(--brand)"}`, textContent: `${inr(rw.variance_inr)} (${rw.variance_pct > 0 ? "+" : ""}${rw.variance_pct}%)` })
      )
    ) : [el("tr", {}, el("td", { colSpan: 6, className: "mut tc", style: "padding:24px;", textContent: "No settlements logged yet. Record your first realized category sale above." }))]));
  }

  $("btn-act-save").addEventListener("click", async () => {
    if (!activeDeal) { $("act-msg").textContent = "Select a deal first."; return; }
    const body = {
      category: $("act-cat").value,
      actual_qty: parseInt($("act-qty").value) || 0,
      actual_kg: parseFloat($("act-kg").value) || 0,
      actual_realized_inr: parseFloat($("act-rev").value) || 0,
      actual_logistics_inr: parseFloat($("act-log").value) || 0,
      actual_wipe_inr: parseFloat($("act-wipe").value) || 0,
    };
    const r = await fetch(`/api/deals/${activeDeal.id}/actuals`, {
      method: "POST", headers: { "Content-Type": "application/json", ...authHeaders() }, body: JSON.stringify(body),
    });
    const j = await r.json();
    $("act-msg").textContent = r.ok ? `Saved settlement for ${catMap[j.category] || j.category}.` : (j.detail || "Failed.");
    if (r.ok) {
      ["act-qty", "act-kg", "act-rev", "act-log", "act-wipe"].forEach(id => { $(id).value = ""; });
      syncActPreview();
    }
    loadActuals();
  });

  /* ---------- Settings Drawer: EPR + XLSX ---------- */
  async function loadAdminEpr() {
    const box = $("admin-epr-list");
    if (!box) return;
    const r = await fetch("/api/epr/rates");
    if (!r.ok) return;
    const rates = await r.json();
    box.replaceChildren(...rates.map(rt => {
      const inp = el("input", { type: "number", min: 0, max: 500, step: 1, value: rt.active_rate_inr_kg, style: "width:72px;padding:4px 6px;" });
      const save = el("button", {
        type: "button", className: "sec sm", textContent: "Save",
        onclick: async () => {
          const ur = await fetch(`/api/admin/epr-rates/${encodeURIComponent(rt.schedule_code)}`, {
            method: "PUT", headers: { "Content-Type": "application/json", ...authHeaders() },
            body: JSON.stringify({ active_rate_inr_kg: parseFloat(inp.value) || 0 }),
          });
          save.textContent = ur.ok ? "Saved" : "Err";
          setTimeout(() => { save.textContent = "Save"; }, 1200);
          if (ur.ok) {
            await loadOverview();
            if (activeDeal) updateDealConfig({});
          }
        }
      });
      return el("div", { className: "ticket-row" },
        el("div", { style: "flex:1;" },
          el("b", { style: "font-size:12px;", textContent: rt.schedule_code }),
          el("div", { className: "mut", style: "font-size:11px;", textContent: `₹${rt.rate_floor_inr_kg}–₹${rt.rate_ceiling_inr_kg}/kg` })
        ),
        inp, save
      );
    }));
  }

  $("admin-rc-xlsx-btn").addEventListener("click", () => $("admin-rc-xlsx").click());
  $("admin-rc-xlsx").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    fd.append("apply", "true");
    const r = await fetch("/api/admin/rate-card/import-xlsx", { method: "POST", headers: authHeaders(), body: fd });
    const j = await r.json();
    $("admin-status").textContent = r.ok ? `Imported ${j.written} items.` : (j.detail || "Import failed.");
    if (r.ok) loadOverview();
    e.target.value = "";
  });

  $("admin-load").addEventListener("click", () => {
    const tok = $("admin-token").value.trim();
    if (tok) sessionStorage.setItem("reway_admin_tok", tok);
    setTimeout(async () => {
      const check = await fetch("/api/leads", { headers: authHeaders() }).catch(() => null);
      syncStaffBadge(Boolean(check && check.ok));
      loadDealsList();
      loadOverview();
      loadAdminEpr();
    }, 250);
  });

  /* ---------- Boot ---------- */
  ensureDemoAndBoot();
})();
