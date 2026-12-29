"""Deal Desk exports:
  1. Buyer-safe Excel bid sheet (.xlsx) — explicit allowlist (zero internal margins/costs/EPR/source tabs).
  2. Buyer-facing Commercial Proposal PDF.
  3. Internal Deal Desk P&L Memo PDF (revenue/cost waterfall, stress tests, risk flags).
"""
import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .deal_engine import buyer_safe_lines

GREEN = colors.HexColor("#11643e")
SLATE = colors.HexColor("#334155")
LIGHT = colors.HexColor("#f3f7f5")


def _inr(v: float) -> str:
    return f"-Rs. {abs(v):,.0f}" if round(v) < 0 else f"Rs. {v:,.0f}"


def render_buyer_xlsx(deal: dict) -> bytes:
    """Styled corporate RFQ bid sheet with explicit buyer-safe columns only."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    hdr_fill = PatternFill("solid", fgColor="11643E")
    hdr_font = Font(color="FFFFFF", bold=True)
    bold = Font(bold=True)

    # Sheet 1: Commercial Summary
    ws0 = wb.active
    ws0.title = "Commercial_Summary"
    rows = buyer_safe_lines(deal)
    sub_total = round(sum(r["line_total_inr"] for r in rows), 2)
    gst_total = round(sum(r["gst_inr"] for r in rows), 2)
    grand_total = round(sub_total + gst_total, 2)

    ws0.append(["Reway ITAD & E-Waste — Commercial Bid Summary"])
    ws0["A1"].font = Font(size=14, bold=True, color="11643E")
    ws0.append(["Bid Reference", deal["ref_code"]])
    ws0.append(["Tender / Lot", deal["title"]])
    ws0.append(["Client", deal["client_name"] or "Corporate Client"])
    ws0.append(["Total Units", deal["total_units"]])
    ws0.append(["Estimated Weight (kg)", deal["total_mass_kg"]])
    ws0.append(["Bid Tier Basis", f"Net Buyback Offer (ex-GST)"])
    ws0.append(["Offer Subtotal (INR)", sub_total])
    ws0.append([f"GST @ {deal.get('gst_pct', 18):.0f}% (INR)", gst_total])
    ws0.append(["Total Offer incl. GST (INR)", grand_total])
    ws0.append(["Data Sanitization SLA", "NIST SP 800-88 Rev.2 (IEEE 2883) / DPDP Rules 2025 serialized CoD"])
    ws0.append(["Tax / HSN Note", "HSN 8549 (e-waste) / Ch. 72-81 (scrap) — confirm registered 2% TDS (>Rs.2.5L) vs unregistered 18% cash RCM"])
    ws0.append(["Compliance SLA", "CPCB E-Waste Rules 2022 handover + Form-6 + BRSR Core P2/P6 isolated weights"])
    ws0.append(["Validity", "15 calendar days from quote date (subject to physical intake inspection)"])
    for row_idx in range(2, 14):
        ws0.cell(row_idx, 1).font = bold
    ws0.column_dimensions["A"].width = 30
    ws0.column_dimensions["B"].width = 58

    # Sheet 2: Itemized Bid Schedule
    ws = wb.create_sheet("Bid_Schedule")
    cols = [
        "Pickup Site", "Asset Category", "Model / Description", "Qty", "Condition",
        "Unit Bid (INR)", "Line Total (INR)", "GST (INR)", "Total incl. GST (INR)", "Compliance SLA",
    ]
    ws.append(cols)
    for ci in range(1, len(cols) + 1):
        cell = ws.cell(1, ci)
        cell.fill = hdr_fill
        cell.font = hdr_font
    for r in rows:
        ws.append([
            r["site"], r["item"], r["model"], r["qty"], r["condition"],
            r["unit_bid_inr"], r["line_total_inr"], r["gst_inr"], r["total_incl_gst_inr"], r["sla"],
        ])
    ws.append(["TOTAL", "", "", deal["total_units"], "", "", sub_total, gst_total, grand_total, ""])
    last = ws.max_row
    for ci in range(1, len(cols) + 1):
        ws.cell(last, ci).font = bold
    for col_letter, width in zip("ABCDEFGHIJ", [24, 22, 34, 8, 12, 15, 16, 13, 18, 30]):
        ws.column_dimensions[col_letter].width = width

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def render_proposal_pdf(deal: dict) -> bytes:
    """Buyer-facing commercial proposal PDF (allowlisted fields only)."""
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=GREEN, alignment=0, fontSize=18)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=GREEN, spaceBefore=10, fontSize=12)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=8.5, leading=12)
    cell = ParagraphStyle("c", parent=body, fontSize=7.5, leading=10)
    small = ParagraphStyle("s", parent=body, fontSize=7, textColor=colors.grey)

    rows = buyer_safe_lines(deal)
    sub_total = round(sum(r["line_total_inr"] for r in rows), 2)
    gst_total = round(sum(r["gst_inr"] for r in rows), 2)
    grand_total = round(sub_total + gst_total, 2)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm, topMargin=15*mm, bottomMargin=15*mm,
                            title=f"Reway Proposal {deal['ref_code']}", author="Reway")
    s = [
        Paragraph("Reway ITAD &amp; E-Waste: Commercial Proposal", h1),
        Paragraph(f"Ref: <b>{escape(deal['ref_code'])}</b> &nbsp;|&nbsp; Tender: {escape(deal['title'])} &nbsp;|&nbsp; Client: {escape(deal['client_name'] or 'Corporate Client')}", body),
        Spacer(1, 6),
    ]
    summary = [
        ["Net Buyback Offer (ex-GST)", _inr(sub_total)],
        [f"GST @ {deal.get('gst_pct', 18):.0f}%", _inr(gst_total)],
        ["Total Payable incl. GST", _inr(grand_total)],
        ["Scope", f"{deal['total_units']} units | {deal['total_mass_kg']:,.1f} kg est."],
        ["Data Destruction Assurance", "DPDP Rules 2025 (G.S.R. 846(E)) / NIST SP 800-88 Rev.2 (IEEE 2883) QR-verified CoD"],
        ["Environmental Assurance", "CPCB E-Waste Rules 2022 + BRSR Core P2/P6 isolated primary weights"],
    ]
    t = Table(summary, colWidths=[65*mm, 115*mm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (0, -1), colors.grey),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    s += [t, Paragraph("Itemized Bid Schedule", h2)]

    tbl = [["Site", "Item / Model", "Qty", "Cond.", "Unit Bid", "Total (ex-GST)"]]
    for r in rows:
        tbl.append([
            Paragraph(escape(r["site"]), cell),
            Paragraph(f"<b>{escape(r['item'])}</b><br/><font size=6.5 color='grey'>{escape(r['model'][:60])}</font>", cell),
            str(r["qty"]),
            r["condition"],
            _inr(r["unit_bid_inr"]),
            _inr(r["line_total_inr"]),
        ])
    it = Table(tbl, colWidths=[34*mm, 58*mm, 12*mm, 18*mm, 28*mm, 30*mm], repeatRows=1)
    it.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    s += [it, Spacer(1, 10), Paragraph(
        "Terms: Indicative commercial offer valid for 15 days. Final settlement follows serialized dock verification, "
        "weighbridge intake, and functional grading. Negative line items represent safe handling / destruction service fees.", small)]
    doc.build(s)
    return buf.getvalue()


def render_internal_memo_pdf(deal: dict) -> bytes:
    """CONFIDENTIAL internal Deal Desk P&L Memo — includes costs, EPR, margins, stress tests & risk flags."""
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=SLATE, alignment=0, fontSize=17)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=GREEN, spaceBefore=10, fontSize=11.5)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=8.5, leading=12)
    cell = ParagraphStyle("c", parent=body, fontSize=7, leading=9.5)
    small = ParagraphStyle("s", parent=body, fontSize=7, textColor=colors.grey)

    active = deal["active_bid_inr"]
    proj_profit = round(deal["max_break_even_inr"] - active, 2)
    proj_margin = round(100.0 * proj_profit / max(deal["total_gross_inr"] + deal["total_epr_inr"], 1.0), 1)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14*mm, rightMargin=14*mm, topMargin=14*mm, bottomMargin=14*mm,
                            title=f"INTERNAL Deal Memo {deal['ref_code']}", author="Reway Deal Desk")
    s = [
        Paragraph(f"CONFIDENTIAL — Internal Deal Desk Memo ({escape(deal['ref_code'])})", h1),
        Paragraph(f"<b>{escape(deal['title'])}</b> &nbsp;|&nbsp; Status: {escape(deal['status'].upper())} &nbsp;|&nbsp; Tier: {escape(deal['bid_mode'].upper())} &nbsp;|&nbsp; Wipe: {escape(deal['wipe_mode'])} &nbsp;|&nbsp; EPR: {'ON' if deal['include_epr'] else 'OFF'}", body),
        Spacer(1, 5),
    ]
    tax = deal.get("tax_summary") or {}
    wf = [
        ["Gross Recovery (Resale / Floor)", _inr(deal["total_gross_inr"])],
        ["+ CPCB EPR Credits", _inr(deal["total_epr_inr"])],
        ["− Refurbishment Cost", _inr(-deal["total_refurb_inr"])],
        ["− Data Wipe Cost", _inr(-deal["total_wipe_inr"])],
        ["− Hazard Handling Cost", _inr(-deal["total_hazard_inr"])],
        ["− Multi-Site Logistics", _inr(-deal["total_logistics_inr"])],
        ["= Break-Even Max Bid", _inr(deal["max_break_even_inr"])],
        ["Bid Tiers (Agg / Target / Safe)", f"{_inr(deal['bid_aggressive_inr'])} / {_inr(deal['bid_target_inr'])} / {_inr(deal['bid_safe_inr'])}"],
        ["Selected Bid & Projected Profit", f"{_inr(active)}  ->  Profit {_inr(proj_profit)} ({proj_margin}% of gross)"],
        ["GST Working Capital (1 Nov 2026)", f"{tax.get('seller_type','registered').upper()} | {tax.get('hsn_label','HSN 8549')} | Cash RCM: {_inr(tax.get('rcm_cash_inr',0))} | 2% TDS: {_inr(tax.get('gst_tds_inr',0))}"],
    ]
    t = Table(wf, colWidths=[72*mm, 110*mm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
    ]))
    s += [t, Paragraph("Downside Stress Tests (at Selected Bid)", h2)]
    st_rows = [["Scenario", "Impact", "Projected Profit", "Note"]]
    for sc in deal["stress"]:
        st_rows.append([
            Paragraph(escape(sc["scenario"]), cell),
            _inr(sc["impact_inr"]),
            _inr(sc["profit_inr"]),
            Paragraph(escape(sc["note"]), cell),
        ])
    st = Table(st_rows, colWidths=[54*mm, 24*mm, 26*mm, 78*mm], repeatRows=1)
    st.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), SLATE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5), ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
    ]))
    s += [st, Paragraph("Site-wise Logistics Allocation", h2)]
    si_rows = [["Site", "Resolved", "km", "kg", "Vehicle", "Mid Est."]]
    for si in deal["sites"]:
        si_rows.append([
            Paragraph(escape(si["site"]), cell),
            Paragraph(escape(si["resolved"][:45]), cell),
            f"{si['distance_km']:.1f}",
            f"{si['kg']:.1f}",
            Paragraph(escape(si["vehicle"]), cell),
            _inr(si["cost_mid_inr"]),
        ])
    si_t = Table(si_rows, colWidths=[30*mm, 48*mm, 14*mm, 16*mm, 52*mm, 22*mm], repeatRows=1)
    si_t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5), ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
    ]))
    s += [si_t, Paragraph("Line-Level P&L & Risk Flags", h2)]
    ln_rows = [["Item", "Site", "Qty", "Gross", "EPR", "Costs", "Net", "Flags"]]
    for ln in deal["lines"]:
        costs = ln["refurb_cost_inr"] + ln["wipe_cost_inr"] + ln["hazard_cost_inr"] + ln["freight_alloc_inr"]
        ln_rows.append([
            Paragraph(f"{escape(ln['label'])}<br/><font size=6 color='grey'>{escape((ln['model'] or '-')[:35])}</font>", cell),
            Paragraph(escape(ln["site"][:18]), cell),
            str(ln["qty"]),
            _inr(ln["gross_used_inr"]),
            _inr(ln["epr_inr"]),
            _inr(costs),
            _inr(ln["net_floor_inr"]),
            Paragraph(escape(", ".join(ln["risk_flags"]) or "ok"), cell),
        ])
    lt = Table(ln_rows, colWidths=[40*mm, 24*mm, 10*mm, 20*mm, 16*mm, 20*mm, 20*mm, 32*mm], repeatRows=1)
    lt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), SLATE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 6.8), ("GRID", (0, 0), (-1, -1), 0.2, colors.lightgrey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
    ]))
    s += [lt, Spacer(1, 8), Paragraph("INTERNAL ONLY — DO NOT SHARE WITH CLIENT OR BIDDER.", small)]
    doc.build(s)
    return buf.getvalue()
