"""Pickup logistics cost estimator anchored at Reway HQ (Rajender Nagar, New Delhi).

Supports:
1. Optional live Porter Enterprise API (`PORTER_API_KEY` + `PORTER_API_URL`) when configured.
2. Porter Delhi NCR intracity mini-truck / 2W / 3W rate-card model (<= 65 km from HQ), scaled by total lot kg.
3. Indian B2B Surface PTL cargo per-kg slabs (> 65 km intercity), with docket + fuel surcharge.

Distance resolution: fast local Delhi NCR / Indian city lookup -> OpenStreetMap Nominatim + OSRM driving route
(unless REWAY_LOGISTICS_OFFLINE=1), with 1.28x Haversine fallback and optional manual km override.
"""
import math
import os
import re
import threading

import httpx

HQ_NAME = "Reway HQ — Rajender Nagar, New Delhi (110060)"
HQ_LAT = float(os.getenv("REWAY_HQ_LAT", "28.63574"))
HQ_LON = float(os.getenv("REWAY_HQ_LON", "77.18103"))
NCR_RADIUS_KM = 65.0

# Fast built-in coordinates for common Delhi NCR hubs, PIN prefixes, and major Indian cities.
KNOWN_PLACES: dict[str, tuple[float, float, str]] = {
    "rajendra nagar": (28.6357, 77.1810, "Rajender Nagar, New Delhi"),
    "rajender nagar": (28.6357, 77.1810, "Rajender Nagar, New Delhi"),
    "rajinder nagar": (28.6357, 77.1810, "Rajender Nagar, New Delhi"),
    "110060": (28.6357, 77.1810, "Rajender Nagar, New Delhi (110060)"),
    "110005": (28.6519, 77.1909, "Karol Bagh, New Delhi (110005)"),
    "karol bagh": (28.6519, 77.1909, "Karol Bagh, New Delhi"),
    "connaught place": (28.6315, 77.2167, "Connaught Place, New Delhi"),
    "110001": (28.6315, 77.2167, "Central Delhi (110001)"),
    "nehru place": (28.5494, 77.2519, "Nehru Place, New Delhi"),
    "110019": (28.5494, 77.2519, "Nehru Place / Kalkaji, New Delhi (110019)"),
    "okhla": (28.5355, 77.2732, "Okhla Industrial Area, New Delhi"),
    "110020": (28.5355, 77.2732, "Okhla, New Delhi (110020)"),
    "dwarka": (28.5921, 77.0460, "Dwarka, New Delhi"),
    "110075": (28.5921, 77.0460, "Dwarka, New Delhi (110075)"),
    "rohini": (28.7495, 77.0565, "Rohini, New Delhi"),
    "110085": (28.7495, 77.0565, "Rohini, New Delhi (110085)"),
    "janakpuri": (28.6219, 77.0878, "Janakpuri, New Delhi"),
    "saket": (28.5245, 77.2066, "Saket, New Delhi"),
    "new delhi": (28.6139, 77.2090, "New Delhi"),
    "delhi": (28.6139, 77.2090, "New Delhi"),
    "cyber city": (28.4950, 77.0888, "DLF Cyber City, Gurugram"),
    "gurugram": (28.4595, 77.0266, "Gurugram, Haryana"),
    "gurgaon": (28.4595, 77.0266, "Gurugram, Haryana"),
    "122002": (28.4950, 77.0888, "Gurugram (122002)"),
    "122001": (28.4595, 77.0266, "Gurugram (122001)"),
    "122018": (28.4089, 77.0422, "Gurugram Sohna Rd (122018)"),
    "manesar": (28.3596, 76.9424, "IMT Manesar, Haryana"),
    "noida sector 62": (28.6279, 77.3649, "Sector 62, Noida"),
    "sector 62, noida": (28.6279, 77.3649, "Sector 62, Noida"),
    "sector 62": (28.6279, 77.3649, "Sector 62, Noida"),
    "noida": (28.5355, 77.3910, "Noida, Uttar Pradesh"),
    "201301": (28.5700, 77.3260, "Noida (201301)"),
    "201309": (28.6279, 77.3649, "Sector 62, Noida (201309)"),
    "greater noida": (28.4744, 77.5040, "Greater Noida, Uttar Pradesh"),
    "faridabad": (28.4089, 77.3178, "Faridabad, Haryana"),
    "ghaziabad": (28.6692, 77.4538, "Ghaziabad, Uttar Pradesh"),
    "sonipat": (28.9931, 77.0151, "Sonipat, Haryana"),
    "jaipur": (26.9124, 75.7873, "Jaipur, Rajasthan"),
    "chandigarh": (30.7333, 76.7794, "Chandigarh"),
    "lucknow": (26.8467, 80.9462, "Lucknow, Uttar Pradesh"),
    "ahmedabad": (23.0225, 72.5714, "Ahmedabad, Gujarat"),
    "indore": (22.7196, 75.8577, "Indore, Madhya Pradesh"),
    "mumbai": (19.0760, 72.8777, "Mumbai, Maharashtra"),
    "pune": (18.5204, 73.8567, "Pune, Maharashtra"),
    "bengaluru": (12.9716, 77.5946, "Bengaluru, Karnataka"),
    "bangalore": (12.9716, 77.5946, "Bengaluru, Karnataka"),
    "hyderabad": (17.3850, 78.4867, "Hyderabad, Telangana"),
    "chennai": (13.0827, 80.2707, "Chennai, Tamil Nadu"),
    "kolkata": (22.5726, 88.3639, "Kolkata, West Bengal"),
}

# Porter Delhi NCR vehicle slabs: (max_kg, porter_id, label, base_inr, included_km, km_low, km_high)
PORTER_VEHICLES = [
    (20.0, "2-wheeler", "Porter Two-Wheeler (up to 20 kg)", 48.0, 1.0, 12.0, 16.0),
    (500.0, "3-wheeler", "Porter Three-Wheeler / Eeco (up to 500 kg)", 210.0, 2.0, 18.0, 26.0),
    (750.0, "tata-ace", "Porter Tata Ace (up to 750 kg)", 240.0, 2.0, 24.0, 34.0),
    (1250.0, "pickup-8ft", "Porter 8ft Pickup (up to 1,250 kg)", 310.0, 2.0, 35.0, 55.0),
    (2500.0, "tata-407", "Porter Tata 407 (up to 2,500 kg)", 590.0, 3.0, 45.0, 75.0),
]

_NCR_BORDER_HINT = re.compile(r"\b(gurugram|gurgaon|noida|greater noida|faridabad|ghaziabad|manesar|sonipat|bahadurgarh|haryana|uttar pradesh)\b", re.I)

_geo_lock = threading.Lock()
_geo_cache: dict[str, tuple[float, float, str] | None] = {}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def geocode(query: str) -> tuple[float, float, str] | None:
    """Resolve an Indian address/city/PIN to (lat, lon, label). Uses fast local hubs first, then Nominatim."""
    q = " ".join(query.strip().split())
    if not q:
        return None
    low = q.lower()
    # Exact 6-digit PIN match wins over broader city names (keeps geocode idempotent on formatted labels).
    for pin in re.findall(r"\b\d{6}\b", low):
        if pin in KNOWN_PLACES:
            return KNOWN_PLACES[pin]
    # Longest known-place match wins (so "noida sector 62" beats "noida").
    for key in sorted(KNOWN_PLACES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(key)}\b", low):
            return KNOWN_PLACES[key]
    if os.getenv("REWAY_LOGISTICS_OFFLINE"):
        return None
    with _geo_lock:
        if low in _geo_cache:
            return _geo_cache[low]
    res = None
    try:
        r = httpx.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "countrycodes": "in", "format": "json", "limit": 1},
            headers={"User-Agent": "RewayInstantQuote/1.0"},
            timeout=4.0,
        )
        r.raise_for_status()
        arr = r.json()
        if arr:
            res = (float(arr[0]["lat"]), float(arr[0]["lon"]), str(arr[0].get("display_name", q))[:100])
    except Exception as e:
        print("geocode failed:", repr(e)[:120])
    if res is not None:              # never poison the cache with transient failures
        with _geo_lock:
            if len(_geo_cache) >= 256:
                _geo_cache.clear()
            _geo_cache[low] = res
    return res


def road_distance_km(lat: float, lon: float) -> tuple[float, str]:
    """Driving road distance from (lat, lon) to Rajender Nagar HQ via OSRM, with 1.28x Haversine fallback."""
    hav = haversine_km(lat, lon, HQ_LAT, HQ_LON)
    if hav < 0.2:
        return 1.5, "local_hq"
    if not os.getenv("REWAY_LOGISTICS_OFFLINE"):
        try:
            r = httpx.get(
                f"https://router.project-osrm.org/route/v1/driving/{lon:.5f},{lat:.5f};{HQ_LON:.5f},{HQ_LAT:.5f}",
                params={"overview": "false"},
                timeout=3.5,
            )
            r.raise_for_status()
            data = r.json()
            if data.get("routes"):
                km = round(float(data["routes"][0]["distance"]) / 1000.0, 1)
                return max(1.0, km), "osrm_route"
        except Exception as e:
            print("osrm failed, using haversine:", repr(e)[:120])
    return round(max(1.0, hav * 1.28), 1), "haversine_est"


def select_porter_vehicle(total_kg: float) -> tuple[str, str, float, float, float, float, int]:
    """Return (porter_id, label, base_inr, included_km, km_low, km_high, trucks_needed)."""
    for max_kg, vid, label, base, inc_km, lo, hi in PORTER_VEHICLES:
        if total_kg <= max_kg:
            return vid, label, base, inc_km, lo, hi, 1
    trucks = max(2, math.ceil(total_kg / 2500.0))
    return "tata-407", f"Porter Tata 407 x{trucks} trucks (up to {trucks * 2500:,} kg)", 590.0, 3.0, 45.0, 75.0, trucks


def _porter_live_quote(pickup_label: str, lat: float, lon: float, vehicle_id: str) -> dict | None:
    """Optional live Porter Enterprise API quote when PORTER_API_KEY is configured."""
    key = os.getenv("PORTER_API_KEY", "").strip()
    if not key or os.getenv("REWAY_LOGISTICS_OFFLINE"):
        return None
    url = os.getenv("PORTER_API_URL", "https://pfe-apigw.porter.in/v1/get_quote")
    payload = {
        "pickup_details": {"lat": lat, "lng": lon, "address_complete": pickup_label},
        "drop_details": {"lat": HQ_LAT, "lng": HQ_LON, "address_complete": HQ_NAME},
        "request_details": {"vehicle_type_id": vehicle_id},
    }
    try:
        r = httpx.post(url, headers={"x-api-key": key, "Authorization": f"Bearer {key}"}, json=payload, timeout=5.0)
        r.raise_for_status()
        q = r.json().get("quote") or r.json()
        fare = float(q["total_fare"])
        km = float(q.get("distance_kms") or 0)
        return {"fare_inr": round(fare), "distance_km": km}
    except Exception as e:
        print("porter api unavailable, falling back to rate card:", repr(e)[:120])
        return None


def _ptl_band(chargeable_kg: float, km: float) -> tuple[float, float]:
    """Per-kg Indian B2B surface PTL rate (low, high INR/kg) scaled by weight & distance band."""
    band = 0 if km < 400 else (1 if km < 1200 else 2)
    if chargeable_kg <= 50:
        return [(12.0, 18.0), (18.0, 28.0), (22.0, 35.0)][band]
    if chargeable_kg <= 100:
        return [(10.0, 15.0), (14.0, 20.0), (17.0, 26.0)][band]
    if chargeable_kg <= 500:
        return [(8.0, 12.0), (10.0, 15.0), (13.0, 19.0)][band]
    return [(6.0, 9.0), (8.0, 12.0), (10.0, 15.0)][band]


def estimate(
    pickup_location: str,
    total_mass_kg: float,
    quote_low_inr: float,
    quote_high_inr: float,
    distance_km: float | None = None,
    include_loader: bool = False,
) -> dict:
    """Calculate pickup logistics cost to Rajender Nagar HQ based on lot kg and road distance."""
    loc_text = pickup_location.strip()
    if not loc_text and distance_km is None:
        raise ValueError("Enter a pickup address, city, or PIN code (or enter distance in km).")

    chargeable_kg = round(max(float(total_mass_kg or 0.0), 1.0), 1)
    resolved_label = loc_text or "Custom distance"
    lat, lon = HQ_LAT, HQ_LON
    dist_src = "manual"

    if distance_km is not None and distance_km > 0:
        km = round(float(distance_km), 1)
        if loc_text:
            g = geocode(loc_text)
            if g:
                lat, lon, resolved_label = g
    else:
        g = geocode(loc_text)
        if not g:
            raise ValueError(f"Could not locate '{loc_text}'. Try a city/locality/PIN (e.g. 'Noida Sector 62' or '122002') or enter distance in km.")
        lat, lon, resolved_label = g
        km, dist_src = road_distance_km(lat, lon)

    loader_inr = (300.0 if chargeable_kg <= 750 else 600.0) if include_loader else 0.0
    notes: list[str] = []

    if km <= NCR_RADIUS_KM:
        vid, vlabel, base, inc_km, km_lo, km_hi, trucks = select_porter_vehicle(chargeable_kg)
        loader_inr = loader_inr * trucks if include_loader else 0.0
        live = _porter_live_quote(resolved_label, lat, lon, vid) if trucks == 1 else None
        if live:
            dist_charge_lo = dist_charge_hi = max(0.0, live["fare_inr"] - base)
            cost_lo = cost_hi = round(live["fare_inr"] + loader_inr)
            mode, provider = "porter_live", "Porter Enterprise API (live)"
            if live["distance_km"] > 0:
                km = round(live["distance_km"], 1)
        else:
            extra_km = max(0.0, km - inc_km)
            dist_charge_lo = round(extra_km * km_lo * trucks)
            dist_charge_hi = round(extra_km * km_hi * trucks)
            base_total = round(base * trucks)
            cost_lo = round(base_total + dist_charge_lo + loader_inr)
            cost_hi = round(base_total + dist_charge_hi + loader_inr)
            mode, provider = "porter_ncr", "Porter Delhi NCR (rate estimate)"
            base = base_total
        if _NCR_BORDER_HINT.search(f"{loc_text} {resolved_label}"):
            notes.append("Inter-state NCR pickups (HR/UP to Delhi) may add MCD/border toll at actuals.")
        notes.append("Includes standard vehicle base distance; extra waiting beyond free window is extra.")
        breakdown = {
            "base_fare_inr": round(base),
            "distance_charge_inr": [dist_charge_lo, dist_charge_hi],
            "loader_inr": round(loader_inr),
            "notes": notes,
        }
    else:
        bill_kg = max(chargeable_kg, 20.0)
        r_lo, r_hi = _ptl_band(bill_kg, km)
        freight_lo, freight_hi = bill_kg * r_lo, bill_kg * r_hi
        docket = 200.0
        fsc_lo, fsc_hi = freight_lo * 0.12, freight_hi * 0.12
        cost_lo = round(freight_lo + fsc_lo + docket + loader_inr)
        cost_hi = round(freight_hi + fsc_hi + docket + loader_inr)
        mode = "b2b_ptl"
        provider = "B2B Surface Cargo PTL (estimate)"
        vlabel = f"Surface PTL Cargo ({bill_kg:,.0f} kg chargeable)"
        notes.append("Includes 12% fuel surcharge + Rs. 200 docket fee (20 kg minimum). 18% GST and volumetric weight rules apply.")
        notes.append("Shipments above Rs. 50,000 require an E-Way Bill.")
        breakdown = {
            "base_fare_inr": round(docket),
            "freight_inr": [round(freight_lo), round(freight_hi)],
            "fuel_surcharge_inr": [round(fsc_lo), round(fsc_hi)],
            "rate_per_kg_inr": [r_lo, r_hi],
            "loader_inr": round(loader_inr),
            "notes": notes,
        }

    net_lo = round(quote_low_inr - cost_hi)
    net_hi = round(quote_high_inr - cost_lo)

    return {
        "hq": HQ_NAME,
        "pickup_location": resolved_label,
        "distance_km": km,
        "distance_source": dist_src,
        "chargeable_kg": chargeable_kg,
        "mode": mode,
        "provider": provider,
        "vehicle": vlabel,
        "cost_low_inr": cost_lo,
        "cost_high_inr": cost_hi,
        "net_payout_low_inr": net_lo,
        "net_payout_high_inr": net_hi,
        "breakdown": breakdown,
    }
