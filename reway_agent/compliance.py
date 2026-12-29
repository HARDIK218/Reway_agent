"""Compliance preview: what the client would receive. Informational, not a legal certificate."""

FRAMEWORKS = {
    "IN": [
        "E-Waste (Management) Rules, 2022 + G.S.R. 164(E) (Jul 2026 GST e-invoice gate)",
        "Battery Waste Management Rules, 2022 (DGFT 49/2026-27 black-mass ban; Rule 4(14) Apr 2027)",
        "DPDP Rules, 2025 (G.S.R. 846(E), Phase 3: 13 May 2027) + NIST SP 800-88 Rev.2 / IEEE 2883",
        "India GST RCM & TDS (1 Nov 2026 / 1 Jan 2027 inward RCM e-invoicing, HSN 8549)",
    ],
}
REGIONS = ["IN"]

CUSTODY_STEPS = [
    "Pickup manifest signed and serialized at client site (verify HSN 8549 vs Ch. 72-81 & vendor GSTIN)",
    "Sealed transport with GPS-logged route (Li-ion packs <=30% SoC, Form-10 where applicable)",
    "Weighbridge scan at facility (<=5% variance vs register; original EXIF photo archived 5 yrs)",
    "Data sanitization (NIST SP 800-88 Rev.2 / IEEE 2883) + cloud key-escrow purge, separate verification & validation",
    "Sorting: reuse / component harvest / material recovery / hazardous handling",
    "Downstream processor records backed by GST e-invoice IRNs (mandatory for EPR since Jul 2026)",
    "QR-verifiable DPDP CoD, Form-6 recycling manifest & P2/P6-split BRSR pack issued",
]


# Item-triggered obligations (India, updated Dec 2026). status: "verified" = checked against primary/cited source.
IN_RULES = [
    {"id": "ewaste_handover", "when": "any", "rule": "E-Waste (Management) Rules, 2022 + G.S.R. 164(E) (Jul 2026 e-invoice gate)",
     "what": "Hand e-waste only to a CPCB-registered recycler. Since 7 Jul 2026, EPR credits must be backed by GST e-invoices for recovered metals sold, with 5-year record retention.",
     "reway_evidence": "CPCB registration ID, handover receipt, two-sided portal transfer & GST e-invoice IRN linkage",
     "status": "verified", "source": "https://www.scconline.com/blog/post/2022/11/03/government-notifies-e-waste-management-rules-2022/"},
    {"id": "gst_rcm_tds", "when": "any", "rule": "GST RCM & 2% TDS on E-Waste (HSN 8549, 1 Nov 2026 & 1 Jan 2027)",
     "what": "Unregistered sellers trigger 18% cash-ledger RCM (self-invoice + payment voucher; inward RCM e-invoice mandatory from 1 Jan 2027 for >Rs. 5 Cr buyers). Registered contracts >Rs. 2.5L (excl. GST) trigger 2% GST TDS (GSTR-7).",
     "reway_evidence": "Vendor GSTIN check, HSN 8549 vs Ch. 72-81 split, RCM/TDS tax preview & Sec. 15(3)(b) credit notes",
     "status": "verified", "source": "https://taxguru.in/goods-and-service-tax/gst-1-november-2026-item-wise-guide-notifications.html"},
    {"id": "ewaste_returns", "when": "any", "rule": "E-Waste Rules 2022 — Annual Returns & 5% Audit Threshold",
     "what": "Empanelled CPCB auditors sample >=20% of invoices and escalate >5% weight/tonnage discrepancies (FY26-27 target: 70% -> FY27-28: 80%).",
     "reway_evidence": "Weighbridge variance check (5% audit limit), kWh/MT logs & 5-year indexed archive",
     "status": "verified", "source": "https://www.nationalrecycling.in/blog/epr-audit-checklist-india-2026/"},
    {"id": "appliance_scope", "when": "appliance", "rule": "E-Waste (Management) Rules, 2022, Schedule I (CEEW / LSEEW)",
     "what": "Large & small appliances fall under Schedule I CEEW/LSEEW (separate from ITEW floor ₹34/kg; confirm sub-category portal mapping).",
     "reway_evidence": "Net (unboxed) weighbridge record per appliance category", "status": "confirm",
     "source": "https://leap.unep.org/en/countries/in/national-legislation/e-waste-management-rules-2022"},
    {"id": "battery", "when": "lead_acid", "rule": "Battery Waste Management Rules, 2022 (Jul 2026 CPCB guidelines)",
     "what": "Lead-acid UPS batteries follow a separate BWMR portal stream (not e-waste EPR) with Rule 4(14) domestic recycled-content mandates starting Apr 2027.",
     "reway_evidence": "Separate battery handover record, Form-10 manifest & net weight", "status": "confirm",
     "source": "https://faolex.fao.org/en/documents/LEX-FAOC227293/battery-waste-management-rules-2022-ind-2022"},
    {"id": "li_ion_dg", "when": "li_ion", "rule": "Li-Ion Batteries — DGFT 49/2026-27 Export Ban & IATA DGR 67th Ed.",
     "what": "Since 10 Nov 2026, Li-ion black mass exports (HS 85491400) are prohibited. Air/road shipments require <=30% SoC (expanded 1 Jan 2026), UN 3480/3481 labels, voltage/temp discharge logs & GST e-invoice backing (since 1 Jul 2026).",
     "reway_evidence": "Domestic R2/R3/R4 channel routing, UN 38.3 / SoC checklist & discharge log",
     "status": "verified", "source": "https://www.dhl.com/discover/en-in/logistics-advice/import-export-advice/lithium-batteries-dangerous-goods-checklist"},
    {"id": "data", "when": "data", "rule": "DPDP Rules, 2025 (G.S.R. 846(E)) + NIST SP 800-88 Rev.2 / IEEE 2883",
     "what": "Core obligations take effect 13 May 2027 (penalties up to Rs. 250 Cr; >=1-yr log retention under Rule 6; 72-hr breach reporting under Rule 7). NIST Rev.2 (Sep 2025) replaces Rev.1, deprecates DoD overwrites, and requires cloud key-escrow purge + separate Verification & Validation.",
     "reway_evidence": "Per-serial wipe/destruction record with verifier, validator & key-escrow attestation",
     "status": "verified", "source": "https://csrc.nist.gov/pubs/sp/800/88/r2/final"},
    {"id": "refrigerant", "when": "refrigerant", "rule": "Refrigerant recovery (ODS Rules, 2000: applicability to confirm)",
     "what": "Refrigerant (often R-22 in older units) is recovered before dismantling, never vented. The CO2 credit in this quote assumes recovery.",
     "reway_evidence": "Recovered gas weight per unit", "status": "confirm", "source": ""},
    {"id": "crt", "when": "crt", "rule": "E-Waste (Management) Rules, 2022: hazardous constituents",
     "what": "CRT glass contains lead and must go to an authorised recycler able to process leaded glass.",
     "reway_evidence": "Downstream processor record for CRT glass", "status": "confirm", "source": ""},
    {"id": "mercury", "when": "mercury", "rule": "E-Waste (Management) Rules, 2022: fluorescent and mercury lamps",
     "what": "Fluorescent tubes and CFLs contain mercury vapour and must go to an authorised recycler for controlled mercury recovery.",
     "reway_evidence": "Downstream lamp-processor batch record and weight", "status": "confirm",
     "source": "https://leap.unep.org/en/countries/in/national-legislation/e-waste-management-rules-2022"},
]
APPLIANCES = {"window_ac", "split_ac", "washing_machine", "refrigerator", "geyser", "ceiling_fan", "microwave",
              "air_cooler", "water_dispenser", "wall_fan", "induction_cooktop"}
REFRIGERANT = {"window_ac", "split_ac", "refrigerator"}


def obligations(region: str, categories: set[str], data_units: int, hazards: set[str]) -> list[dict]:
    on = {"any": bool(categories), "appliance": bool(categories & APPLIANCES), "lead_acid": "lead_acid" in hazards,
          "li_ion": "li_ion" in hazards or "li_ion_battery" in categories,
          "data": data_units > 0, "refrigerant": bool(categories & REFRIGERANT), "crt": "crt" in hazards,
          "mercury": "mercury" in hazards}
    return [r for r in IN_RULES if on[r["when"]]]


def build(region: str = "IN", data_bearing_units: int = 0, hazard_labels: list[str] | None = None, total_mass_kg: float = 0.0,
          categories: set[str] | None = None, hazard_ids: set[str] | None = None) -> dict:
    region = "IN"
    obs = obligations(region, categories or set(), data_bearing_units, hazard_ids or set())
    return {
        "obligations": obs,
        "verified_count": sum(o["status"] == "verified" for o in obs),
        "region": region,
        "frameworks": FRAMEWORKS["IN"],
        "data_sanitization": {
            "standard": "NIST SP 800-88 Rev.2 / IEEE 2883:2022",
            "units_requiring_sanitization": data_bearing_units,
            "evidence": "Per-serial wipe log or destruction record with verifier/validator sign-off and key-escrow purge",
        },
        "hazardous_handling": hazard_labels or [],
        "chain_of_custody": CUSTODY_STEPS,
        "certificate_preview": {
            "title": "Certificate of Recycling and Data Destruction (PREVIEW)",
            "total_weight_kg": round(total_mass_kg, 1),
            "issued_after": "Physical intake verification, weighbridge check & processing",
        },
        "disclaimer": "Preview based on submitted details. Binding certificates require physical verification, GST e-invoice IRN linkage, and authorized signatory.",
    }
