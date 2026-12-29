"""Serialized asset ledger, wipe-log ingestion, weighbridge OCR parsing, and tamper-evident audit chain."""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone

from . import store
from .catalog import devices

GENESIS_HASH = "0" * 64
VALID_STATUSES = frozenset({"expected", "picked_up", "missing", "extra", "weighed", "wiped", "shredded", "resold", "recycled"})

_WIPE_ALIASES = {
    "serial": ("serial no", "serial number", "serial#", "serial", "s/n", "sn", "service tag", "imei", "system serial"),
    "drive_serial": ("drive serial", "hdd serial", "ssd serial", "disk serial", "target serial"),
    "asset_tag": ("asset tag", "asset id", "asset code", "tag"),
    "status": ("status", "erasure status", "wipe status", "result", "outcome", "verification"),
    "method": ("method", "erasure method", "standard", "algorithm", "purge method"),
    "tool": ("tool", "software", "vendor", "product"),
    "timestamp": ("timestamp", "date", "completed", "erased at", "finished", "end time"),
    "report_ref": ("report id", "report ref", "certificate id", "job id", "uuid", "log id"),
    "verified_by": ("verified by", "verifier", "technician", "operator"),
    "validated_by": ("validated by", "validator", "qa by", "reviewer", "supervisor"),
    "key_escrow_purged": ("key escrow purged", "escrow purged", "key purged", "bitlocker purged"),
}


def _ensure_column(c, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    if col not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def inspect_photo_exif(image_bytes: bytes) -> dict:
    """Basic EXIF & timestamp-tamper check for weighbridge / evidence photos (July–Oct 2026 CPCB audit focus)."""
    sha = hashlib.sha256(image_bytes).hexdigest()
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(image_bytes))
        exif = im.getexif() or {}
        if not exif:
            return {"status": "missing_exif", "sha256": sha, "captured_at": "", "camera": "", "has_gps": False,
                    "note": "No EXIF metadata found (common on screenshots/WhatsApp forwards — keep original camera file for CPCB audit)."}
        captured = str(exif.get(36867) or exif.get(306) or "").strip()
        camera = " ".join(str(x).strip() for x in (exif.get(271), exif.get(272)) if x).strip()
        has_gps = 34853 in exif
        status = "ok" if captured else "missing_timestamp"
        note = f"Captured {captured}" + (f" · {camera}" if camera else "") + (" · GPS present" if has_gps else " · No GPS tag")
        if captured and len(captured) >= 13:
            try:
                hr = int(captured[11:13])
                if hr >= 19 or hr < 5:
                    status = "after_hours_check"
                    note += " (after-hours timestamp — verify against daylight/sunset)"
            except ValueError:
                pass
        return {"status": status, "sha256": sha, "captured_at": captured, "camera": camera, "has_gps": has_gps, "note": note}
    except Exception:
        return {"status": "unreadable", "sha256": sha, "captured_at": "", "camera": "", "has_gps": False, "note": "Could not inspect image metadata."}


def init_tables() -> None:
    with store._conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                deal_line_id INTEGER,
                serial_no TEXT NOT NULL,
                asset_tag TEXT DEFAULT '',
                drive_serial TEXT DEFAULT '',
                category TEXT NOT NULL,
                model TEXT DEFAULT '',
                site TEXT DEFAULT 'New Delhi',
                status TEXT DEFAULT 'expected',
                intake_weight_kg REAL,
                wipe_method TEXT DEFAULT '',
                wipe_tool TEXT DEFAULT '',
                wipe_status TEXT DEFAULT '',
                wipe_timestamp TEXT DEFAULT '',
                wipe_report_ref TEXT DEFAULT '',
                shred_photo_hash TEXT DEFAULT '',
                actual_route TEXT DEFAULT '',
                actual_realized_inr REAL,
                notes TEXT DEFAULT '',
                UNIQUE(deal_id, serial_no)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS weighbridge_slips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                site TEXT DEFAULT '',
                slip_no TEXT DEFAULT '',
                gross_kg REAL DEFAULT 0.0,
                tare_kg REAL DEFAULT 0.0,
                net_kg REAL NOT NULL,
                ocr_raw TEXT DEFAULT '',
                verified_by TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        _ensure_column(c, "assets", "verified_by", "TEXT DEFAULT ''")
        _ensure_column(c, "assets", "validated_by", "TEXT DEFAULT ''")
        _ensure_column(c, "assets", "key_escrow_purged", "INTEGER DEFAULT 0")
        _ensure_column(c, "assets", "mdm_status", "TEXT DEFAULT 'clear'")
        _ensure_column(c, "weighbridge_slips", "gst_einvoice_irn", "TEXT DEFAULT ''")
        _ensure_column(c, "weighbridge_slips", "electricity_kwh", "REAL DEFAULT 0.0")
        _ensure_column(c, "weighbridge_slips", "photo_exif_status", "TEXT DEFAULT ''")
        _ensure_column(c, "weighbridge_slips", "photo_sha256", "TEXT DEFAULT ''")
        c.execute("""
            CREATE TABLE IF NOT EXISTS epr_transfers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                transfer_ref TEXT NOT NULL,
                buyer_gstin TEXT DEFAULT '',
                schedule_code TEXT NOT NULL,
                weight_kg REAL NOT NULL,
                gst_einvoice_irn TEXT DEFAULT '',
                seller_otp_ok INTEGER DEFAULT 0,
                buyer_pubkey_ok INTEGER DEFAULT 0,
                cto_valid_on_date INTEGER DEFAULT 0,
                locked_immutable INTEGER DEFAULT 0,
                expires_at TEXT DEFAULT '',
                status TEXT DEFAULT 'draft',
                created_at TEXT NOT NULL
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                actor TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        _ensure_column(c, "assets", "verified_by", "TEXT DEFAULT ''")
        _ensure_column(c, "assets", "validated_by", "TEXT DEFAULT ''")
        _ensure_column(c, "assets", "key_escrow_purged", "INTEGER DEFAULT 0")
        _ensure_column(c, "assets", "mdm_status", "TEXT DEFAULT 'clear'")
        _ensure_column(c, "weighbridge_slips", "gst_einvoice_irn", "TEXT DEFAULT ''")
        _ensure_column(c, "weighbridge_slips", "electricity_kwh", "REAL DEFAULT 0.0")
        _ensure_column(c, "weighbridge_slips", "photo_exif_status", "TEXT DEFAULT ''")
        _ensure_column(c, "weighbridge_slips", "photo_sha256", "TEXT DEFAULT ''")
        c.execute("""
            CREATE TABLE IF NOT EXISTS epr_transfers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deal_id TEXT NOT NULL,
                transfer_ref TEXT NOT NULL,
                buyer_gstin TEXT DEFAULT '',
                schedule_code TEXT NOT NULL,
                weight_kg REAL NOT NULL,
                gst_einvoice_irn TEXT DEFAULT '',
                seller_otp_ok INTEGER DEFAULT 0,
                buyer_pubkey_ok INTEGER DEFAULT 0,
                cto_valid_on_date INTEGER DEFAULT 0,
                locked_immutable INTEGER DEFAULT 0,
                expires_at TEXT DEFAULT '',
                status TEXT DEFAULT 'draft',
                created_at TEXT NOT NULL
            )
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash_event(prev_hash: str, deal_id: str, actor: str, event_type: str, payload_json: str, created_at: str) -> str:
    raw = f"{prev_hash}|{deal_id}|{actor}|{event_type}|{payload_json}|{created_at}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def record_event(deal_id: str, actor: str, event_type: str, payload: dict) -> dict:
    init_tables()
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    created_at = _now()
    with store._conn() as c:
        row = c.execute("SELECT event_hash FROM audit_events WHERE deal_id=? ORDER BY id DESC LIMIT 1", (deal_id,)).fetchone()
        prev_hash = row["event_hash"] if row else GENESIS_HASH
        ev_hash = _hash_event(prev_hash, deal_id, actor, event_type, payload_json, created_at)
        c.execute(
            "INSERT INTO audit_events (deal_id, actor, event_type, payload_json, prev_hash, event_hash, created_at) VALUES (?,?,?,?,?,?,?)",
            (deal_id, actor, event_type, payload_json, prev_hash, ev_hash, created_at),
        )
    return {"prev_hash": prev_hash, "event_hash": ev_hash, "created_at": created_at}


def verify_chain(deal_id: str) -> dict:
    init_tables()
    with store._conn() as c:
        rows = c.execute("SELECT * FROM audit_events WHERE deal_id=? ORDER BY id ASC", (deal_id,)).fetchall()
    prev = GENESIS_HASH
    for r in rows:
        expected = _hash_event(prev, r["deal_id"], r["actor"], r["event_type"], r["payload_json"], r["created_at"])
        if r["prev_hash"] != prev or r["event_hash"] != expected:
            return {"valid": False, "count": len(rows), "broken_at_id": r["id"], "head_hash": prev}
        prev = r["event_hash"]
    return {"valid": True, "count": len(rows), "broken_at_id": None, "head_hash": prev}


def list_assets(deal_id: str, status_filter: str = "") -> list[dict]:
    init_tables()
    sql = "SELECT * FROM assets WHERE deal_id=?"
    params: list = [deal_id]
    if status_filter == "pending_wipe":
        cats = [k for k, v in devices()["categories"].items() if v["data_bearing"]]
        if not cats:
            return []
        ph = ",".join("?" * len(cats))
        sql += f" AND category IN ({ph}) AND status NOT IN ('wiped', 'shredded')"
        params += cats
    elif status_filter:
        sql += " AND status=?"
        params.append(status_filter)
    sql += " ORDER BY id ASC"
    with store._conn() as c:
        return [dict(r) for r in c.execute(sql, params)]


def list_slips(deal_id: str) -> list[dict]:
    init_tables()
    with store._conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM weighbridge_slips WHERE deal_id=? ORDER BY id DESC", (deal_id,))]


def upsert_asset(
    deal_id: str,
    serial_no: str,
    category: str = "laptop",
    model: str = "",
    site: str = "New Delhi",
    status: str = "picked_up",
    asset_tag: str = "",
    drive_serial: str = "",
    intake_weight_kg: float | None = None,
    notes: str = "",
    actor: str = "staff",
    verified_by: str = "",
    validated_by: str = "",
    key_escrow_purged: bool = False,
    mdm_status: str = "clear",
) -> dict:
    init_tables()
    serial_no = serial_no.strip()[:80]
    if not serial_no:
        raise ValueError("serial_no is required.")
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid asset status '{status}'.")
    if category not in devices()["categories"]:
        category = "laptop"
    with store._conn() as c:
        existing = c.execute("SELECT * FROM assets WHERE deal_id=? AND serial_no=?", (deal_id, serial_no)).fetchone()
        if existing:
            c.execute(
                """UPDATE assets SET status=?, asset_tag=COALESCE(NULLIF(?,''),asset_tag),
                   drive_serial=COALESCE(NULLIF(?,''),drive_serial), intake_weight_kg=COALESCE(?,intake_weight_kg),
                   notes=COALESCE(NULLIF(?,''),notes),
                   verified_by=COALESCE(NULLIF(?,''),verified_by),
                   validated_by=COALESCE(NULLIF(?,''),validated_by),
                   key_escrow_purged=MAX(key_escrow_purged, ?),
                   mdm_status=COALESCE(NULLIF(?,''),mdm_status) WHERE id=?""",
                (status, asset_tag, drive_serial, intake_weight_kg, notes, verified_by[:80], validated_by[:80], int(bool(key_escrow_purged)), mdm_status[:30], existing["id"]),
            )
            row = dict(c.execute("SELECT * FROM assets WHERE id=?", (existing["id"],)).fetchone())
            ev = "asset_updated"
        else:
            cur = c.execute(
                """INSERT INTO assets (deal_id, serial_no, asset_tag, drive_serial, category, model, site, status, intake_weight_kg, notes, verified_by, validated_by, key_escrow_purged, mdm_status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (deal_id, serial_no, asset_tag[:80], drive_serial[:80], category, model[:120], site[:120], "extra" if status == "picked_up" else status, intake_weight_kg, notes[:200], verified_by[:80], validated_by[:80], int(bool(key_escrow_purged)), mdm_status[:30]),
            )
            row = dict(c.execute("SELECT * FROM assets WHERE id=?", (cur.lastrowid,)).fetchone())
            ev = "asset_added_extra"
    record_event(deal_id, actor, ev, {"serial_no": serial_no, "status": row["status"], "key_escrow_purged": bool(row.get("key_escrow_purged"))})
    return row


def record_shred(deal_id: str, serial_no: str, method: str = "Physical Shredding (DIN 66399 H-4)", ref: str = "", evidence_bytes: bytes | None = None, actor: str = "staff") -> dict:
    init_tables()
    photo_hash = hashlib.sha256(evidence_bytes).hexdigest() if evidence_bytes else ""
    now = _now()
    with store._conn() as c:
        row = c.execute("SELECT * FROM assets WHERE deal_id=? AND (serial_no=? OR drive_serial=? OR asset_tag=?)",
                        (deal_id, serial_no, serial_no, serial_no)).fetchone()
        if not row:
            raise ValueError(f"Asset '{serial_no}' not found in deal.")
        c.execute(
            """UPDATE assets SET status='shredded', wipe_status='destroyed', wipe_method=?,
               wipe_tool='Physical Shredder', wipe_timestamp=?, wipe_report_ref=?, shred_photo_hash=?
               WHERE id=?""",
            (method[:120], now, ref[:120], photo_hash, row["id"]),
        )
        updated = dict(c.execute("SELECT * FROM assets WHERE id=?", (row["id"],)).fetchone())
    record_event(deal_id, actor, "asset_shredded", {"serial_no": updated["serial_no"], "method": method, "ref": ref, "photo_hash": photo_hash})
    return updated


def _map_wipe_cols(headers: list[str]) -> dict[str, int]:
    norm = [re.sub(r"[^a-z0-9/ ]+", " ", str(h or "").strip().lower()).strip() for h in headers]
    out: dict[str, int] = {}
    used: set[int] = set()
    for field, aliases in _WIPE_ALIASES.items():
        for a in aliases:
            for i, h in enumerate(norm):
                if i not in used and (h == a or a in h):
                    out[field] = i
                    used.add(i)
                    break
            if field in out:
                break
    return out


def ingest_wipe_log(deal_id: str, filename: str, data: bytes, default_tool: str = "Blancco / BitRaser", actor: str = "staff") -> dict:
    """Parse wipe report CSV (Blancco, BitRaser, Certus, or generic) and match against deal assets."""
    init_tables()
    text = data.decode("utf-8-sig", errors="replace")
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ValueError("Wipe report CSV must contain headers and at least one row.")
    hmap = _map_wipe_cols(rows[0])
    if not any(k in hmap for k in ("serial", "drive_serial", "asset_tag")):
        raise ValueError(f"Could not find a serial/drive_serial/asset_tag column in {rows[0][:8]}.")

    def cell(r, k):
        i = hmap.get(k)
        return r[i].strip() if i is not None and i < len(r) else ""

    matched = failed = 0
    unmatched: list[str] = []
    file_hash = hashlib.sha256(data).hexdigest()

    with store._conn() as c:
        for r in rows[1:]:
            sn = cell(r, "serial")
            dsn = cell(r, "drive_serial")
            tag = cell(r, "asset_tag")
            status_raw = cell(r, "status").lower() or "erased"
            ok = any(w in status_raw for w in ("pass", "success", "eras", "wiped", "purg", "clear", "complete", "destroy", "ok", "verified"))
            method = cell(r, "method") or "NIST SP 800-88 Rev.2 Purge (IEEE 2883)"
            tool = cell(r, "tool") or default_tool
            ts = cell(r, "timestamp") or _now()
            ref = cell(r, "report_ref") or f"{filename}:{file_hash[:8]}"
            ver_by = cell(r, "verified_by")
            val_by = cell(r, "validated_by")
            kp_raw = cell(r, "key_escrow_purged").lower()
            kp = 1 if kp_raw in ("1", "true", "yes", "y", "purged") else 0

            target = None
            for col, val in (("drive_serial", dsn), ("serial_no", sn), ("asset_tag", tag)):
                if val:
                    target = c.execute(f"SELECT * FROM assets WHERE deal_id=? AND {col}=?", (deal_id, val)).fetchone()
                    if target:
                        break
            if not target:
                unmatched.append(sn or dsn or tag)
                continue
            if ok:
                new_status = "shredded" if "destroy" in status_raw or "shred" in method.lower() else "wiped"
                c.execute(
                    """UPDATE assets SET status=?, wipe_status='verified', wipe_method=?, wipe_tool=?,
                       wipe_timestamp=?, wipe_report_ref=?, verified_by=COALESCE(NULLIF(?,''),verified_by),
                       validated_by=COALESCE(NULLIF(?,''),validated_by), key_escrow_purged=MAX(key_escrow_purged, ?) WHERE id=?""",
                    (new_status, method[:120], tool[:80], ts[:60], ref[:120], ver_by[:80], val_by[:80], kp, target["id"]),
                )
                matched += 1
            else:
                c.execute(
                    """UPDATE assets SET wipe_status=?, wipe_method=?, wipe_tool=?,
                       wipe_timestamp=?, wipe_report_ref=? WHERE id=?""",
                    (status_raw[:40] or "failed", method[:120], tool[:80], ts[:60], ref[:120], target["id"]),
                )
                failed += 1

    res = {"filename": filename, "sha256": file_hash, "matched": matched, "failed": failed, "unmatched": unmatched[:50], "unmatched_count": len(unmatched)}
    record_event(deal_id, actor, "wipe_log_ingested", {"filename": filename, "sha256": file_hash, "matched": matched, "failed": failed, "unmatched_count": len(unmatched)})
    return res


def parse_weighbridge_text(text: str) -> dict:
    """Extract gross, tare, net kg and slip number from weighbridge slip OCR text (handles commas & RST/SLIP/Ticket prefixes)."""
    clean = re.sub(r"(\d),(\d{3})\b", r"\1\2", text or "")
    clean = re.sub(r"(\d),(\d{3})\b", r"\1\2", clean)  # handle 1,234,567
    slip = re.search(r"\b(?:rst|slip|ticket)\s*(?:no\.?|number|#)?\s*[:#\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{2,23})", clean, re.I)
    def num(label: str) -> float | None:
        m = re.search(rf"\b{label}\s*(?:wt\.?|weight)?\s*[:\-]?\s*(\d{{1,7}}(?:\.\d{{1,2}})?)\s*(?:kg|kgs)?", clean, re.I)
        return float(m.group(1)) if m else None
    gross, tare, net = num("gross"), num("tare"), num("net")
    if net is None and gross is not None and tare is not None and gross >= tare:
        net = round(gross - tare, 2)
    return {"slip_no": slip.group(1) if slip else "", "gross_kg": gross or 0.0, "tare_kg": tare or 0.0, "net_kg": net or 0.0}


def add_weighbridge_slip(
    deal_id: str,
    site: str,
    slip_no: str,
    gross_kg: float,
    tare_kg: float,
    net_kg: float,
    ocr_raw: str = "",
    verified_by: str = "staff",
    gst_einvoice_irn: str = "",
    electricity_kwh: float = 0.0,
    photo_exif_status: str = "",
    photo_sha256: str = "",
) -> dict:
    init_tables()
    if net_kg <= 0 and gross_kg > tare_kg:
        net_kg = round(gross_kg - tare_kg, 2)
    if net_kg <= 0:
        raise ValueError("Net weight (kg) must be positive.")
    now = _now()
    irn = (gst_einvoice_irn or "").strip()[:80]
    kwh = max(0.0, float(electricity_kwh or 0.0))
    with store._conn() as c:
        cur = c.execute(
            """INSERT INTO weighbridge_slips (
                deal_id, site, slip_no, gross_kg, tare_kg, net_kg, ocr_raw, verified_by,
                gst_einvoice_irn, electricity_kwh, photo_exif_status, photo_sha256, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (deal_id, site[:120], slip_no[:60], float(gross_kg or 0.0), float(tare_kg or 0.0), float(net_kg),
             ocr_raw[:500], verified_by[:80], irn, kwh, photo_exif_status[:40], photo_sha256[:64], now),
        )
        row = dict(c.execute("SELECT * FROM weighbridge_slips WHERE id=?", (cur.lastrowid,)).fetchone())
    record_event(deal_id, verified_by, "weighbridge_recorded", {
        "slip_no": slip_no, "site": site, "net_kg": net_kg,
        "einvoice_linked": bool(irn), "electricity_kwh": kwh, "photo_sha256": photo_sha256[:16],
    })
    return row


def reconciliation(deal_id: str) -> dict:
    """Compute DPDP/NIST Rev.2 serial reconciliation, weighbridge 5%/10% variance, GST e-invoice gate, and hash-chain integrity."""
    from .deal_engine import get_deal
    deal = get_deal(deal_id)
    if not deal:
        raise ValueError("Deal not found.")
    assets = list_assets(deal_id)
    slips = list_slips(deal_id)
    cats = devices()["categories"]

    data_assets = [a for a in assets if cats.get(a["category"], {}).get("data_bearing")]
    sanitized = [a for a in data_assets if a["status"] in ("wiped", "shredded")]
    pending_wipe = [a for a in data_assets if a["status"] not in ("wiped", "shredded")]
    missing = [a for a in assets if a["status"] == "missing"]
    extra = [a for a in assets if a["status"] == "extra"]
    rev2_signed = [a for a in sanitized if a.get("verified_by") and a.get("validated_by")]
    key_escrow_pending = [a for a in data_assets if a.get("status") == "wiped" and not a.get("key_escrow_purged")]
    wb_net = round(sum(float(s["net_kg"]) for s in slips), 2)
    einvoice_linked = sum(1 for s in slips if (s.get("gst_einvoice_irn") or "").strip())
    kwh_total = round(sum(float(s.get("electricity_kwh") or 0.0) for s in slips), 1)
    kwh_per_mt = round(kwh_total / (wb_net / 1000.0), 1) if (wb_net > 0 and kwh_total > 0) else None
    expected_kg = float(deal["total_mass_kg"])
    var_pct = round(100.0 * (wb_net - expected_kg) / expected_kg, 2) if (slips and expected_kg > 0) else None
    chain = verify_chain(deal_id)
    created_yr = int((deal.get("created_at") or "2026")[:4])

    return {
        "deal_id": deal_id,
        "ref_code": deal["ref_code"],
        "expected_assets": len(assets),
        "data_bearing_count": len(data_assets),
        "sanitized_count": len(sanitized),
        "pending_wipe_count": len(pending_wipe),
        "missing_count": len(missing),
        "extra_count": len(extra),
        "pending_serials": [a["serial_no"] for a in pending_wipe][:50],
        "expected_kg": expected_kg,
        "weighbridge_net_kg": wb_net,
        "slip_count": len(slips),
        "weight_variance_pct": var_pct,
        "weight_audit_flag": bool(var_pct is not None and abs(var_pct) > 5.0),
        "weight_flag": bool(var_pct is not None and abs(var_pct) > 10.0),
        "einvoice_linked_count": einvoice_linked,
        "einvoice_ready": bool(slips and einvoice_linked == len(slips)),
        "kwh_total": kwh_total,
        "kwh_per_mt": kwh_per_mt,
        "rev2_signed_count": len(rev2_signed),
        "key_escrow_pending_count": len(key_escrow_pending),
        "retention_until": f"{created_yr + 5}-12-31",
        "dpdp_ready": bool(data_assets and len(pending_wipe) == 0),
        "chain": chain,
    }


def build_sample_wipe_csv(deal_id: str) -> bytes:
    """Synthetic NIST SP 800-88 Rev.2 / IEEE 2883 wipe log leaving 2 drives pending."""
    cats = devices()["categories"]
    assets = [a for a in list_assets(deal_id) if cats.get(a["category"], {}).get("data_bearing")]
    target = assets[:-2] if len(assets) > 2 else assets
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Serial Number", "Drive Serial", "Asset Tag", "Erasure Status", "Erasure Method", "Tool", "Completed", "Report ID", "Verified By", "Validated By", "Key Escrow Purged"])
    now = _now()
    for i, a in enumerate(target, start=1):
        w.writerow([
            a["serial_no"], a["drive_serial"], a["asset_tag"],
            "Erased - Verified", "NIST SP 800-88 Rev.2 Purge (IEEE 2883)",
            "Blancco Drive Eraser 7.x (sample)", now, f"BLC-{deal_id[:4].upper()}-{i:04d}",
            "Ops Tech A", "QA Lead B", "yes",
        ])
    return buf.getvalue().encode("utf-8")


def list_epr_transfers(deal_id: str) -> list[dict]:
    init_tables()
    with store._conn() as c:
        rows = c.execute("SELECT * FROM epr_transfers WHERE deal_id=? ORDER BY id DESC", (deal_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("seller_otp_ok", "buyer_pubkey_ok", "cto_valid_on_date", "locked_immutable"):
            d[k] = bool(d[k])
        out.append(d)
    return out


def add_epr_transfer(
    deal_id: str,
    transfer_ref: str,
    schedule_code: str,
    weight_kg: float,
    buyer_gstin: str = "",
    gst_einvoice_irn: str = "",
    seller_otp_ok: bool = False,
    buyer_pubkey_ok: bool = False,
    cto_valid_on_date: bool = False,
    status: str = "draft",
    actor: str = "staff",
) -> dict:
    """Two-sided OTP + public-key EPR portal transfer gate (blocks final lock without Jul 2026 GST e-invoice IRN)."""
    init_tables()
    if weight_kg <= 0:
        raise ValueError("weight_kg must be positive.")
    st = status.strip().lower()
    if st not in ("draft", "locked_ready", "transferred"):
        raise ValueError("status must be draft, locked_ready, or transferred.")
    irn = (gst_einvoice_irn or "").strip()[:80]
    if st in ("locked_ready", "transferred"):
        missing = []
        if not irn:
            missing.append("GST e-invoice IRN (mandatory since 7 Jul 2026)")
        if not cto_valid_on_date:
            missing.append("transaction-date CTO/CPCB authorization check")
        if not (seller_otp_ok and buyer_pubkey_ok):
            missing.append("both seller OTP and buyer public-key acknowledgements")
        if missing:
            raise ValueError("Cannot lock/transfer EPR credit — missing: " + "; ".join(missing) + ".")
    now = _now()
    fy_end_yr = int(now[:4]) + (3 if int(now[5:7]) >= 4 else 2)
    expires = f"{fy_end_yr}-03-31"
    locked = 1 if st in ("locked_ready", "transferred") else 0
    with store._conn() as c:
        cur = c.execute(
            """INSERT INTO epr_transfers (
                deal_id, transfer_ref, buyer_gstin, schedule_code, weight_kg, gst_einvoice_irn,
                seller_otp_ok, buyer_pubkey_ok, cto_valid_on_date, locked_immutable, expires_at, status, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (deal_id, (transfer_ref or "EPR-TR-01")[:60], (buyer_gstin or "")[:20], (schedule_code or "ITEW_CORE")[:20],
             float(weight_kg), irn, int(bool(seller_otp_ok)), int(bool(buyer_pubkey_ok)), int(bool(cto_valid_on_date)),
             locked, expires, st, now),
        )
        row = dict(c.execute("SELECT * FROM epr_transfers WHERE id=?", (cur.lastrowid,)).fetchone())
    for k in ("seller_otp_ok", "buyer_pubkey_ok", "cto_valid_on_date", "locked_immutable"):
        row[k] = bool(row[k])
    record_event(deal_id, actor, "epr_transfer_recorded", {"transfer_ref": row["transfer_ref"], "schedule": row["schedule_code"], "status": st, "einvoice_linked": bool(irn)})
    return row


def build_audit_sample_csv(deal_id: str) -> bytes:
    """CPCB 20% invoice/asset audit sample package (5-yr retention, kWh/MT, IRN gate, hash chain)."""
    import math
    rec = reconciliation(deal_id)
    assets = list_assets(deal_id)
    sample_n = max(1, math.ceil(len(assets) * 0.20)) if assets else 0
    sampled = assets[:sample_n]
    slips = list_slips(deal_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["AUDIT_META", "Deal Ref", rec["ref_code"], "Retention Until", rec["retention_until"], "Weight Variance %", rec["weight_variance_pct"], ">5% Escalation", rec["weight_audit_flag"], "kWh/MT", rec["kwh_per_mt"], "IRN Ready", rec["einvoice_ready"], "Chain Valid", rec["chain"]["valid"]])
    w.writerow([])
    w.writerow(["Sampled Serial", "Drive Serial", "Category", "Site", "Status", "Wipe Method", "Verified By", "Validated By", "Key Escrow Purged", "Report Ref"])
    for a in sampled:
        w.writerow([
            a["serial_no"], a["drive_serial"], a["category"], a["site"], a["status"],
            a["wipe_method"], a.get("verified_by", ""), a.get("validated_by", ""),
            "yes" if a.get("key_escrow_purged") else "no", a["wipe_report_ref"],
        ])
    w.writerow([])
    w.writerow(["Slip No", "Site", "Net kg", "GST e-Invoice IRN Linked", "Electricity kWh", "Photo EXIF Status"])
    for s in slips:
        w.writerow([s["slip_no"], s["site"], s["net_kg"], "yes" if s.get("gst_einvoice_irn") else "NO", s.get("electricity_kwh", 0), s.get("photo_exif_status", "")])
    return buf.getvalue().encode("utf-8")
