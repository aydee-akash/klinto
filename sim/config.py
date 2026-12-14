"""Fixed world setup: one city (Bengaluru), simulated platforms, one fictional brand.

All names are invented. "SwiftCart" is the default simulated platform; "Minuto" is a second,
leaner one that a scenario adds with `platforms: [swiftcart, minuto]`; "Tara Foods" is the brand.
Each platform has its own dark stores, mother hub and operating rules (PlatformSpec below).
"""

from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

import numpy as np

TZ = ZoneInfo("Asia/Kolkata")
CITY = "Bengaluru"


@dataclass(frozen=True)
class StoreSpec:
    code: str
    name: str
    area: str
    lat: float
    lng: float
    demand_factor: float  # hidden from agents: scales this store's demand


@dataclass(frozen=True)
class SkuSpec:
    code: str
    name: str
    category: str
    mrp: float  # rupees
    base_hourly: float  # mean units per hour in an average store, average hour (hidden)
    shelf_life_days: int
    case_size: int


@dataclass(frozen=True)
class WarehouseSpec:
    code: str
    name: str
    city: str
    owner: str  # 'platform' or 'brand'
    lat: float
    lng: float


_AREAS = [
    # area, lat, lng, demand factor
    ("Koramangala", 12.9352, 77.6245, 1.45),
    ("Indiranagar", 12.9784, 77.6408, 1.40),
    ("HSR Layout", 12.9116, 77.6474, 1.30),
    ("Whitefield", 12.9698, 77.7500, 1.20),
    ("Jayanagar", 12.9299, 77.5826, 1.05),
    ("JP Nagar", 12.9063, 77.5857, 1.00),
    ("BTM Layout", 12.9166, 77.6101, 1.15),
    ("Marathahalli", 12.9569, 77.7011, 1.10),
    ("Bellandur", 12.9260, 77.6762, 1.25),
    ("Electronic City", 12.8452, 77.6602, 0.90),
    ("Malleshwaram", 13.0035, 77.5710, 0.85),
    ("Rajajinagar", 12.9915, 77.5560, 0.80),
    ("Hebbal", 13.0358, 77.5970, 0.90),
    ("Yelahanka", 13.1007, 77.5963, 0.65),
    ("Banashankari", 12.9255, 77.5468, 0.75),
    ("Basavanagudi", 12.9406, 77.5738, 0.70),
    ("Sarjapur Road", 12.9010, 77.6870, 1.10),
    ("Frazer Town", 12.9980, 77.6150, 0.75),
    ("Halasuru", 12.9767, 77.6262, 0.85),
    ("Kalyan Nagar", 13.0280, 77.6400, 0.95),
]


def _store_code(area: str) -> str:
    letters = "".join(w[0] for w in area.split()) if " " in area else area[:3]
    return f"BLR-{letters.upper()}"


STORES: list[StoreSpec] = [
    StoreSpec(_store_code(a), f"SwiftCart {a}", a, lat, lng, f) for a, lat, lng, f in _AREAS
]

SKUS: list[SkuSpec] = [
    SkuSpec("TF-CHIPS-MASALA", "Masala Potato Chips 52 g", "snacks", 20, 1.2, 120, 48),
    SkuSpec("TF-CHIPS-SALT", "Salted Potato Chips 52 g", "snacks", 20, 1.0, 120, 48),
    SkuSpec("TF-NACHO", "Nacho Crisps 60 g", "snacks", 30, 0.6, 150, 36),
    SkuSpec("TF-BHUJIA", "Aloo Bhujia 200 g", "snacks", 55, 0.5, 120, 24),
    SkuSpec("TF-PEANUT", "Masala Peanuts 150 g", "snacks", 40, 0.4, 150, 24),
    SkuSpec("TF-COOKIES", "Butter Cookies 200 g", "snacks", 40, 0.6, 180, 24),
    SkuSpec("TF-COLA", "Cola 750 ml", "beverages", 40, 1.0, 180, 24),
    SkuSpec("TF-LEMON", "Lemon Soda 600 ml", "beverages", 35, 0.7, 180, 24),
    SkuSpec("TF-ICEDTEA", "Iced Tea 300 ml", "beverages", 45, 0.4, 180, 24),
    SkuSpec("TF-ENERGY", "Energy Drink 250 ml", "beverages", 110, 0.3, 270, 24),
    SkuSpec("TF-LASSI", "Mango Lassi 200 ml", "dairy", 30, 0.5, 30, 30),
    SkuSpec("TF-PANEER", "Fresh Paneer 200 g", "dairy", 90, 0.6, 10, 20),
    SkuSpec("TF-CURD", "Set Curd 400 g", "dairy", 50, 0.8, 7, 20),
    SkuSpec("TF-ATTA", "Whole Wheat Atta 5 kg", "staples", 260, 0.3, 90, 4),
    SkuSpec("TF-POHA", "Thick Poha 500 g", "staples", 45, 0.3, 180, 24),
]

PLATFORM_WH = WarehouseSpec(
    "SC-BLR-MH1", "SwiftCart Bengaluru Mother Hub", CITY, "platform", 12.9950, 77.7150
)
BRAND_WH = WarehouseSpec("TF-BLR-DC", "Tara Foods Bengaluru DC", CITY, "brand", 13.0290, 77.5180)
BRAND_ALT_WH = WarehouseSpec(
    "TF-MAA-DC", "Tara Foods Chennai DC", "Chennai", "brand", 13.0827, 80.2707
)

# Demand shape by hour of day (IST), normalised to mean 1.
_PROFILE = np.array(
    [0.3, 0.2, 0.1, 0.1, 0.1, 0.2, 0.5, 0.9, 1.3, 1.4, 1.2, 1.1,
     1.2, 1.1, 1.0, 1.0, 1.1, 1.3, 1.6, 1.8, 1.9, 1.7, 1.2, 0.6]
)  # fmt: skip
HOURLY_PROFILE = _PROFILE / _PROFILE.mean()
WEEKEND_FACTOR = 1.15

# Platform store replenishment: trucks leave the mother hub at these hours, arrive LEAD later.
STORE_CYCLE_HOURS = (6, 14, 22)
STORE_LEAD_HOURS = 2
STORE_CYCLE_GAP = 8

# Platform purchase orders to the brand: checked daily at this hour, in days of city demand.
PO_HOUR = 9
PO_TRIGGER_DAYS = 3.0
PO_ORDER_UP_TO_DAYS = 4.5
PO_CONFIRM_HOURS = 2  # brand confirms an open PO after this long
PO_EXPIRY_HOURS = 48  # an unconfirmed PO expires after this long

# Delivery slots at the platform warehouse.
SLOT_START_HOURS = (10, 15)
SLOT_LENGTH_HOURS = 2
SLOT_MIN_NOTICE_HOURS = 18
DISPATCH_BEFORE_SLOT_HOURS = 6
SLOT_REBOOK_DELAY_HOURS = 48

# Urgent shipments outside the PO cycle: hours from dispatch to the mother hub, per brand DC.
URGENT_LEAD_HOURS = {"brand": 6, "brand_alt": 14}

# Brand production and starting stock, in days of city demand.
BRAND_PRODUCTION_HOUR = 6
BRAND_PRODUCTION_DAYS = 1.15
START_PLATFORM_WH_DAYS = 3.5
START_BRAND_WH_DAYS = 6.0
START_BRAND_ALT_WH_DAYS = 10.0

# Selling price and ads.
SELLING_PRICE_FACTOR = 0.95  # of MRP
AD_BUDGET_SHARE = 0.08  # daily ad budget as a share of expected daily revenue
AD_BUDGET_MIN, AD_BUDGET_MAX = 20.0, 150.0
AD_CPC = 4.0
AD_ATTRIBUTED_SHARE = 0.3

# Small normal QC losses (damaged in transit).
QC_NORMAL_DAMAGE_PROB = 0.1
QC_NORMAL_DAMAGE_SHARE = (0.01, 0.03)


# ------------------------------------------------------------------ platforms
#
# Each platform's operating rules. SwiftCart's are the module constants above (unchanged), so a
# SwiftCart-only run is exactly what it always was. Minuto is leaner: more refill trucks a day
# with smaller buffers, a longer drive from its hub, a lower PO trigger, tighter delivery slots.


@dataclass(frozen=True)
class PlatformSpec:
    code: str  # 'swiftcart', 'minuto'
    name: str
    hub: WarehouseSpec
    stores: list[StoreSpec]
    # Store replenishment: trucks leave the hub at these hours and arrive lead hours later.
    store_cycle_hours: tuple[int, ...]
    store_lead_hours: int
    store_cycle_gap: int
    # Reorder-level policy: standard deviations of safety stock, and the target's cycle cover.
    reorder_safety_z: float
    target_cycle_cover: float
    # Purchase orders to the brand: checked daily at po_hour, in days of the platform's demand.
    po_hour: int
    po_trigger_days: float
    po_order_up_to_days: float
    po_expiry_hours: int
    po_prefix: str  # PO numbers: f"{po_prefix}PO-00001", urgent orders f"{po_prefix}UR-00001"
    # Delivery slots at the hub.
    slot_start_hours: tuple[int, ...]
    slot_length_hours: int
    slot_min_notice_hours: int
    dispatch_before_slot_hours: int
    slot_rebook_delay_hours: int
    # Urgent shipments: hours from each brand DC to this hub.
    urgent_lead_hours: dict[str, int] = field(default_factory=dict)
    start_hub_days: float = 3.5
    # The people: account manager and seller support (simulated in sim/counterparts.py).
    am_name: str = ""
    am_team: str = ""
    support_name: str = ""


SWIFTCART = PlatformSpec(
    code="swiftcart",
    name="SwiftCart",
    hub=PLATFORM_WH,
    stores=STORES,
    store_cycle_hours=STORE_CYCLE_HOURS,
    store_lead_hours=STORE_LEAD_HOURS,
    store_cycle_gap=STORE_CYCLE_GAP,
    reorder_safety_z=3.0,
    target_cycle_cover=1.5,
    po_hour=PO_HOUR,
    po_trigger_days=PO_TRIGGER_DAYS,
    po_order_up_to_days=PO_ORDER_UP_TO_DAYS,
    po_expiry_hours=PO_EXPIRY_HOURS,
    po_prefix="",
    slot_start_hours=SLOT_START_HOURS,
    slot_length_hours=SLOT_LENGTH_HOURS,
    slot_min_notice_hours=SLOT_MIN_NOTICE_HOURS,
    dispatch_before_slot_hours=DISPATCH_BEFORE_SLOT_HOURS,
    slot_rebook_delay_hours=SLOT_REBOOK_DELAY_HOURS,
    urgent_lead_hours=URGENT_LEAD_HOURS,
    start_hub_days=START_PLATFORM_WH_DAYS,
    am_name="Priya",
    am_team="SwiftCart Brand Partnerships",
    support_name="SwiftCart Seller Support",
)

# Minuto runs ten dark stores in a subset of SwiftCart's areas, a few hundred metres away, with
# its own customers (its own demand factors).
_MINUTO_AREAS = [
    # area, demand factor
    ("Koramangala", 1.10),
    ("Indiranagar", 1.20),
    ("HSR Layout", 1.15),
    ("Whitefield", 1.30),
    ("BTM Layout", 0.95),
    ("Marathahalli", 1.05),
    ("Bellandur", 1.10),
    ("Electronic City", 1.00),
    ("Sarjapur Road", 1.20),
    ("Kalyan Nagar", 0.85),
]
_AREA_AT = {a: (lat, lng) for a, lat, lng, _ in _AREAS}
MINUTO_STORES: list[StoreSpec] = [
    StoreSpec(
        _store_code(a).replace("BLR-", "MN-"),
        f"Minuto {a}",
        a,
        round(_AREA_AT[a][0] + 0.0045, 4),
        round(_AREA_AT[a][1] - 0.0055, 4),
        f,
    )
    for a, f in _MINUTO_AREAS
]
MINUTO_WH = WarehouseSpec("MN-BLR-MH1", "Minuto Bengaluru Hub", CITY, "platform", 12.8890, 77.6380)

MINUTO = PlatformSpec(
    code="minuto",
    name="Minuto",
    hub=MINUTO_WH,
    stores=MINUTO_STORES,
    store_cycle_hours=(5, 11, 16, 20),
    store_lead_hours=3,
    store_cycle_gap=6,
    reorder_safety_z=2.75,
    target_cycle_cover=1.2,
    po_hour=7,
    po_trigger_days=3.0,
    po_order_up_to_days=4.0,
    po_expiry_hours=36,
    po_prefix="MN-",
    slot_start_hours=(8, 13, 18),
    slot_length_hours=1,
    slot_min_notice_hours=12,
    dispatch_before_slot_hours=7,
    slot_rebook_delay_hours=24,
    urgent_lead_hours={"brand": 7, "brand_alt": 11},
    start_hub_days=3.0,
    am_name="Arjun",
    am_team="Minuto Partner Success",
    support_name="Minuto Brand Care",
)

PLATFORMS: dict[str, PlatformSpec] = {p.code: p for p in (SWIFTCART, MINUTO)}
PLATFORM_CODES: tuple[str, ...] = tuple(PLATFORMS)
DEFAULT_PLATFORM = SWIFTCART.code


def platform_of_store(code: str) -> str | None:
    """The platform a store code belongs to (store codes are unique across platforms)."""
    for p in PLATFORMS.values():
        if any(s.code == code for s in p.stores):
            return p.code
    return None
