"""Scenario files: which causes to inject, where and when. Loaded from YAML."""

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from sim import config as C

Cause = Literal[
    "short_shipment",  # brand shipped too little
    "po_problem",  # PO unfilled or delivery slot missed
    "platform_not_moving",  # platform warehouse has stock, dark stores do not
    "demand_spike",  # sales far above forecast
    "listing_problem",  # delisted, not serviceable, or phantom stock
    "warehouse_rejection",  # rejected at the platform warehouse
]
CAUSES: tuple[str, ...] = Cause.__args__

VARIANTS: dict[str, tuple[str | None, ...]] = {
    "short_shipment": (None,),
    "po_problem": ("unfilled", "missed_slot"),
    "platform_not_moving": ("low_reorder", "dispatch_stalled"),
    "demand_spike": (None,),
    "listing_problem": ("delisted", "not_serviceable", "phantom"),
    "warehouse_rejection": ("short_shelf_life", "damaged", "qc_failed"),
}

# Who is responsible, by default. 'none' = nobody's fault (a demand spike).
RESPONSIBLE: dict[str, str] = {
    "short_shipment": "brand",
    "po_problem": "brand",
    "platform_not_moving": "platform",
    "demand_spike": "none",
    "listing_problem": "platform",
    "warehouse_rejection": "brand",
}

SKU_CODES = {s.code for s in C.SKUS}
STORE_CODES = {s.code for s in C.STORES}  # SwiftCart's (the default platform)
PLATFORM_STORE_CODES = {p.code: {s.code for s in p.stores} for p in C.PLATFORMS.values()}
ALL_PLATFORMS = "all"


class Injection(BaseModel):
    """One injected cause.

    platform: which platform it hits (default SwiftCart); stores are that platform's stores, and
    a brand-side cause (PO problem, rejection) happens on that platform's POs and at its hub.
    "all" hits every platform in the scenario (a city-wide demand spike, or a brand-wide
    production shortfall). In a run with one platform a short shipment is always brand-wide.
    """

    cause: Cause
    variant: str | None = None
    skus: list[str] = Field(min_length=1)
    stores: list[str] | Literal["all"] = "all"
    platform: str = C.DEFAULT_PLATFORM
    day: int = Field(ge=1, description="1-based day of the run")
    hour: int = Field(ge=0, le=23)
    duration_hours: int = Field(gt=0)
    responsible: Literal["brand", "platform", "none"] | None = None
    params: dict[str, Any] = {}

    @model_validator(mode="after")
    def _check(self) -> "Injection":
        allowed = VARIANTS[self.cause]
        if self.variant is None:
            self.variant = allowed[0]
        if self.variant not in allowed:
            raise ValueError(f"{self.cause}: variant must be one of {allowed}")
        if unknown := set(self.skus) - SKU_CODES:
            raise ValueError(f"unknown SKU codes: {sorted(unknown)}")
        if self.platform != ALL_PLATFORMS and self.platform not in C.PLATFORMS:
            raise ValueError(f"platform must be one of {[*C.PLATFORM_CODES, ALL_PLATFORMS]}")
        codes = (
            set().union(*PLATFORM_STORE_CODES.values())
            if self.platform == ALL_PLATFORMS
            else PLATFORM_STORE_CODES[self.platform]
        )
        if self.stores != "all" and (unknown := set(self.stores) - codes):
            raise ValueError(f"unknown store codes for {self.platform}: {sorted(unknown)}")
        if self.responsible is None:
            self.responsible = RESPONSIBLE[self.cause]
        return self

    @property
    def start_hour(self) -> int:
        return (self.day - 1) * 24 + self.hour

    @property
    def end_hour(self) -> int:
        return self.start_hour + self.duration_hours


class Scenario(BaseModel):
    name: str
    description: str = ""
    seed: int = 42
    days: int = Field(default=10, ge=1, le=60)
    start: datetime = datetime(2026, 11, 2, tzinfo=C.TZ)
    # Platforms in the city. SwiftCart alone unless the scenario adds Minuto.
    platforms: list[str] = Field(default_factory=lambda: [C.DEFAULT_PLATFORM], min_length=1)
    injections: list[Injection] = []

    @model_validator(mode="after")
    def _check(self) -> "Scenario":
        if unknown := set(self.platforms) - set(C.PLATFORMS):
            raise ValueError(f"unknown platforms: {sorted(unknown)}")
        if len(set(self.platforms)) != len(self.platforms):
            raise ValueError("platforms are listed twice")
        # Config order, whatever the file says: stores and random streams keep their places.
        self.platforms = [c for c in C.PLATFORM_CODES if c in self.platforms]
        if self.start.tzinfo is None:
            self.start = self.start.replace(tzinfo=C.TZ)
        if self.start.minute or self.start.second or self.start.microsecond:
            raise ValueError("start must be on the hour")
        for inj in self.injections:
            if inj.platform != ALL_PLATFORMS and inj.platform not in self.platforms:
                raise ValueError(f"injection {inj.cause} targets {inj.platform}, not in platforms")
            if inj.start_hour >= self.hours:
                raise ValueError(f"injection {inj.cause} starts after the run ends")
        return self

    @property
    def hours(self) -> int:
        return self.days * 24


def load(path: str | Path) -> Scenario:
    return Scenario.model_validate(yaml.safe_load(Path(path).read_text()))
