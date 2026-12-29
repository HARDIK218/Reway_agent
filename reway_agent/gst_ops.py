"""India GST operations for e-waste & scrap recyclers (1 Nov 2026 & 1 Jan 2027 rules).

Covers:
  - Self-invoice (Sec. 31(3)(f)) + Payment Voucher (Sec. 31(3)(g)) for unregistered RCM purchases
  - Inward RCM e-Invoice JSON draft (mandatory from 1 Jan 2027 for >₹5 Cr turnover buyers)
  - 2% GST TDS / GSTR-7 export on registered contracts >₹2.5L (excl. GST)
  - Sec. 15(3)(b) simplified post-supply discount / assay / short-weight credit & debit notes
"""
import csv
import io
import json
import uuid
from datetime import datetime, timezone

from . import audit, deal_engine, store

HSN_MAP = {"8549": "8549", "72_81": "7404"}  # 8549 e-waste; 7404 default metal scrap


def init_tables() -> None:
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS tax_documents (
                id TEXT PRIMARY KEY,
                deal_id TEXT NOT NULL,
                doc_type TEXT NOT NULL,
                doc_no TEXT NOT NULL,
                hsn_code TEXT DEFAULT '8549',
                taxable_inr REAL DEFAULT 0.0,
                gst_inr REAL DEFAULT 0.0,
                tds_inr REAL DEFAULT 0.0,
                ref_invoice_no TEXT DEFAULT '',
                reason TEXT DEFAULT '',
                payload_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            )
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def list_tax_docs(deal_id: str) -> list[dict]:
    init_tables()
    with store._conn() as c:
        rows = c.execute("SELECT * FROM tax_documents WHERE deal_id=? ORDER BY created_at DESC", (deal_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        out.append(d)
    return out


def build_rcm_bundle(
    deal_id: str,
    buyer_gstin: str = "",
    supplier_name: str = "",
    supplier_state: str = "07",
    buyer_state: str = "07",
    actor: str = "staff",
) -> dict:
    """Create self-invoice + payment voucher + inward RCM e-Invoice JSON (1 Jan 2027 NIC-style schema)."""
    init_tables()
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    tax = deal.get("tax_summary") or deal_engine.compute_gst_summary(deal["active_bid_inr"], deal.get("seller_type", "registered"), deal.get("hsn_scope", "8549"))
    if tax["seller_type"] != "unregistered":
        raise ValueError("RCM self-invoice bundle applies only when Seller GST is set to Unregistered.")
    taxable = float(deal["active_bid_inr"])
    if taxable <= 0:
        raise ValueError("Deal bid must be positive to generate RCM self-invoice.")

    hsn = HSN_MAP.get(tax["hsn_scope"], "8549")
    inter_state = supplier_state.strip() != buyer_state.strip()
    gst_tot = round(taxable * 0.18, 2)
    igst = gst_tot if inter_state else 0.0
    cgst = 0.0 if inter_state else round(gst_tot / 2.0, 2)
    sgst = 0.0 if inter_state else round(gst_tot - cgst, 2)
    doc_id = uuid.uuid4().hex[:10]
    today = datetime.now().strftime("%d/%m/%Y")
    self_inv_no = f"RCM-{deal['ref_code'].split('-')[-1]}-{doc_id[:4].upper()}"
    voucher_no = f"PV-{deal['ref_code'].split('-')[-1]}-{doc_id[:4].upper()}"

    einvoice_json = {
        "Version": "1.1",
        "TranDtls": {"TaxSch": "GST", "SupTyp": "B2B", "RegRev": "Y", "RcmInward": "Y"},
        "DocDtls": {"Typ": "INV", "No": self_inv_no, "Dt": today},
        "SellerDtls": {"Gstin": "URP", "LglNm": (supplier_name or deal["client_name"] or "Unregistered Supplier")[:100], "Stcd": supplier_state[:2] or "07"},
        "BuyerDtls": {"Gstin": (buyer_gstin or deal["client_gstin"] or "07AABCR0000A1Z5")[:15], "LglNm": "Reway Operations", "Stcd": buyer_state[:2] or "07"},
        "ItemList": [{
            "SlNo": "1",
            "PrdDesc": f"ITAD / E-Waste lot ({deal['ref_code']}, {deal['total_units']} units, {deal['total_mass_kg']} kg)",
            "IsServc": "N",
            "HsnCd": hsn,
            "Qty": round(float(deal["total_mass_kg"]), 2),
            "Unit": "KGS",
            "UnitPrice": round(taxable / max(float(deal["total_mass_kg"]), 1.0), 2),
            "TotAmt": round(taxable, 2),
            "AssAmt": round(taxable, 2),
            "GstRt": 18,
            "IgstAmt": igst,
            "CgstAmt": cgst,
            "SgstAmt": sgst,
            "TotItemVal": round(taxable + gst_tot, 2),
        }],
        "ValDtls": {"AssVal": round(taxable, 2), "IgstVal": igst, "CgstVal": cgst, "SgstVal": sgst, "TotInvVal": round(taxable + gst_tot, 2)},
        "PaymentVoucher": {"No": voucher_no, "Dt": today, "PaidTo": supplier_name or "Unregistered Supplier", "AmountINR": round(taxable, 2)},
        "Note": "Draft inward RCM e-Invoice (mandatory 1 Jan 2027 for >₹5 Cr buyers). Submit via IRP before filing.",
    }
    now = _now()
    with store._conn() as c:
        c.execute(
            """INSERT INTO tax_documents (id, deal_id, doc_type, doc_no, hsn_code, taxable_inr, gst_inr, tds_inr, ref_invoice_no, reason, payload_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, deal_id, "rcm_bundle", self_inv_no, hsn, round(taxable, 2), gst_tot, 0.0, voucher_no, "1 Nov 2026 RCM self-invoice + payment voucher", json.dumps(einvoice_json), now),
        )
    audit.record_event(deal_id, actor, "rcm_bundle_created", {"doc_no": self_inv_no, "hsn": hsn, "rcm_gst_inr": gst_tot})
    return {"id": doc_id, "doc_type": "rcm_bundle", "doc_no": self_inv_no, "voucher_no": voucher_no, "taxable_inr": round(taxable, 2), "gst_inr": gst_tot, "einvoice": einvoice_json, "created_at": now}


def create_credit_note(
    deal_id: str,
    doc_type: str = "credit_note",
    amount_inr: float = 0.0,
    reason: str = "Post-supply assay / short-weight adjustment (Sec. 15(3)(b))",
    ref_invoice_no: str = "",
    actor: str = "staff",
) -> dict:
    """Create Sec. 15(3)(b) simplified post-supply credit or debit note (Finance Act 2026)."""
    init_tables()
    if doc_type not in ("credit_note", "debit_note"):
        raise ValueError("doc_type must be 'credit_note' or 'debit_note'.")
    amt = round(float(amount_inr or 0.0), 2)
    if amt <= 0:
        raise ValueError("Adjustment amount must be greater than ₹0.")
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    hsn = HSN_MAP.get(deal.get("hsn_scope", "8549"), "8549")
    gst_adj = round(amt * 0.18, 2)
    doc_id = uuid.uuid4().hex[:10]
    prefix = "CN" if doc_type == "credit_note" else "DN"
    doc_no = f"{prefix}-{deal['ref_code'].split('-')[-1]}-{doc_id[:4].upper()}"
    payload = {
        "section": "CGST Sec. 15(3)(b) (Finance Act 2026 — no prior agreement required)",
        "ref_invoice_no": ref_invoice_no[:60],
        "buyer_itc_reversal_required": doc_type == "credit_note",
        "gst_rate_pct": 18,
        "total_incl_gst_inr": round(amt + gst_adj, 2),
    }
    now = _now()
    with store._conn() as c:
        c.execute(
            """INSERT INTO tax_documents (id, deal_id, doc_type, doc_no, hsn_code, taxable_inr, gst_inr, tds_inr, ref_invoice_no, reason, payload_json, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, deal_id, doc_type, doc_no, hsn, amt, gst_adj, 0.0, ref_invoice_no[:60], reason[:200], json.dumps(payload), now),
        )
    audit.record_event(deal_id, actor, doc_type + "_created", {"doc_no": doc_no, "taxable_inr": amt, "gst_inr": gst_adj})
    return {"id": doc_id, "doc_type": doc_type, "doc_no": doc_no, "hsn_code": hsn, "taxable_inr": amt, "gst_inr": gst_adj, "reason": reason[:200], "payload": payload, "created_at": now}


def render_gstr7_csv(deal_id: str) -> bytes:
    """Monthly GSTR-7 TDS row export (2% GST TDS on registered contracts >₹2.5L excl. GST)."""
    deal = deal_engine.get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    tax = deal.get("tax_summary") or {}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Deal Ref", "Deductee GSTIN", "Deductee Name", "HSN Scope", "Contract Taxable Value (INR)", "TDS Rate (%)", "CGST TDS (INR)", "SGST TDS (INR)", "IGST TDS (INR)", "Total TDS (INR)", "Due Date Note"])
    tds = float(tax.get("gst_tds_inr") or 0.0)
    half = round(tds / 2.0, 2)
    w.writerow([
        deal["ref_code"], deal.get("client_gstin") or "PENDING_GSTIN", deal.get("client_name") or "Corporate Seller",
        tax.get("hsn_label", "HSN 8549"), round(float(deal["active_bid_inr"]), 2),
        "2.0" if tds > 0 else "0.0", half if tds > 0 else 0.0, round(tds - half, 2) if tds > 0 else 0.0, 0.0, tds,
        "File GSTR-7 by 10th of next month (Form REG-07 required)",
    ])
    return buf.getvalue().encode("utf-8")
