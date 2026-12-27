"""Branded PDF report (reportlab)."""
import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .catalog import KG_CATEGORIES
from .schemas import Quote

GREEN = colors.HexColor("#1f7a4d")
ROUTE = {"resell": "Resell / refurbish", "recycle": "Material recovery", "hazard_handling": "Hazardous handling", "rate_card": "Reway rate card"}


PDF_SYM = {"INR": "Rs. ", "USD": "$", "EUR": "EUR ", "GBP": "GBP "}   # built-in PDF fonts have no rupee glyph


def _usd(v: float, sym: str, rate: float) -> str:
    v = v * rate
    return f"-{sym}{abs(v):,.0f}" if round(v) < 0 else f"{sym}{v:,.0f}"


def _range(lo: float, hi: float, sym: str, rate: float) -> str:
    return _usd(lo, sym, rate) if round(lo * rate) == round(hi * rate) else f"{_usd(lo, sym, rate)} to {_usd(hi, sym, rate)}"


def render_pdf(q: Quote) -> bytes:
    sym = PDF_SYM.get(q.currency, q.currency + " ")
    rate = q.fx_rate
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=GREEN, alignment=0, fontSize=20)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=GREEN, spaceBefore=10)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, textColor=colors.grey)
    cell = ParagraphStyle("c", parent=body, fontSize=8, leading=10)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18*mm, rightMargin=18*mm, topMargin=16*mm, bottomMargin=16*mm,
                            title=f"Reway estimate {q.id}", author="Reway")
    s = [Paragraph("Reway: E-Waste Estimate and Impact Report", h1),
         Paragraph(f"Reference <b>{escape(q.id)}</b> &nbsp;|&nbsp; {escape(q.created[:10])} &nbsp;|&nbsp; Region: {escape(q.region)}", body),
         Spacer(1, 6)]

    units = sum(ln.count for ln in q.lines)
    reused = sum(ln.count for ln in q.lines if ln.route == "resell")
    co2 = q.co2 or {"low": q.total_co2_avoided_kg, "high": q.total_co2_avoided_kg, "parts": {}, "sources": []}
    obs = q.compliance.get("obligations", [])
    summary = [["Estimated offer", _range(q.total_low_usd, q.total_high_usd, sym, rate)],
               ["CO2e avoided", f"{co2['low']:,.0f} to {co2['high']:,.0f} kg"],
               ["Diverted from landfill", f"{q.total_mass_kg:,.1f} kg ({units} units)"],
               ["Units given a second life", f"{reused} of {units}"],
               ["Devices needing data wipe", str(q.data_bearing_units)],
               ["Hazardous units", str(sum(ln.count for ln in q.lines if ln.hazard))]]
    if obs:
        summary.append(["Compliance checklist", f"{len(obs)} rules ({q.compliance.get('verified_count', 0)} source-checked)"])
    if q.currency != "USD":
        summary.append(["Exchange rate", f"1 USD = {q.fx_rate:,.2f} {q.currency}"])
    t = Table(summary, colWidths=[70*mm, 100*mm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 10), ("TEXTCOLOR", (0, 0), (0, -1), colors.grey),
                           ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    s += [t, Paragraph("Inventory and routing", h2)]

    rows = [["Item", "Qty", "Condition", "Route", f"Est. value ({q.currency})", "Weight kg"]]
    for ln in q.lines:
        basis = {"market": f"second-hand market, {ln.market.get('n', 0)} listings" + (" (this type of device)" if ln.market.get("generic") else ""),
                 "refurb_listing": "priced from refurbished-market listings", "seed_resale": "generic resale estimate", "material": "material recovery", "rate_card": "Reway rate card" + (f" ({ln.rate_item})" if ln.rate_item else "")}[ln.basis]
        note_part = ln.note if ln.note and ln.note.lower() not in (ln.model or "").lower() else ""
        sub = " | ".join(x for x in (ln.model, note_part, basis) if x)
        name = escape(ln.label) + f"<br/><font size=7 color='grey'>{escape(sub)}</font>"
        qty_str = f"{ln.count} kg" if ln.category in KG_CATEGORIES else ln.count
        rows.append([Paragraph(name, cell), qty_str, ln.condition, Paragraph(ROUTE[ln.route], cell),
                     _range(ln.value_low_usd, ln.value_high_usd, sym, rate), f"{ln.mass_kg:,.1f}"])
    it = Table(rows, colWidths=[52*mm, 14*mm, 24*mm, 36*mm, 32*mm, 18*mm], repeatRows=1)
    it.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), GREEN), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            ("FONTSIZE", (0, 0), (-1, -1), 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f7f5")]),
                            ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
    s.append(it)

    ev = [ln for ln in q.lines if ln.market.get("n")]
    if ev:
        s.append(Paragraph("Second-hand market evidence", h2))
        s.append(Paragraph("Live listings found online for working units, checked in code (model name, used/refurbished "
                           "condition, outliers removed). Offers for working units are based on these, never below Reway's rate.", small))
        for ln in ev:
            m = ln.market
            what = f"{escape(ln.label)}" + (f" ({escape(ln.model)})" if ln.model else " (all models of this type)")
            s.append(Paragraph(f"<b>{what}</b>: {m['n']} listings on {escape(', '.join(m.get('sites', [])[:5]))}; "
                               f"middle half Rs. {m['p25']:,} to Rs. {m['p75']:,}, median Rs. {m['median']:,} "
                               f"(checked {escape(str(m.get('searched_at', ''))[:10])}).", body))
            for x in m.get("listings", [])[:3]:
                s.append(Paragraph(f"- Rs. {x['price_inr']:,.0f} {escape(x['kind'])}, {escape(x['title'][:80])}: {escape(x['url'][:110])}", small))

    s.append(Paragraph("Environmental impact", h2))
    labels = {"reuse": "Reuse (new devices not manufactured)", "metals": "Metals recycled", "refrigerant": "Refrigerant recovered"}
    for k, (lo, hi) in co2.get("parts", {}).items():
        if hi > 0:
            s.append(Paragraph(f"{labels.get(k, k)}: {lo:,.0f} to {hi:,.0f} kg CO2e", body))
    for src in co2.get("sources", []):
        s.append(Paragraph("- " + escape(src), small))

    if q.metals_recovered_g:
        s.append(Paragraph("Materials recovered (estimated)", h2))
        s.append(Paragraph(", ".join(f"{m}: {g:,.1f} g" for m, g in q.metals_recovered_g.items()), body))

    s.append(Paragraph("Compliance and data security", h2))
    c = q.compliance
    s.append(Paragraph("<b>Frameworks:</b> " + escape("; ".join(c["frameworks"])), body))
    for o in obs:
        tag = "source checked" if o["status"] == "verified" else "confirm with counsel"
        s.append(Paragraph(f"<b>{escape(o['rule'])}</b> ({tag}): {escape(o['what'])} Reway provides: {escape(o['reway_evidence'])}.", body))
    s.append(Paragraph(f"<b>Data sanitization:</b> {escape(c['data_sanitization']['standard'])} for "
                       f"{c['data_sanitization']['units_requiring_sanitization']} unit(s); {escape(c['data_sanitization']['evidence'])}.", body))
    if c["hazardous_handling"]:
        s.append(Paragraph("<b>Hazardous handling flagged:</b> " + escape("; ".join(c["hazardous_handling"])), body))
    s.append(Paragraph("<b>Chain of custody:</b>", body))
    for i, step in enumerate(c["chain_of_custody"], 1):
        s.append(Paragraph(f"{i}. {escape(step)}", body))

    if q.warnings:
        s.append(Paragraph("Notes", h2))
        for w in q.warnings:
            s.append(Paragraph("- " + escape(w), body))
    s += [Spacer(1, 10), Paragraph(
        "This is a non-binding estimate generated from photos and indicative material data. Values depend on physical "
        "inspection, market prices and condition at intake. Negative values are handling fees. CO2e figures are indicative "
        "averages. " + escape(c["disclaimer"]), small)]
    doc.build(s)
    return buf.getvalue()
