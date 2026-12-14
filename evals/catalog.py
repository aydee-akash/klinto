"""The scenario catalogue the agents are scored on.

- ci:   the hand-written scenarios in sim/scenarios/ (one per cause variant, the cricket-final
        demo and a quiet baseline) plus the two rejection variants that have no file. Runs in CI.
- full: ci plus two generated scenarios per cause variant (other seeds, products, stores and
        timings) and a few stacked causes on one product.

Minuto (a second platform; every Minuto scenario runs SwiftCart alongside it):
- ci adds the two-platform file (sim/scenarios/two_platforms.yaml: the same product out on both
  apps for different causes), a low reorder level, a delisting and an unconfirmed PO on Minuto,
  and a brand-wide short shipment that leaves both hubs short, so the optimizer must split the
  brand's stock between them.
- full adds every other cause variant on Minuto.

Generated scenarios are deterministic: the same name always builds the same scenario.
"""

from __future__ import annotations

import random
from pathlib import Path

from sim import config as C
from sim.scenario import Injection, Scenario, load

SCENARIO_DIR = Path(__file__).resolve().parent.parent / "sim" / "scenarios"
SKUS = [s.code for s in C.SKUS]
BUSY_SKUS = [s.code for s in C.SKUS if s.base_hourly >= 0.6]  # sell enough to empty a shelf
STORES = [s.code for s in C.STORES]
BUSY_STORES = STORES[:10]  # the ten busiest areas
MINUTO_STORES = [s.code for s in C.MINUTO_STORES]
BOTH = ["swiftcart", "minuto"]


def _pick(rng: random.Random, pool: list[str], n: int) -> list[str]:
    return sorted(rng.sample(pool, n))


def _variant(cause: str, variant: str | None, k: int) -> Scenario:
    """The k-th generated scenario for one cause variant."""
    seed = 1000 + 97 * k + sum(map(ord, f"{cause}{variant}"))
    rng = random.Random(seed)
    sku = rng.choice(BUSY_SKUS)
    name = f"gen_{variant or cause}_{k}"
    days, inj = 10, None
    match cause, variant:
        case "short_shipment", _:
            inj = dict(day=2, hour=0, duration_hours=168, params={"brand_stock_days": 0.3})
        case "po_problem", _:
            inj = dict(day=2, hour=0, duration_hours=144)
        case "warehouse_rejection", _:
            share = 1.0 if variant != "damaged" else rng.choice([0.7, 0.85])
            inj = dict(day=2, hour=0, duration_hours=144, params={"reject_share": share})
        case "platform_not_moving", "low_reorder":
            days = 8
            inj = dict(
                stores=_pick(rng, BUSY_STORES, rng.randint(5, 8)),
                day=3,
                hour=0,
                duration_hours=96,
                params={"factor": rng.choice([0.25, 0.3])},
            )
        case "platform_not_moving", "dispatch_stalled":
            days = 8
            inj = dict(
                stores=_pick(rng, STORES, rng.randint(4, 6)), day=3, hour=0, duration_hours=60
            )
        case "demand_spike", _:
            days = 7
            kind = rng.choice(["cricket", "festival", "rain"])
            event = {
                "cricket": "IPL playoff: Bengaluru vs Chennai",
                "festival": "Diwali eve",
                "rain": "Heavy rain warning",
            }[kind]
            inj = dict(
                day=4,
                hour=rng.choice([17, 18, 19]),
                duration_hours=6,
                params={"multiplier": rng.choice([4, 5]), "event_name": event, "event_kind": kind},
            )
        case "listing_problem", _:
            days = 7
            inj = dict(
                stores=_pick(rng, BUSY_STORES, rng.randint(3, 5)),
                day=3,
                hour=rng.choice([8, 10, 12]),
                duration_hours=rng.choice([36, 48]),
            )
    assert inj is not None
    return Scenario(
        name=name,
        description=f"Generated: {cause} ({variant}) on {sku}",
        seed=seed,
        days=days,
        injections=[Injection(cause=cause, variant=variant, skus=[sku], **inj)],
    )


def _minuto(cause: str, variant: str | None, k: int = 0) -> Scenario:
    """A cause variant injected on Minuto, with SwiftCart running alongside (untouched)."""
    sc = _variant(cause, variant, k)
    inj = sc.injections[0]
    seed = 5000 + sc.seed
    rng = random.Random(seed)
    stores = inj.stores
    if stores != "all":  # the same number of stores, picked from Minuto's ten
        stores = _pick(rng, MINUTO_STORES, min(len(stores), len(MINUTO_STORES) - 2))
    params = dict(inj.params)
    if cause == "short_shipment":  # aimed at one platform: the brand ships its POs short
        params = {"ship_share": 0.25}
    return Scenario(
        name=f"mn_{variant or cause}_{k}",
        description=f"Generated: {cause} ({variant}) on Minuto, {inj.skus[0]}",
        seed=seed,
        days=sc.days,
        platforms=BOTH,
        injections=[
            inj.model_copy(update={"platform": "minuto", "stores": stores, "params": params})
        ],
    )


def _split_short() -> Scenario:
    """Brand-wide shortfall on one product: both hubs run short, both DCs are low, so one
    optimizer call must split what the brand has between SwiftCart and Minuto."""
    return Scenario(
        name="mn_split_short",
        description="Brand short on cola at both DCs; SwiftCart and Minuto both need it.",
        seed=6101,
        days=9,
        platforms=BOTH,
        injections=[
            Injection(
                cause="short_shipment",
                platform="all",
                skus=["TF-COLA"],
                day=2,
                hour=0,
                duration_hours=144,
                params={"brand_stock_days": 0.3, "alt_stock_days": 1.2},
            )
        ],
    )


def _stacked() -> list[Scenario]:
    return [
        Scenario(
            name="gen_stack_reorder_spike",
            description="Low reorder levels, then a festival spike, on cola.",
            seed=3101,
            days=7,
            injections=[
                Injection(
                    cause="platform_not_moving",
                    variant="low_reorder",
                    skus=["TF-COLA"],
                    stores=BUSY_STORES[:7],
                    day=3,
                    hour=0,
                    duration_hours=96,
                    params={"factor": 0.4},
                ),
                Injection(
                    cause="demand_spike",
                    skus=["TF-COLA"],
                    day=5,
                    hour=18,
                    duration_hours=6,
                    params={"multiplier": 4, "event_name": "Diwali eve", "event_kind": "festival"},
                ),
            ],
        ),
        Scenario(
            name="gen_stack_short_rejected",
            description="The brand ships short and what does arrive is rejected (lemon soda).",
            seed=3102,
            days=10,
            injections=[
                Injection(
                    cause="short_shipment",
                    skus=["TF-LEMON"],
                    day=2,
                    hour=0,
                    duration_hours=168,
                    params={"brand_stock_days": 0.6},
                ),
                Injection(
                    cause="warehouse_rejection",
                    variant="damaged",
                    skus=["TF-LEMON"],
                    day=2,
                    hour=0,
                    duration_hours=168,
                    params={"reject_share": 0.6},
                ),
            ],
        ),
        Scenario(
            name="gen_stack_stalled_spike",
            description="The hub stops dispatching to five stores during a cricket spike.",
            seed=3103,
            days=7,
            injections=[
                Injection(
                    cause="platform_not_moving",
                    variant="dispatch_stalled",
                    skus=["TF-CHIPS-SALT"],
                    stores=["BLR-KOR", "BLR-IND", "BLR-HL", "BLR-BL", "BLR-JN"],
                    day=4,
                    hour=6,
                    duration_hours=48,
                ),
                Injection(
                    cause="demand_spike",
                    skus=["TF-CHIPS-SALT"],
                    day=4,
                    hour=18,
                    duration_hours=6,
                    params={
                        "multiplier": 4,
                        "event_name": "T20 final: India vs England",
                        "event_kind": "cricket",
                    },
                ),
            ],
        ),
    ]


def _files() -> list[Scenario]:
    return [load(p) for p in sorted(SCENARIO_DIR.glob("*.yaml"))]


VARIANT_LIST = [
    ("short_shipment", None),
    ("po_problem", "unfilled"),
    ("po_problem", "missed_slot"),
    ("platform_not_moving", "low_reorder"),
    ("platform_not_moving", "dispatch_stalled"),
    ("demand_spike", None),
    ("listing_problem", "delisted"),
    ("listing_problem", "not_serviceable"),
    ("listing_problem", "phantom"),
    ("warehouse_rejection", "short_shelf_life"),
    ("warehouse_rejection", "damaged"),
    ("warehouse_rejection", "qc_failed"),
]


MINUTO_CI = [
    ("platform_not_moving", "low_reorder"),
    ("listing_problem", "delisted"),
    ("po_problem", "unfilled"),
]


def scenarios(name: str) -> list[Scenario]:
    ci = _files() + [
        _variant("warehouse_rejection", "damaged", 0),
        _variant("warehouse_rejection", "qc_failed", 0),
    ]
    ci += [_minuto(c, v) for c, v in MINUTO_CI] + [_split_short()]
    if name == "ci":
        return ci
    if name == "full":
        extra = [_variant(c, v, k) for c, v in VARIANT_LIST for k in (1, 2)]
        minuto = [_minuto(c, v) for c, v in VARIANT_LIST if (c, v) not in MINUTO_CI]
        return ci + extra + _stacked() + minuto
    if name == "smoke":  # for tests: three quick, clear-cut scenarios
        keep = {"cricket_final", "delisted", "dispatch_stalled"}
        return [s for s in ci if s.name in keep]
    raise ValueError(f"unknown set {name!r}: ci, full or smoke")


# What each injected cause is called when a shuffled run reveals its answer.
CAUSE_WORDS = {
    ("short_shipment", None): "the brand shipped too little",
    ("po_problem", "unfilled"): "a purchase order went unfilled",
    ("po_problem", "missed_slot"): "a warehouse delivery slot was missed",
    ("platform_not_moving", "low_reorder"): "the platform set reorder levels too low",
    ("platform_not_moving", "dispatch_stalled"): "the platform hub stopped dispatching",
    ("demand_spike", None): "demand spiked",
    ("listing_problem", "delisted"): "the product was delisted",
    ("listing_problem", "not_serviceable"): "the product was marked not serviceable",
    ("listing_problem", "phantom"): "the app showed stock that wasn't there",
    ("warehouse_rejection", "short_shelf_life"): "a batch was rejected for short shelf life",
    ("warehouse_rejection", "damaged"): "a batch was rejected for damaged packaging",
    ("warehouse_rejection", "qc_failed"): "a batch failed the quality check",
}


SHUFFLE_MINUTO_SHARE = 1 / 3  # of single-cause shuffles


def shuffled(seed: int) -> tuple[Scenario, str]:
    """A random problem for a live run, and its answer in plain words.

    Usually one cause variant (any of the twelve, on a random product, stores and timing), and a
    third of those land on Minuto with SwiftCart running alongside; one run in four stacks two
    causes on one product (on SwiftCart). The scenario is named "shuffle" so nothing the agents
    or Ask Klinto can read gives the answer away; the answer stays with the live run.
    """
    rng = random.Random(seed)
    if rng.random() < 0.25:
        base = rng.choice(_stacked())
        sku = rng.choice(BUSY_SKUS)
        sc = base.model_copy(
            update={
                "seed": rng.randint(10_000, 999_999),
                "injections": [i.model_copy(update={"skus": [sku]}) for i in base.injections],
            }
        )
    else:
        cause, variant = rng.choice(VARIANT_LIST)
        k = rng.randint(100, 99_999)
        on_minuto = rng.random() < SHUFFLE_MINUTO_SHARE
        sc = _minuto(cause, variant, k) if on_minuto else _variant(cause, variant, k)
    names = {s.code: s.name for s in C.SKUS}
    parts = []
    for inj in sc.injections:
        where = "every store" if inj.stores == "all" else f"{len(inj.stores)} stores"
        on = " on Minuto" if inj.platform == "minuto" else ""
        parts.append(
            f"{CAUSE_WORDS[(inj.cause, inj.variant)]}{on} ({names[inj.skus[0]]}, {where},"
            f" from day {inj.day} {inj.hour:02d}:00)"
        )
    answer = "It was: " + " and ".join(parts) + "."
    hidden = sc.model_copy(update={"name": "shuffle", "description": "A random problem, hidden"})
    return hidden, answer
