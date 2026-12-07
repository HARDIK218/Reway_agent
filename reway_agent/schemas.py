from typing import Literal, Optional
from pydantic import BaseModel, Field

Condition = Literal["working", "damaged", "unknown"]


class Detection(BaseModel):
    """One group of identical items found in the photos."""
    category: str
    count: int = Field(ge=1, le=10000)
    condition: Condition = "unknown"
    confidence: float = Field(ge=0, le=1, default=0.5)
    note: str = Field(default="", max_length=200)  # brand/model/serial text if read


AgeBand = Literal["lt3", "3to6", "gt6", "unknown"]


class InventoryItem(BaseModel):
    """User-confirmed line (same shape the user edits in the UI).
    condition: working = powers on and works; damaged = does not work / physically damaged; unknown = not sure."""
    category: str
    count: int = Field(ge=1, le=10000)
    condition: Condition = "unknown"
    note: str = Field(default="", max_length=200)
    model: str = Field(default="", max_length=120)   # brand + model, typed or read from a label photo
    age_band: AgeBand = "unknown"


class PriceRange(BaseModel):
    low: float = Field(gt=0)
    median: float = Field(gt=0)
    high: float = Field(gt=0)
    n_listings: int = Field(default=0, ge=0)


class ModelSpecs(BaseModel):
    """What the model lookup learned about one device model. Every field is optional and validated."""
    query: str
    brand: str = ""
    model: str = ""
    mass_kg: Optional[float] = None
    release_year: Optional[int] = None
    refurb: Optional[PriceRange] = None         # refurbished-market price, USD
    price_source: str = ""                      # e.g. "Reway sales 2026-Q4"
    price_updated: str = ""                     # ISO timestamp of the price-book row
    sources: list[str] = []
    confidence: float = 0.0
    fetched_at: str = ""
    market: dict = {}                           # live second-hand market report (market.research), INR


class LabelInfo(BaseModel):
    brand: str = ""
    model: str = ""
    year: Optional[int] = None
    legible: bool = False
    raw: str = ""   # text the reader saw, shown to the user so they can correct it


class LineResult(BaseModel):
    category: str
    label: str
    count: int
    condition: Condition
    note: str
    route: Literal["resell", "recycle", "hazard_handling", "rate_card"]
    value_low_usd: float   # negative = fee payable by client
    value_high_usd: float
    mass_kg: float
    hazard: Optional[str] = None
    data_bearing: bool
    co2_avoided_kg: float
    metals_recovered_g: dict[str, float]
    confidence: Optional[float] = None
    model: str = ""            # what the customer typed (kept so later edits and lookups use the same text)
    matched_model: str = ""    # canonical name found by lookup, if any
    age_band: AgeBand = "unknown"
    basis: Literal["market", "refurb_listing", "seed_resale", "material", "rate_card"] = "material"
    rate_item: str = ""        # rate-card entry used, if any
    rate_note: str = ""        # why an assumption was made (shown as a warning)
    market: dict = {}          # second-hand market evidence for this item: n, p25, median, p75, sites, listings[]
    co2_low_kg: float = 0.0
    co2_high_kg: float = 0.0
    co2_parts: dict[str, list[float]] = {}   # reuse / metals / refrigerant: [low, high]
    sources: list[str] = []


class Quote(BaseModel):
    id: str
    created: str
    detector: str
    region: str
    lines: list[LineResult]
    total_low_usd: float
    total_high_usd: float
    total_mass_kg: float
    total_co2_avoided_kg: float
    metals_recovered_g: dict[str, float]
    data_bearing_units: int
    hazard_flags: list[str]
    compliance: dict
    warnings: list[str] = []
    co2: dict = {}               # {low, high, parts:{reuse, metals, refrigerant}, sources:[...]}
    understood: list[str] = []   # read-back of the customer's description, shown for checking
    currency: str = "USD"       # display currency; all values above stay in USD and are multiplied by fx_rate for display
    fx_rate: float = 1.0


class LeadIn(BaseModel):
    quote_id: str
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    company: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=2000)
    pickup_location: str = Field(default="", max_length=200)
    distance_km: Optional[float] = Field(default=None, ge=0, le=5000)
    logistics_vehicle: str = Field(default="", max_length=120)
    logistics_low_inr: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    logistics_high_inr: Optional[float] = Field(default=None, ge=0, le=1_000_000)
