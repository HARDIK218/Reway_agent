"""Compliance preview: what the client would receive. Informational, not a legal certificate."""

FRAMEWORKS = {
    "IN": [
        "E-Waste (Management) Rules, 2022 (CPCB EPR)",
        "Battery Waste Management Rules, 2022",
        "Digital Personal Data Protection Act, 2023",
        "R2v3 / e-Stewards (facility certification)",
    ],
}
REGIONS = ["IN"]

CUSTODY_STEPS = [
    "Pickup manifest signed and serialized at client site",
    "Sealed transport with GPS-logged route",
    "Weighbridge and unit-level intake scan at facility",
    "Data sanitization (NIST SP 800-88 Rev.1) or physical destruction, per data-bearing unit",
    "Sorting: reuse / component harvest / material recovery / hazardous handling",
    "Downstream processor records for recovered fractions",
    "Certificate of recycling and data destruction issued",
]


# Item-triggered obligations (India). status: "verified" = checked against the cited source; "confirm" = needs legal review.
IN_RULES = [
    {"id": "ewaste_handover", "when": "any", "rule": "E-Waste (Management) Rules, 2022 (G.S.R. 801(E)), bulk consumers",
     "what": "Bulk consumers (1,000+ units of Schedule I equipment in a financial year) must hand e-waste only to a registered producer, refurbisher or recycler.",
     "reway_evidence": "Reway's CPCB registration number and a handover receipt per pickup",
     "status": "verified", "source": "https://www.scconline.com/blog/post/2022/11/03/government-notifies-e-waste-management-rules-2022/"},
    {"id": "ewaste_returns", "when": "any", "rule": "E-Waste (Management) Rules, 2022",
     "what": "Annual returns are filed by producers, refurbishers and recyclers; the 2016 record and return duty for bulk consumers was removed.",
     "reway_evidence": "Reway files its recycler returns on the CPCB EPR portal",
     "status": "confirm", "source": "https://www.lkslaw.com/insights/articles/e-waste-management-rules-2022-an-analysis"},
    {"id": "appliance_scope", "when": "appliance", "rule": "E-Waste (Management) Rules, 2022, Schedule I",
     "what": "Large appliances (ACs, fridges, washing machines) are expected to fall under Schedule I; confirm the exact entries.",
     "reway_evidence": "Weighbridge record per appliance", "status": "confirm",
     "source": "https://leap.unep.org/en/countries/in/national-legislation/e-waste-management-rules-2022"},
    {"id": "battery", "when": "lead_acid", "rule": "Battery Waste Management Rules, 2022 (notified 22 Aug 2022)",
     "what": "Waste lead-acid batteries (UPS units) are covered; consumers hand them to registered collection or recycling channels (exact Rule 5 duties to confirm).",
     "reway_evidence": "Battery handover record, weight and count", "status": "confirm",
     "source": "https://faolex.fao.org/en/documents/LEX-FAOC227293/battery-waste-management-rules-2022-ind-2022"},
    {"id": "data", "when": "data", "rule": "Digital Personal Data Protection Act, 2023, section 8(7)",
     "what": "A data fiduciary must erase personal data once its purpose is served or consent is withdrawn (erasure duties phase in from 13 May 2027). Devices holding personal data need certified wiping or destruction.",
     "reway_evidence": "NIST SP 800-88 wipe or destruction certificate per serial number", "status": "verified",
     "source": "https://www.indiacode.nic.in/bitstream/123456789/22037/2/a2023-22.pdf"},
    {"id": "refrigerant", "when": "refrigerant", "rule": "Refrigerant recovery (Ozone Depleting Substances Rules, 2000: applicability to confirm)",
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
            "standard": "NIST SP 800-88 Rev.1",
            "units_requiring_sanitization": data_bearing_units,
            "evidence": "Per-serial wipe log or destruction record, included in the certificate",
        },
        "hazardous_handling": hazard_labels or [],
        "chain_of_custody": CUSTODY_STEPS,
        "certificate_preview": {
            "title": "Certificate of Recycling and Data Destruction (PREVIEW)",
            "total_weight_kg": round(total_mass_kg, 1),
            "issued_after": "Physical intake verification and processing",
        },
        "disclaimer": "Preview based on photo analysis. The binding certificate is issued by Reway after physical verification.",
    }
