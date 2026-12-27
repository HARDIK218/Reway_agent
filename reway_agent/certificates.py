"""Tamper-evident DPDP May 2027 CoD, Recycling Certificate & SEBI BRSR Core Scope 3 Pack with QR verification."""
import csv
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import audit, co2 as co2m, deal_engine, store
from .catalog import devices

GREEN = colors.HexColor("#11643e")
SLATE = colors.HexColor("#1e293b")
LIGHT = colors.HexColor("#f3f7f5")
VALID_TYPES = ("dpdp_cod", "recycling_cert", "brsr_pack")
TYPE_LABELS = {
    "dpdp_cod": "DPDP Act 2023 Certificate of Data Destruction",
    "recycling_cert": "Certificate of E-Waste Recycling (Form-6 Summary)",
    "brsr_pack": "SEBI BRSR Core Scope 3 Cat. 5 Disclosure Pack",
}


def init_tables() -> None:
    audit.init_tables()
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS certificates (
                id TEXT PRIMARY KEY,
                deal_id TEXT NOT NULL,
                cert_type TEXT NOT NULL,
                batch_no TEXT NOT NULL,
                sha256_hash TEXT NOT NULL,
                asset_count INTEGER DEFAULT 0,
                total_weight_kg REAL DEFAULT 0.0,
                summary_json TEXT NOT NULL,
                issued_at TEXT NOT NULL,
                issued_by TEXT DEFAULT 'Reway Compliance'
            )
        """)


def _compute_brsr_summary(deal: dict, recon: dict) -> dict:
    from .catalog import prices
    cats = devices()["categories"]
    rec_rates = prices().get("recovery_rate", {})
    route_kg = {"reuse": 0.0, "recycle": 0.0, "hazard": 0.0}
    co2_lo = co2_hi = 0.0
    for ln in deal["lines"]:
        if ln["category"] == "review_required" or ln["category"] not in cats:
            continue
        c = cats[ln["category"]]
        route = "resell" if ln["condition"] == "working" and ln["basis"] in ("market", "refurb_listing", "seed_resale") else ("hazard_handling" if c["hazard"] else "recycle")
        key = "reuse" if route == "resell" else ("hazard" if route == "hazard_handling" else "recycle")
        route_kg[key] += float(ln["total_kg"])
        rec_g = {m: g * float(rec_rates.get(m, 0.85)) for m, g in c["materials_g"].items() if g}
        part = co2m.line(ln["category"], route, int(ln["qty"]), rec_g, c["embodied_co2_kg"], ln["age_band"])
        co2_lo += part["low"]
        co2_hi += part["high"]
    est_total = sum(route_kg.values())
    has_wb = recon["slip_count"] > 0 and recon["weighbridge_net_kg"] > 0
    total_kg = recon["weighbridge_net_kg"] if has_wb else float(deal["total_mass_kg"])
    if has_wb and est_total > 0:
        scale = total_kg / est_total
        scaled_route_kg = {k: round(v * scale, 2) for k, v in route_kg.items()}
        co2_lo *= scale
        co2_hi *= scale
    else:
        scaled_route_kg = {k: round(v, 2) for k, v in route_kg.items()}
    return {
        "basis": "primary_weighbridge" if has_wb else "estimated_asset_register",
        "total_weight_kg": round(total_kg, 2),
        "total_weight_mt": round(total_kg / 1000.0, 4),
        "route_kg": scaled_route_kg,
        "estimated_route_kg": {k: round(v, 2) for k, v in route_kg.items()},
        "co2_avoided_low_kg": round(co2_lo, 1),
        "co2_avoided_high_kg": round(co2_hi, 1),
        "sources": co2m.sources(),
    }


def issue_certificate(deal_id: str, cert_type: str = "dpdp_cod", issued_by: str = "Reway Operations") -> dict:
    init_tables()
    if cert_type not in VALID_TYPES:
        raise ValueError(f"cert_type must be one of {VALID_TYPES}.")
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    recon = audit.reconciliation(deal_id)
    brsr = _compute_brsr_summary(deal, recon)
    cert_id = uuid.uuid4().hex[:14]
    batch_no = f"RW-{cert_type.split('_')[0].upper()}-{deal['ref_code'].split('-')[-1]}-{cert_id[:4].upper()}"
    issued_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Canonical immutable snapshot (never stores prices, margins, or internal costs)
    summary = {
        "cert_id": cert_id,
        "cert_type": cert_type,
        "batch_no": batch_no,
        "deal_ref": deal["ref_code"],
        "client_name": deal["client_name"] or "Authorized Corporate Client",
        "issued_at": issued_at,
        "issued_by": issued_by,
        "asset_count": recon["data_bearing_count"] if cert_type == "dpdp_cod" else recon["expected_assets"],
        "sanitized_count": recon["sanitized_count"],
        "pending_wipe_count": recon["pending_wipe_count"],
        "pending_serials_count": len(recon["pending_serials"]),
        "total_weight_kg": brsr["total_weight_kg"],
        "weight_basis": brsr["basis"],
        "weight_variance_pct": recon["weight_variance_pct"],
        "route_kg": brsr["route_kg"],
        "co2_avoided_low_kg": brsr["co2_avoided_low_kg"],
        "co2_avoided_high_kg": brsr["co2_avoided_high_kg"],
        "audit_chain_head": recon["chain"]["head_hash"],
        "audit_chain_valid": recon["chain"]["valid"],
        "disclaimer": "Non-binding prototype certificate generated by Reway platform. Binding statutory certificates require authorized signatory & CPCB registration ID.",
    }
    canon = json.dumps(summary, sort_keys=True, separators=(",", ":"))
    sha = hashlib.sha256(canon.encode("utf-8")).hexdigest()

    with store._conn() as c:
        c.execute(
            """INSERT INTO certificates (id, deal_id, cert_type, batch_no, sha256_hash, asset_count, total_weight_kg, summary_json, issued_at, issued_by)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (cert_id, deal_id, cert_type, batch_no, sha, summary["asset_count"], summary["total_weight_kg"], canon, issued_at, issued_by),
        )
    audit.record_event(deal_id, issued_by, "certificate_issued", {"cert_id": cert_id, "cert_type": cert_type, "sha256": sha})
    return get_certificate(cert_id)  # type: ignore[return-value]


def get_certificate(cert_id: str) -> dict | None:
    init_tables()
    with store._conn() as c:
        row = c.execute("SELECT * FROM certificates WHERE id=?", (cert_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["summary"] = json.loads(d["summary_json"])
    return d


def list_certificates(deal_id: str) -> list[dict]:
    init_tables()
    with store._conn() as c:
        rows = c.execute("SELECT * FROM certificates WHERE deal_id=? ORDER BY issued_at DESC", (deal_id,)).fetchall()
    return [dict(r, summary=json.loads(r["summary_json"])) for r in rows]


def public_verify(cert_id: str) -> dict | None:
    """Strictly redacted public verification payload — NO serials, NO prices, NO internal costs."""
    cert = get_certificate(cert_id)
    if not cert:
        return None
    recomputed = hashlib.sha256(cert["summary_json"].encode("utf-8")).hexdigest()
    s = cert["summary"]
    return {
        "valid": recomputed == cert["sha256_hash"],
        "hash_match": recomputed == cert["sha256_hash"],
        "cert_id": cert["id"],
        "cert_type": cert["cert_type"],
        "title": TYPE_LABELS.get(cert["cert_type"], cert["cert_type"]),
        "batch_no": cert["batch_no"],
        "deal_ref": s.get("deal_ref"),
        "client_name": s.get("client_name"),
        "issued_at": cert["issued_at"],
        "issued_by": cert["issued_by"],
        "asset_count": s.get("asset_count"),
        "sanitized_count": s.get("sanitized_count"),
        "pending_wipe_count": s.get("pending_wipe_count"),
        "total_weight_kg": s.get("total_weight_kg"),
        "weight_basis": s.get("weight_basis"),
        "weight_variance_pct": s.get("weight_variance_pct"),
        "co2_avoided_low_kg": s.get("co2_avoided_low_kg"),
        "co2_avoided_high_kg": s.get("co2_avoided_high_kg"),
        "audit_chain_valid": s.get("audit_chain_valid"),
        "sha256_hash": cert["sha256_hash"],
        "disclaimer": s.get("disclaimer"),
    }


def _qr_drawing(url: str, size: float = 28 * mm) -> Drawing:
    qr = QrCodeWidget(url)
    bounds = qr.getBounds()
    w, h = bounds[2] - bounds[0], bounds[3] - bounds[1]
    d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    d.add(qr)
    return d


def render_certificate_pdf(cert_id: str, verify_url: str) -> bytes:
    cert = get_certificate(cert_id)
    if not cert:
        raise ValueError("Certificate not found.")
    s = cert["summary"]
    assets = audit.list_assets(cert["deal_id"])
    cats = devices()["categories"]

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], textColor=GREEN, alignment=0, fontSize=17)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=GREEN, spaceBefore=10, fontSize=11)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=8.5, leading=12)
    cell = ParagraphStyle("c", parent=body, fontSize=7, leading=9.2)
    small = ParagraphStyle("s", parent=body, fontSize=7, textColor=colors.grey)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14*mm, rightMargin=14*mm, topMargin=14*mm, bottomMargin=14*mm,
                            title=f"Reway Certificate {cert['batch_no']}", author="Reway Compliance")
    header_tbl = Table([[
        [
            Paragraph(escape(TYPE_LABELS.get(cert["cert_type"], cert["cert_type"])), h1),
            Paragraph(f"Batch <b>{escape(cert['batch_no'])}</b> &nbsp;|&nbsp; Deal Ref: {escape(s['deal_ref'])} &nbsp;|&nbsp; Issued: {escape(cert['issued_at'][:10])}", body),
            Paragraph(f"Client: <b>{escape(s['client_name'])}</b> &nbsp;|&nbsp; SHA-256: <font size=6.5>{escape(cert['sha256_hash'][:32])}...</font>", small),
        ],
        _qr_drawing(verify_url, 26 * mm),
    ]], colWidths=[150*mm, 30*mm])
    header_tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story = [header_tbl, Paragraph(f"Scan QR or visit: {escape(verify_url)}", small), Spacer(1, 6)]

    summary_rows = [
        ["Standard / Framework", "DPDP Act 2023 s.8(7) + NIST SP 800-88 Rev.1" if cert["cert_type"] == "dpdp_cod" else ("E-Waste (Management) Rules 2022 (Form-6 Summary)" if cert["cert_type"] == "recycling_cert" else "SEBI BRSR Core Principle 6 / Scope 3 Cat. 5")],
        ["Assets Covered", f"{s['asset_count']} (Sanitized: {s['sanitized_count']}, Pending Wipe: {s['pending_wipe_count']})"],
        ["Total Weight", f"{s['total_weight_kg']:,.1f} kg ({s['weight_basis'].replace('_', ' ')})"],
        ["Weighbridge Variance", "No slip recorded" if s["weight_variance_pct"] is None else f"{s['weight_variance_pct']:+.2f}%"],
        ["CO2e Avoided (range)", f"{s['co2_avoided_low_kg']:,.1f} to {s['co2_avoided_high_kg']:,.1f} kg CO2e"],
        ["Audit Chain Integrity", "VERIFIED" if s["audit_chain_valid"] else "REVIEW REQUIRED"],
    ]
    st = Table(summary_rows, colWidths=[56*mm, 126*mm])
    st.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(st)

    if cert["cert_type"] == "dpdp_cod":
        if s["pending_wipe_count"] > 0:
            story.append(Paragraph(
                f"<b>WARNING — INCOMPLETE ERASURE:</b> {s['pending_wipe_count']} data-bearing asset(s) still lack verified wipe or shred logs and are marked PENDING below.",
                ParagraphStyle("w", parent=body, textColor=colors.HexColor("#a52424"), spaceBefore=8),
            ))
        story.append(Paragraph("Serialized Asset Sanitization Ledger", h2))
        rows = [["Serial No", "Drive Serial", "Category", "Status", "Method / Tool", "Ref"]]
        for a in assets:
            if not cats.get(a["category"], {}).get("data_bearing"):
                continue
            rows.append([
                Paragraph(escape(a["serial_no"]), cell),
                Paragraph(escape(a["drive_serial"] or "-"), cell),
                Paragraph(escape(a["category"]), cell),
                a["status"].upper(),
                Paragraph(escape(a["wipe_method"] or "PENDING WIPE"), cell),
                Paragraph(escape(a["wipe_report_ref"] or "-"), cell),
            ])
        at = Table(rows, colWidths=[30*mm, 28*mm, 24*mm, 20*mm, 48*mm, 32*mm], repeatRows=1)
        at.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 6.8), ("GRID", (0, 0), (-1, -1), 0.2, colors.lightgrey),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
        ]))
        story.append(at)
    else:
        rk = s["route_kg"]
        story.append(Paragraph("Disposition & Weight Split (kg)", h2))
        rt = Table([
            ["Pathway", "Weight (kg)", "Weight (MT)"],
            ["Reuse / Refurbishment", f"{rk['reuse']:,.1f}", f"{rk['reuse']/1000:.4f}"],
            ["Material Recovery / Recycling", f"{rk['recycle']:,.1f}", f"{rk['recycle']/1000:.4f}"],
            ["Hazardous Fraction Handling", f"{rk['hazard']:,.1f}", f"{rk['hazard']/1000:.4f}"],
            ["Total", f"{sum(rk.values()):,.1f}", f"{sum(rk.values())/1000:.4f}"],
        ], colWidths=[72*mm, 55*mm, 55*mm])
        rt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), SLATE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ]))
        story.append(rt)

    story += [Spacer(1, 10), Paragraph(escape(s["disclaimer"]), small)]
    doc.build(story)
    return buf.getvalue()


def render_brsr_csv(deal_id: str) -> bytes:
    """SEBI BRSR Core Scope 3 Cat. 5 CSV export for ESG assurance teams."""
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    recon = audit.reconciliation(deal_id)
    brsr = _compute_brsr_summary(deal, recon)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Deal Ref", "Client", "Site", "Category", "Qty", "Est Weight (kg)", "Weight Basis", "Condition", "Valuation Route", "Audit Chain Valid"])
    for ln in deal["lines"]:
        route = "reuse" if ln["condition"] == "working" and ln["basis"] in ("market", "refurb_listing", "seed_resale") else "recycling"
        w.writerow([
            deal["ref_code"], deal["client_name"], ln["site"], ln["label"], ln["qty"],
            ln["total_kg"], brsr["basis"], ln["condition"], route, recon["chain"]["valid"],
        ])
    w.writerow([])
    w.writerow(["SUMMARY", "Total Weight (MT)", brsr["total_weight_mt"], "CO2e Avoided Low (kg)", brsr["co2_avoided_low_kg"], "CO2e Avoided High (kg)", brsr["co2_avoided_high_kg"], "Chain Head SHA256", recon["chain"]["head_hash"]])
    return buf.getvalue().encode("utf-8")
