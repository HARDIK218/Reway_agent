/* Reway Instant Quote Frontend — safe DOM builder (textContent for all API/model text) */
const $ = id => document.getElementById(id);

let files = [];
let thumbUrls = [];
let quote = null;
let cats = {};
let hints = {};
let pendingTurn = "";
let chatHistory = [];
let compFilter = "all";
let isDirty = false;
let logisticsData = null;

const SYM = { INR: "₹", USD: "$", EUR: "€", GBP: "£" };
let cur = { code: "INR", rate: 1 };

const money = v => {
  const scaled = Number(v || 0) * cur.rate;
  const n = (scaled < 0 ? -1 : 1) * Math.round(Math.abs(scaled));
  return (n < 0 ? "−" : "") + (SYM[cur.code] || cur.code + " ") +
    Math.abs(n).toLocaleString(cur.code === "INR" ? "en-IN" : "en-US");
};
const range = (a, b) => Math.round(a * cur.rate) === Math.round(b * cur.rate) ? money(a) : money(a) + " – " + money(b);
const plural = (n, s, p = s + "s") => `${Number(n).toLocaleString("en-IN")} ${Number(n) === 1 ? s : p}`;
const kg = v => v >= 1000 ? (v / 1000).toLocaleString(undefined, { maximumFractionDigits: 1 }) + " t" : Math.round(v).toLocaleString() + " kg";

const ROUTE = {
  resell: { label: "Resell / refurbish", color: "#15803d", cls: "" },
  rate_card: { label: "Reway rate card", color: "#0ea5e9", cls: "blue" },
  recycle: { label: "Material recovery", color: "#64748b", cls: "slate" },
  hazard_handling: { label: "Hazardous handling", color: "#dc2626", cls: "hz" }
};
const BASIS = {
  market: "Second-hand market",
  rate_card: "Reway rate card",
  refurb_listing: "Refurbished-market price",
  seed_resale: "Generic estimate",
  material: "Material value"
};
const PARTS = [
  ["reuse", "Reuse (new devices not made)", "#15803d"],
  ["metals", "Metals recycled", "#3b82f6"],
  ["refrigerant", "Refrigerant recovered", "#d97706"]
];
const METAL = { Au: "Gold", Ag: "Silver", Pd: "Palladium", Cu: "Copper", Al: "Aluminium", Fe: "Steel", Co: "Cobalt" };
const WORK = [["working", "Yes"], ["damaged", "No"], ["unknown", "Not sure"]];
const AGES = [["unknown", "Not sure"], ["lt3", "Under 3 yrs"], ["3to6", "3-6 yrs"], ["gt6", "Over 6 yrs"]];
const RESELLABLE = new Set(["smartphone", "tablet", "laptop", "desktop_pc", "server"]);
const KG_CATEGORIES = new Set(["copper_cable", "copper_scrap", "aluminium_scrap"]);

function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  kids.forEach(k => { if (k !== null && k !== undefined && k !== "") e.append(k); });
  return e;
}

function step(n) {
  const bar = $("qq-steps");
  if (!bar) return;
  const active = n >= 4 ? 4 : (n >= 2 ? (n >= 3 ? 3 : 2) : 1);
  bar.querySelectorAll(".step-pill").forEach(p => {
    const s = Number(p.getAttribute("data-step") || 0);
    p.classList.toggle("done", s < active);
    p.classList.toggle("on", s === active || (active === 4 && s === 3));
  });
}

function setDirty(flag) {
  isDirty = flag;
  $("dirty-pill").classList.toggle("hidden", !flag);
  $("recalc").classList.toggle("pulse-dirty", flag);
  if (flag && $("recalcmsg").textContent === "Offer updated.") {
    $("recalcmsg").textContent = "Edits pending — click Update offer.";
  }
}

/* Boot: Categories, Shared Quote Restore & Health */
fetch("/api/categories").then(r => r.json()).then(async d => {
  hints = d.hints || {};
  cats = d.categories || {};
  $("region").value = "IN";
  const qParam = new URLSearchParams(window.location.search).get("q");
  if (qParam) {
    try {
      const rq = await fetch("/api/quote/" + encodeURIComponent(qParam));
      if (rq.ok) {
        show(await rq.json());
        step(2);
      }
    } catch {}
  }
}).catch(() => {});

fetch("/api/health").then(r => r.json()).then(h => {
  $("health-led").classList.toggle("off", !h.ok);
}).catch(() => {
  $("health-led").classList.add("off");
  $("health-label").textContent = "Offline";
});

/* Stage 1: Photos, Presets & Intake */
function renderThumbs() {
  thumbUrls.forEach(u => URL.revokeObjectURL(u));
  thumbUrls = [];
  const box = $("thumbs");
  box.replaceChildren();
  files.forEach((f, idx) => {
    const url = URL.createObjectURL(f);
    thumbUrls.push(url);
    const kb = f.size >= 1024 * 1024 ? (f.size / (1024 * 1024)).toFixed(1) + " MB" : Math.round(f.size / 1024) + " KB";
    const card = el("div", { className: "thumb-item" },
      el("img", { src: url, alt: f.name }),
      el("button", {
        type: "button",
        className: "thumb-del",
        textContent: "×",
        title: "Remove photo",
        onclick: () => {
          files.splice(idx, 1);
          renderThumbs();
          updateGo();
        }
      }),
      el("div", { className: "thumb-meta", textContent: `${f.name} (${kb})` })
    );
    box.append(card);
  });
}

function setFiles(list) {
  files = [...list].filter(f => f.type.startsWith("image/")).slice(0, 12);
  renderThumbs();
  updateGo();
}

function updateGo() {
  $("go").disabled = !(files.length || $("desc").value.trim());
  $("char-count").textContent = `${$("desc").value.length} / 1000`;
}

$("drop").onclick = () => $("file").click();
$("drop").onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("file").click(); } };
$("drop").ondragover = e => { e.preventDefault(); $("drop").classList.add("over"); };
$("drop").ondragleave = () => $("drop").classList.remove("over");
$("drop").ondrop = e => { e.preventDefault(); $("drop").classList.remove("over"); setFiles(e.dataTransfer.files); };
$("file").onchange = e => setFiles(e.target.files);
$("desc").oninput = updateGo;

document.querySelectorAll("[data-preset]").forEach(btn => {
  btn.addEventListener("click", () => {
    $("desc").value = btn.getAttribute("data-preset");
    updateGo();
  });
});

$("go").onclick = async () => {
  $("go").disabled = true;
  $("go-spin").classList.remove("hidden");
  $("go-text").textContent = "Pricing…";
  $("status").textContent = "";
  const fd = new FormData();
  files.forEach(f => fd.append("files", f));
  fd.append("region", $("region").value);
  fd.append("description", $("desc").value.trim());
  try {
    const r = await fetch("/api/quote", { method: "POST", body: fd });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "Request failed");
    chatHistory = [];
    $("chat-thread").replaceChildren(
      el("div", { className: "msg-item sys", textContent: 'Enter corrections in plain text (e.g. "2 laptops work, remove keyboards").' })
    );
    $("confirmbox").replaceChildren();
    show(j);
    $("status").textContent = "";
    step(2);
    $("result").scrollIntoView({ behavior: "smooth" });
  } catch (e) {
    $("status").textContent = e.message;
  } finally {
    $("go-spin").classList.add("hidden");
    $("go-text").textContent = "Get quote";
    updateGo();
  }
};

/* Stage 2 & 3: Render Quote, KPIs, Table */
function catSelect(val) {
  const s = el("select", { style: "min-width:142px" });
  Object.entries(cats).forEach(([k, v]) => s.append(el("option", { value: k, textContent: v, selected: k === val })));
  return s;
}

function opts(list, val, minW) {
  const s = el("select", minW ? { style: "min-width:" + minW } : {});
  list.forEach(([v, t]) => s.append(el("option", { value: v, textContent: t, selected: v === val })));
  return s;
}

function addRow(it = { category: Object.keys(cats)[0] || "laptop", count: 1, condition: "unknown", note: "", model: "", age_band: "unknown" }, ln = null) {
  const tr = el("tr");
  const sel = catSelect(it.category);
  const qty = el("input", { type: "number", min: 1, max: 10000, value: it.count, className: "num", style: "width:62px;" });
  const qtyUnit = el("span", { className: "mut", style: "font-size:12px;margin-left:5px;", textContent: KG_CATEGORIES.has(it.category) ? "kg" : "" });
  const cond = opts(WORK, it.condition, "102px");
  const age = opts(AGES, it.age_band || "unknown", "122px");
  const model = el("input", {
    type: "text",
    className: "cell-model",
    maxLength: 120,
    style: "min-width:186px",
    placeholder: hints[it.category] ? "e.g. " + hints[it.category] : "Model or variant (e.g. 100 AH)",
    value: it.model || ""
  });

  [sel, qty, cond, age, model].forEach(ctrl => {
    ctrl.addEventListener("change", () => setDirty(true));
  });
  model.addEventListener("input", () => setDirty(true));
  qty.addEventListener("input", () => setDirty(true));
  sel.onchange = () => {
    model.placeholder = hints[sel.value] ? "e.g. " + hints[sel.value] : "Model or variant (e.g. 100 AH)";
    qtyUnit.textContent = KG_CATEGORIES.has(sel.value) ? "kg" : "";
    setDirty(true);
  };

  const photo = el("input", { type: "file", accept: "image/*", className: "hidden" });
  const cam = el("button", { className: "ghost sm", type: "button", textContent: "Label photo", title: "Read brand & model from a sticker photo" });
  cam.onclick = () => photo.click();
  photo.onchange = async () => {
    if (!photo.files[0]) return;
    cam.textContent = "Reading...";
    cam.disabled = true;
    const fd = new FormData();
    fd.append("file", photo.files[0]);
    try {
      const r = await fetch("/api/ocr", { method: "POST", body: fd });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "Label read failed");
      if (j.legible && j.model) {
        model.value = (j.brand + " " + j.model).trim();
        setDirty(true);
        $("ocr-toast").textContent = "Read label: " + model.value + " (click Update offer)";
      } else {
        $("ocr-toast").textContent = "Could not read label clearly. Please type the model.";
      }
    } catch (e) {
      $("ocr-toast").textContent = e.message;
    }
    cam.textContent = "Label photo";
    cam.disabled = false;
    photo.value = "";
  };

  const nameCell = el("td", {}, sel);
  if (it.note) nameCell.append(el("div", { className: "mut", style: "margin-top:4px;font-size:12px;", textContent: it.note }));
  if (ln && (ln.data_bearing || ln.hazard)) {
    const badges = el("div", { style: "margin-top:5px;display:flex;gap:4px;flex-wrap:wrap;" });
    if (ln.data_bearing) badges.append(el("span", { className: "tag slate", textContent: "Data wipe" }));
    if (ln.hazard) badges.append(el("span", { className: "tag hz", textContent: ln.hazard }));
    nameCell.append(badges);
  }

  const mcell = el("td", {}, model, el("div", { style: "margin-top:5px;" }, cam, photo));
  const offer = el("td");
  if (ln) {
    const rMeta = ROUTE[ln.route] || { label: ln.route, cls: "" };
    const mk = ln.market || {};
    const confLvl = (ln.basis === "market" && !mk.generic && (mk.n || 0) >= 3) ? 3 : ((ln.basis === "market" && mk.usable) ? 2 : 1);
    const confLabel = confLvl === 3 ? "High confidence: exact model market listings" : (confLvl === 2 ? "Medium confidence: category market listings" : "Floor / estimate: add model or working status");
    const confMeter = el("span", { className: "sig-meter " + (confLvl === 3 ? "s3" : (confLvl === 2 ? "s2" : "s1")), title: confLabel }, el("i"), el("i"), el("i"));
    offer.append(
      el("div", { style: "display:flex;align-items:center;gap:6px;" },
        el("span", { className: "num", textContent: range(ln.value_low_usd, ln.value_high_usd), style: "font-weight:700;font-size:14px;" }),
        confMeter
      ),
      el("div", { style: "margin-top:3px;display:flex;gap:5px;flex-wrap:wrap;align-items:center;" },
        el("span", { className: "tag " + (ln.hazard ? "hz" : rMeta.cls), textContent: rMeta.label })
      ),
      el("div", { className: "mut", style: "margin-top:3px;font-size:12px;", textContent: (BASIS[ln.basis] || ln.basis) + (ln.rate_item ? ": " + ln.rate_item : "") })
    );
    if (ln.condition === "working" && !ln.model && RESELLABLE.has(ln.category) && (ln.basis === "seed_resale" || ln.basis === "rate_card")) {
      offer.append(el("div", { style: "margin-top:4px" }, el("span", { className: "tag amb", textContent: "Add model to narrow range" })));
    } else if (ln.value_low_usd === 0 && ln.condition === "unknown") {
      offer.append(el("div", { style: "margin-top:4px" }, el("span", { className: "tag slate", textContent: "Confirm working status to narrow" })));
    }
    if (mk.n) {
      const inr = v => "₹" + Math.round(v).toLocaleString("en-IN");
      const det = el("details", { className: "market-details" });
      det.append(el("summary", {
        textContent: `Market proof: ${mk.n} listing${mk.n > 1 ? "s" : ""} (median ${inr(mk.median)})` + (mk.usable ? "" : " • too few")
      }));
      det.append(el("div", {
        className: "mut",
        style: "font-size:11.5px;margin-top:3px;",
        textContent: (mk.generic ? "Category-level listings. " : "") +
          `IQR middle half ${inr(mk.p25)}–${inr(mk.p75)} across ${(mk.sites || []).join(", ")}. Checked ${String(mk.searched_at || "").slice(0, 10)}.`
      }));
      for (const x of (mk.listings || []).slice(0, 6)) {
        if (!/^https?:\/\//.test(x.url || "")) continue;
        det.append(el("div", { className: "market-row" },
          el("a", { href: x.url, target: "_blank", rel: "noopener noreferrer", textContent: `${inr(x.price_inr)} (${x.kind})` }),
          el("span", { className: "mut", style: "font-size:11.5px;", textContent: " • " + x.site + ": " + String(x.title || "").slice(0, 52) })
        ));
      }
      offer.append(det);
    } else {
      const src = (ln.sources || []).find(u => /^https?:\/\//.test(u));
      if (src) offer.append(el("a", { href: src, target: "_blank", rel: "noopener noreferrer", textContent: "View source", className: "mut", style: "font-size:12px;" }));
    }
  } else {
    offer.append(el("span", { className: "mut", textContent: "Click Update offer" }));
  }

  const del = el("button", {
    type: "button",
    className: "ghost sm",
    textContent: "Remove",
    onclick: () => { tr.remove(); setDirty(true); }
  });

  const qtyCell = el("td", { style: "white-space:nowrap;" }, qty, qtyUnit);
  tr.append(nameCell, qtyCell, el("td", {}, cond), mcell, el("td", {}, age), offer, el("td", {}, del));
  tr._get = () => ({
    category: sel.value,
    count: Math.max(1, parseInt(qty.value) || 1),
    condition: cond.value,
    note: it.note || "",
    model: model.value.trim(),
    age_band: age.value
  });
  $("rows").append(tr);
}

function kpiCard(value, label, sub, tagText) {
  return el("div", { className: "kpi" },
    el("div", { className: "kpi-top" }, el("span", { textContent: label }), tagText ? el("span", { className: "tag slate", textContent: tagText }) : ""),
    el("b", { className: "num", textContent: value }),
    sub ? el("small", { textContent: sub }) : ""
  );
}

function renderRouteMix(q, units) {
  const counts = { resell: 0, rate_card: 0, recycle: 0, hazard_handling: 0 };
  q.lines.forEach(l => { counts[l.route] = (counts[l.route] || 0) + l.count; });
  const bar = $("route-bar");
  const leg = $("route-legend");
  bar.replaceChildren();
  leg.replaceChildren();
  $("route-summary").textContent = `${plural(units, "total unit")} across ${plural(q.lines.length, "line")}`;
  if (!units) return;
  Object.entries(ROUTE).forEach(([k, meta]) => {
    const n = counts[k] || 0;
    if (!n) return;
    const pct = (100 * n) / units;
    bar.append(el("i", { style: `width:${pct}%;background:${meta.color}` }));
    leg.append(el("span", {},
      el("i", { style: `background:${meta.color}` }),
      `${meta.label}: ${n} (${Math.round(pct)}%)`
    ));
  });
}

function renderQuickChips(q) {
  const box = $("quick-chips");
  box.replaceChildren();
  const chips = [];
  if (q.lines.some(l => l.condition === "unknown")) chips.push("Everything powers on and works");
  if (q.lines.some(l => l.age_band === "unknown")) chips.push("All equipment is under 3 years old");
  if (q.lines.some(l => l.category === "keyboard_mouse")) chips.push("Remove the keyboards");
  chips.slice(0, 3).forEach(txt => {
    box.append(el("button", {
      type: "button",
      className: "preset-btn",
      textContent: txt,
      onclick: () => { $("chatmsg").value = txt; sendChat(); }
    }));
  });
}

function renderTicket(q, units) {
  const rows = [
    ["Quote ref", q.id],
    ["Estimated payout", range(q.total_low_usd, q.total_high_usd)],
    ["Total equipment", `${plural(units, "unit")} (${kg(q.total_mass_kg)})`],
    ["Data wipe", `${plural(q.data_bearing_units, "unit")} (NIST 800-88 Rev.2)`],
    ["Drop HQ", "Rajender Nagar, New Delhi"]
  ];
  if (logisticsData) {
    const inr = v => "₹" + Math.round(v).toLocaleString("en-IN");
    const cStr = logisticsData.cost_low_inr === logisticsData.cost_high_inr
      ? inr(logisticsData.cost_low_inr)
      : `${inr(logisticsData.cost_low_inr)} – ${inr(logisticsData.cost_high_inr)}`;
    const nStr = logisticsData.net_payout_low_inr === logisticsData.net_payout_high_inr
      ? inr(logisticsData.net_payout_low_inr)
      : `${inr(logisticsData.net_payout_low_inr)} – ${inr(logisticsData.net_payout_high_inr)}`;
    rows.push(["Pickup freight", `${cStr} (${Number(logisticsData.distance_km).toLocaleString("en-IN")} km · ${logisticsData.vehicle})`]);
    rows.push(["Net after freight", nStr]);
  } else {
    rows.push(["Region", "India (E-Waste Rules 2022)"]);
  }
  $("ticket-rows").replaceChildren(...rows.map(([k, v]) =>
    el("div", { className: "ticket-row" },
      el("span", { className: "mut", textContent: k }),
      el("b", { className: "num", textContent: v })
    )
  ));
}

function show(q) {
  quote = q;
  cur = { code: q.currency || "INR", rate: q.fx_rate || 1 };
  setDirty(false);
  logisticsData = null;
  $("log-result").classList.add("hidden");
  $("log-err").textContent = "";
  $("log-weight-badge").textContent = `${Math.max(1, q.total_mass_kg).toFixed(1)} kg lot`;
  if (window.location.protocol !== "file:") {
    try { window.history.replaceState(null, "", "?q=" + encodeURIComponent(q.id)); } catch {}
  }
  $("result").classList.remove("hidden");
  $("pdf").href = "/api/quote/" + q.id + "/report.pdf";

  const units = q.lines.reduce((s, l) => s + l.count, 0);
  const reused = q.lines.filter(l => l.route === "resell").reduce((s, l) => s + l.count, 0);
  const haz = q.lines.filter(l => l.hazard).reduce((s, l) => s + l.count, 0);
  const co2 = q.co2 || { low: q.total_co2_avoided_kg, high: q.total_co2_avoided_kg, parts: {}, sources: [] };
  const obs = (q.compliance && q.compliance.obligations) || [];

  $("hero-offer").textContent = range(q.total_low_usd, q.total_high_usd);
  $("copy-ref").textContent = "Ref: " + q.id;
  $("hero-fx").textContent = cur.code === "INR" ? `FX: 1 USD = ₹${cur.rate.toFixed(2)}` : "";
  $("hero-det").textContent = `Source: ${q.detector}`;

  renderRouteMix(q, units);

  $("kpis").replaceChildren(
    kpiCard(co2.low === co2.high ? kg(co2.low) : `${kg(co2.low)} – ${kg(co2.high)}`, "CO2e Avoided", "Range from sourced factors", "ESG"),
    kpiCard(kg(q.total_mass_kg), "Landfill Diverted", `${units} units across ${q.lines.length} lines`),
    kpiCard(units ? Math.round(100 * reused / units) + "%" : "0%", "Second-Life Reuse", `${reused} of ${units} units resold`),
    kpiCard(String(q.data_bearing_units), "Data Wipe Units", "NIST SP 800-88 Rev.2 / IEEE 2883"),
    kpiCard(String(haz), "Hazardous Units", (q.hazard_flags || []).join(", ") || "None flagged"),
    kpiCard(obs.length ? `${obs.length} rules` : "n/a", "India Compliance", obs.length ? `${q.compliance.verified_count || 0} verified • ${obs.length - (q.compliance.verified_count || 0)} confirm` : "E-Waste Rules 2022")
  );

  $("understood").replaceChildren();
  if ((q.understood || []).length) {
    const ul = el("ul", { style: "margin:4px 0 0;padding-left:18px" });
    q.understood.forEach(t => ul.append(el("li", { textContent: t })));
    $("understood").append(el("div", { className: "note info" },
      el("div", {}, el("b", { textContent: "We read your description as:" }), ul)
    ));
  }

  $("warnings").replaceChildren(...q.warnings.map(w =>
    el("div", { className: "note warn" }, el("span", { textContent: "!" , style: "font-weight:800" }), el("span", { textContent: w }))
  ));

  $("rows").replaceChildren();
  q.lines.forEach(ln => addRow(ln, ln));
  const rFoot = $("rows-foot");
  if (rFoot) {
    rFoot.replaceChildren(
      el("tr", {},
        el("td", { textContent: `Total (${plural(q.lines.length, "line")})` }),
        el("td", { className: "num", textContent: plural(units, "unit") }),
        el("td", { colSpan: 3, className: "mut num", textContent: `${Number(q.total_mass_kg).toFixed(1)} kg · ${plural(q.data_bearing_units, "data-bearing unit")}` }),
        el("td", { className: "num", textContent: range(q.total_low_usd, q.total_high_usd) }),
        el("td", {})
      )
    );
  }
  renderQuickChips(q);
  renderImpact(q, co2);
  renderCompliance(q);
  renderTicket(q, units);
  if ($("log-loc").value.trim() || $("log-km").value.trim()) {
    calcLogistics();
  }
}

function renderImpact(q, co2) {
  const hi = Math.max(co2.high, 1);
  const parts = co2.parts || {};
  $("co2head").replaceChildren(
    el("div", { style: "display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;" },
      el("b", { className: "num", style: "font-size:24px;color:var(--brand)", textContent: co2.low === co2.high ? kg(co2.low) : `${kg(co2.low)} – ${kg(co2.high)}` }),
      el("span", { className: "mut", textContent: "CO2e avoided (conservative range)" })
    )
  );
  const bars = $("co2bars");
  bars.replaceChildren();
  const totalHi = PARTS.reduce((acc, [k]) => acc + ((parts[k] || [0, 0])[1] || 0), 0);
  if (totalHi > 0) {
    bars.append(
      el("div", { className: "seg-bar", style: "height:10px;margin-bottom:4px;" },
        ...PARTS.map(([k, label, color]) => {
          const p = (parts[k] || [0, 0])[1] || 0;
          return p > 0 ? el("i", { style: `width:${(100 * p) / totalHi}%;background:${color};`, title: `${label}: ${Math.round((100 * p) / totalHi)}%` }) : "";
        })
      ),
      el("div", { className: "seg-legend", style: "margin-bottom:6px;" },
        ...PARTS.map(([k, label, color]) => {
          const p = (parts[k] || [0, 0])[1] || 0;
          return p > 0 ? el("span", {}, el("i", { style: `background:${color};` }), `${Math.round((100 * p) / totalHi)}% ${label.split(" ")[0]}`) : "";
        })
      )
    );
  }
  PARTS.forEach(([k, label, color]) => {
    const p = parts[k] || [0, 0];
    if (p[1] <= 0) return;
    bars.append(
      el("div", {},
        el("div", { className: "co2-row-head" },
          el("span", { textContent: label }),
          el("b", { className: "num", textContent: p[0] === p[1] ? kg(p[0]) : `${kg(p[0])} – ${kg(p[1])}` })
        ),
        el("div", { className: "co2-track" },
          el("div", { className: "co2-fill", style: `width:${Math.min(100, (100 * p[1]) / hi)}%;background:${color}` })
        )
      )
    );
  });

  const m = Object.entries(q.metals_recovered_g || {}).filter(([, g]) => g > 0);
  $("metals").replaceChildren(...(m.length
    ? m.map(([k, g]) => el("div", { className: "metal-tile" },
        el("div", { className: "metal-sym", textContent: `${METAL[k] || k} (${k})` }),
        el("div", { className: "metal-val num", textContent: g >= 1000 ? (g / 1000).toFixed(2) + " kg" : g.toFixed(g < 1 ? 2 : 0) + " g" })
      ))
    : [el("span", { className: "mut", textContent: "Reused devices keep all raw materials intact in active circulation." })]
  ));

  $("co2src").replaceChildren(
    ...(co2.sources || []).map(s => el("li", { textContent: s })),
    el("li", { textContent: "Silver, palladium, cobalt and plastics are excluded until sourced factors exist, keeping totals conservative." })
  );
}

function renderCompliance(q) {
  const c = q.compliance || {};
  const obs = c.obligations || [];
  $("compsum").textContent = obs.length
    ? `${obs.length} India rules triggered by your equipment (${c.verified_count || 0} source-checked).`
    : "Frameworks: " + (c.frameworks || []).join("; ");

  const visible = obs.filter(o => compFilter === "all" || o.status === compFilter);
  $("obls").replaceChildren(...(visible.length ? visible.map(o => {
    const card = el("div", { className: "ob " + (o.status === "verified" ? "verified" : "confirm") });
    const tag = el("span", {
      className: "tag" + (o.status === "verified" ? "" : " amb"),
      textContent: o.status === "verified" ? "Source checked" : "Confirm with counsel"
    });
    card.append(
      el("div", { className: "top" }, el("b", { textContent: o.rule, style: "font-size:13.5px" }), tag),
      el("div", { textContent: o.what, style: "font-size:13px;margin-top:4px" }),
      el("div", { className: "mut", style: "margin-top:4px;font-size:12.5px;", textContent: "Reway provides: " + o.reway_evidence })
    );
    if (/^https?:\/\//.test(o.source || "")) {
      card.append(el("a", { href: o.source, target: "_blank", rel: "noopener noreferrer", textContent: "Statutory reference ↗", className: "mut", style: "font-size:12px;" }));
    }
    return card;
  }) : [el("div", { className: "mut", textContent: "No rules match this filter." })]));

  $("custody").replaceChildren(...(c.chain_of_custody || []).map((s, idx) =>
    el("li", {}, el("span", { className: "step-no", textContent: String(idx + 1) }), el("span", { textContent: s }))
  ));
}

document.querySelectorAll("#comp-filters .filter-tab").forEach(btn => {
  btn.addEventListener("click", () => {
    compFilter = btn.getAttribute("data-filter");
    document.querySelectorAll("#comp-filters .filter-tab").forEach(b => b.classList.toggle("on", b === btn));
    if (quote) renderCompliance(quote);
  });
});

/* Chat & Confirmation */
function addBubble(role, text) {
  const thread = $("chat-thread");
  const cls = role === "user" ? "user" : "sys";
  thread.append(el("div", { className: "msg-item " + cls, textContent: text }));
  thread.scrollTop = thread.scrollHeight;
}

async function sendChat() {
  const msg = $("chatmsg").value.trim();
  if (!msg || !quote) return;
  if (isDirty) {
    addBubble("sys", "Update offer first so unsaved table edits are included.");
  }
  $("chatsend").disabled = true;
  addBubble("user", msg);
  $("chatmsg").value = "";
  $("confirmbox").replaceChildren();
  const thinking = el("div", { className: "msg-item sys mut", textContent: "Checking…" });
  $("chat-thread").append(thinking);
  $("chat-thread").scrollTop = $("chat-thread").scrollHeight;
  try {
    const r = await fetch("/api/quote/" + quote.id + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: msg, history: chatHistory, region: $("region").value })
    });
    const j = await r.json();
    thinking.remove();
    if (!r.ok) throw new Error(j.detail || "Update failed.");
    chatHistory.push({ role: "user", content: msg }, { role: "assistant", content: j.reply });
    chatHistory = chatHistory.slice(-8);
    addBubble("sys", j.reply);
    if (j.pending) showConfirm(j);
  } catch (e) {
    thinking.remove();
    addBubble("sys", e.message);
  }
  $("chatsend").disabled = false;
}

function showConfirm(j) {
  pendingTurn = j.turn;
  const ul = el("ul");
  j.changes.forEach(c => ul.append(el("li", { textContent: c })));
  j.flags.forEach(f => ul.append(el("li", { textContent: f, style: "color:var(--amber);font-weight:600" })));
  const yes = el("button", { type: "button", className: "sm", textContent: "Apply changes" });
  const no = el("button", { type: "button", className: "ghost sm", textContent: "Cancel", style: "margin-left:8px" });
  yes.onclick = () => answerConfirm(true);
  no.onclick = () => answerConfirm(false);
  $("confirmbox").replaceChildren(
    el("div", { className: "confirm-box" }, el("b", { textContent: "Confirm update" }), ul, yes, no)
  );
}

async function answerConfirm(accept) {
  $("confirmbox").querySelectorAll("button").forEach(b => b.disabled = true);
  try {
    const r = await fetch("/api/quote/" + quote.id + "/chat/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turn: pendingTurn, accept, region: $("region").value })
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "Failed");
    $("confirmbox").replaceChildren();
    addBubble("sys", j.reply);
    if (accept) {
      show(j.quote);
    }
  } catch (e) {
    addBubble("sys", e.message);
  }
}

$("chatsend").onclick = sendChat;
$("chatmsg").onkeydown = e => { if (e.key === "Enter") sendChat(); };

$("add").onclick = () => { addRow(); setDirty(true); };

$("recalc").onclick = async () => {
  if (!quote) return;
  $("recalc").disabled = true;
  $("recalc-spin").classList.remove("hidden");
  $("recalc-text").textContent = "Updating…";
  $("recalcmsg").textContent = "";
  const items = [...$("rows").children].map(tr => tr._get());
  try {
    const r = await fetch("/api/quote/" + quote.id + "/inventory", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items, region: $("region").value })
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "Update failed");
    show(j);
    step(3);
    $("recalcmsg").textContent = "Offer updated.";
  } catch (e) {
    $("recalcmsg").textContent = e.message;
  } finally {
    $("recalc").disabled = false;
    $("recalc-spin").classList.add("hidden");
    $("recalc-text").textContent = "Update offer";
  }
};

$("copy-ref").onclick = async () => {
  if (!quote) return;
  try {
    await navigator.clipboard.writeText(quote.id);
    $("copy-ref").textContent = "Copied: " + quote.id;
    setTimeout(() => { $("copy-ref").textContent = "Ref: " + quote.id; }, 1500);
  } catch {}
};

$("copy-link").onclick = async () => {
  if (!quote) return;
  try {
    await navigator.clipboard.writeText(window.location.href);
    $("copy-link").textContent = "Copied link";
    setTimeout(() => { $("copy-link").textContent = "Copy link"; }, 1500);
  } catch {}
};

/* Stage 5: Pickup Logistics & Lead Booking */
async function calcLogistics() {
  if (!quote) return;
  const loc = $("log-loc").value.trim();
  const kmVal = parseFloat($("log-km").value);
  if (!loc && !(kmVal > 0)) {
    $("log-err").textContent = "Enter a pickup city/locality/PIN or distance in km.";
    return;
  }
  $("log-btn").disabled = true;
  $("log-btn").textContent = "Calculating…";
  $("log-err").textContent = "";
  $("log-loc").dataset.last = loc;
  try {
    const r = await fetch(`/api/quote/${quote.id}/logistics`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        pickup_location: loc,
        distance_km: kmVal > 0 ? kmVal : null,
        include_loader: $("log-loader").checked
      })
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "Could not estimate pickup cost.");
    logisticsData = j;
    const inr = v => (v < 0 ? "-₹" : "₹") + Math.abs(Math.round(v)).toLocaleString("en-IN");
    const cStr = j.cost_low_inr === j.cost_high_inr ? inr(j.cost_low_inr) : `${inr(j.cost_low_inr)} – ${inr(j.cost_high_inr)}`;
    const nStr = j.net_payout_low_inr === j.net_payout_high_inr ? inr(j.net_payout_low_inr) : `${inr(j.net_payout_low_inr)} – ${inr(j.net_payout_high_inr)}`;
    const bd = j.breakdown || {};
    const parts = [];
    if (bd.base_fare_inr) parts.push(`Base / docket: ${inr(bd.base_fare_inr)}`);
    if (bd.distance_charge_inr) parts.push(`Distance: ${inr(bd.distance_charge_inr[0])}–${inr(bd.distance_charge_inr[1])}`);
    if (bd.freight_inr) parts.push(`Freight (${inr(bd.rate_per_kg_inr[0])}–${inr(bd.rate_per_kg_inr[1])}/kg): ${inr(bd.freight_inr[0])}–${inr(bd.freight_inr[1])}`);
    if (bd.fuel_surcharge_inr) parts.push(`Fuel 12%: ${inr(bd.fuel_surcharge_inr[0])}–${inr(bd.fuel_surcharge_inr[1])}`);
    if (bd.loader_inr) parts.push(`Loader: ${inr(bd.loader_inr)}`);

    const box = $("log-result");
    box.classList.remove("hidden");
    box.replaceChildren(
      el("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;" },
        el("div", {},
          el("span", { className: "tag blue", textContent: j.vehicle }),
          el("span", { className: "mut", style: "margin-left:8px;font-size:12px;", textContent: `${j.pickup_location} → HQ (${j.distance_km} km • ${j.chargeable_kg} kg)` })
        ),
        el("b", { className: "num", style: "font-size:15px;color:var(--ink);", textContent: `Est. Cost: ${cStr}` })
      ),
      el("div", { className: "mut", style: "margin-top:5px;font-size:12px;", textContent: `${j.provider} • ${parts.join(" • ")}` }),
      el("div", { style: "margin-top:6px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;" },
        el("span", { className: "mut", style: "font-size:12px;", textContent: (bd.notes || []).join(" ") }),
        el("span", { className: "tag", textContent: `Net payout after freight: ${nStr}` })
      )
    );
    const units = quote.lines.reduce((s, l) => s + l.count, 0);
    renderTicket(quote, units);
  } catch (e) {
    $("log-err").textContent = e.message;
  } finally {
    $("log-btn").disabled = false;
    $("log-btn").textContent = "Calculate freight";
  }
}

$("log-btn").onclick = calcLogistics;
$("log-loader").onchange = () => { if (logisticsData || $("log-loc").value.trim()) calcLogistics(); };
$("log-loc").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); calcLogistics(); } };
$("log-loc").onblur = () => {
  const v = $("log-loc").value.trim();
  if (v && $("log-loc").dataset.last !== v) calcLogistics();
};
$("log-km").onchange = () => { if ($("log-loc").value.trim() || parseFloat($("log-km").value) > 0) calcLogistics(); };

$("send").onclick = async () => {
  if (!quote) return;
  $("send").disabled = true;
  $("leadmsg").textContent = "Submitting request...";
  const body = {
    quote_id: quote.id,
    name: $("l_name").value.trim(),
    email: $("l_email").value.trim(),
    company: $("l_company").value.trim(),
    phone: $("l_phone").value.trim(),
    notes: $("l_notes").value.trim(),
    pickup_location: (logisticsData && logisticsData.pickup_location) || $("log-loc").value.trim(),
    distance_km: logisticsData ? logisticsData.distance_km : null,
    logistics_vehicle: logisticsData ? logisticsData.vehicle : "",
    logistics_low_inr: logisticsData ? logisticsData.cost_low_inr : null,
    logistics_high_inr: logisticsData ? logisticsData.cost_high_inr : null
  };
  try {
    const r = await fetch("/api/leads", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) throw new Error("Please enter a valid name and work email.");
    $("leadmsg").textContent = `Pickup requested (Lead #${j.lead_id}). Our India operations team will contact you shortly.`;
    step(4);
  } catch (e) {
    $("leadmsg").textContent = e.message;
  } finally {
    $("send").disabled = false;
  }
};

/* Staff Operations Drawer */
$("open-staff").onclick = () => $("staff-modal").classList.remove("hidden");
$("close-staff").onclick = () => $("staff-modal").classList.add("hidden");
$("staff-modal").onclick = e => { if (e.target === $("staff-modal")) $("staff-modal").classList.add("hidden"); };

async function loadStaffPortal() {
  const tok = $("admin-token").value.trim();
  if (!tok) { $("admin-status").textContent = "Enter ADMIN_TOKEN."; return; }
  $("admin-status").textContent = "Loading...";
  const h = { "X-Admin-Token": tok };
  try {
    const [rLeads, rMkt, rRc, rPb] = await Promise.all([
      fetch("/api/leads", { headers: h }),
      fetch("/api/admin/market/status", { headers: h }),
      fetch("/api/admin/rate-card", { headers: h }),
      fetch("/api/admin/price-book", { headers: h })
    ]);
    if (rLeads.status === 403) throw new Error("Invalid ADMIN_TOKEN.");
    if (!rLeads.ok || !rMkt.ok || !rRc.ok || !rPb.ok) throw new Error("Failed to fetch admin data.");
    const [leads, mkt, rc, pb] = await Promise.all([rLeads.json(), rMkt.json(), rRc.json(), rPb.json()]);
    $("admin-status").textContent = "";
    $("admin-panels").classList.remove("hidden");
    const sb = $("admin-state-badge");
    if (sb) { sb.textContent = "Connected"; sb.className = "tag dot"; }
    $("admin-market-info").textContent =
      `Running: ${mkt.running ? "Yes" : "No"} | Next scheduled: ${mkt.next_run || "n/a"} | Last finished: ${mkt.last_finished || "never"}`;
    const leadBox = $("admin-leads");
    leadBox.replaceChildren(...(leads.length ? leads.slice(0, 10).map(l =>
      el("div", { className: "ob", style: "margin:0;padding:8px 10px;" },
        el("div", { className: "top" },
          el("b", { textContent: `${l.name} (${l.company || "No company"})` }),
          el("span", { className: "tag", textContent: l.quote_id })
        ),
        el("div", { className: "mut", textContent: `${l.email}${l.phone ? " • " + l.phone : ""}` }),
        l.pickup_location ? el("div", { className: "mut", style: "font-size:12px;margin-top:2px;", textContent: `Pickup: ${l.pickup_location}${l.logistics_vehicle ? " • " + l.logistics_vehicle : ""}${l.logistics_low != null ? " (₹" + Math.round(l.logistics_low) + "–₹" + Math.round(l.logistics_high) + ")" : ""}` }) : ""
      )
    ) : [el("div", { className: "mut", textContent: "No leads recorded yet." })]));
    $("admin-catalog-stats").textContent =
      `${(rc.items || []).length} rate card items (${rc.source || "bundled"}) • ${pb.length} price-book models`;
  } catch (e) {
    $("admin-status").textContent = e.message;
    const sb = $("admin-state-badge");
    if (sb) { sb.textContent = "Read-only demo"; sb.className = "tag slate dot"; }
  }
}

$("admin-load").onclick = loadStaffPortal;
$("admin-refresh-btn").onclick = async () => {
  const tok = $("admin-token").value.trim();
  if (!tok) return;
  try {
    const r = await fetch("/api/admin/market/refresh", { method: "POST", headers: { "X-Admin-Token": tok } });
    if (!r.ok) { $("admin-status").textContent = r.status === 403 ? "Invalid ADMIN_TOKEN." : "Failed to start refresh."; return; }
    const j = await r.json();
    $("admin-status").textContent = j.started ? "Market refresh started in background." : "Refresh already running.";
    setTimeout(loadStaffPortal, 1200);
  } catch (e) {
    $("admin-status").textContent = e.message;
    const sb = $("admin-state-badge");
    if (sb) { sb.textContent = "Read-only demo"; sb.className = "tag slate dot"; }
  }
};
