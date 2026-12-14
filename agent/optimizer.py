"""Stock allocation for urgent shipments, solved with OR-Tools (the LLM never does this math).

Several products can need an urgent shipment at once, and the brand's stock is split across two
DCs: Bengaluru (6 hours to SwiftCart's mother hub) and Chennai (14 hours). A linear program
decides how many units of each product to send from each DC:

  maximise   sum over (product, DC) of  (value of a unit - cost of that route) * units
  subject to units sent per product <= its shortfall at the mother hub
             units from a DC per product <= what that DC can spare (stock minus its reserve)
             units on one truck per DC <= the truck's capacity

The value of a unit is its selling price; a slower route costs more (freight plus the sales lost
while the truck is on the road), so Bengaluru is used first and Chennai covers the rest.

With a second platform (Minuto), the same product can be short at two hubs at once, and each
hub is its own route (its own lead time, cost and trucks). Then the DCs' spare stock of that
product is shared between the hubs, and when it cannot cover both, the program first maximises
the share of each hub's shortfall it covers (the same share for every hub that needs it), so
one platform is not left empty to fill the other; the route costs settle the rest. A product
that only one hub needs is planned exactly as before.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from ortools.linear_solver import pywraplp

DEFAULT_HUB = "swiftcart"
LEAD_HOURS = {"brand": 6, "brand_alt": 14}  # to SwiftCart's mother hub
ROUTE_COST = {"brand": 2.0, "brand_alt": 6.0}  # rupees per unit
TRUCK_UNITS = {"brand": 6000, "brand_alt": 6000}
RESERVE_DAYS = {"brand": 0.5, "brand_alt": 0.0}  # stock each DC keeps for its regular orders

# Per hub: lead hours and route cost from each DC (Minuto's hub is south-east of the city,
# a little further from the Bengaluru DC and nearer the Chennai road).
HUB_LEAD_HOURS = {DEFAULT_HUB: LEAD_HOURS, "minuto": {"brand": 7, "brand_alt": 11}}
HUB_ROUTE_COST = {DEFAULT_HUB: ROUTE_COST, "minuto": {"brand": 2.5, "brand_alt": 5.0}}


@dataclass
class Need:
    sku: str
    shortfall: int  # units the mother hub is short of its cover target
    price: float
    daily: float  # expected city sales per day (on this hub's platform)
    stock: dict[str, int]  # units on hand at each brand DC
    hub: str = DEFAULT_HUB  # whose mother hub (platform code)


def allocate(needs: list[Need]) -> dict[str, dict[str, int]]:
    """Units per SKU per source DC, for needs at one hub. Products with no shortfall or no
    stock are left out."""
    return {sku: lines for (sku, _hub), lines in allocate_hubs(needs).items()}


def allocate_hubs(needs: list[Need]) -> dict[tuple[str, str], dict[str, int]]:
    """Units per (SKU, hub) per source DC."""
    needs = [n for n in needs if n.shortfall > 0]
    if not needs:
        return {}
    solver = pywraplp.Solver.CreateSolver("GLOP")
    cost = {n.hub: HUB_ROUTE_COST.get(n.hub, ROUTE_COST) for n in needs}
    x = {}
    for n in needs:
        for src in LEAD_HOURS:
            spare = max(0.0, n.stock.get(src, 0) - RESERVE_DAYS[src] * n.daily)
            x[n.sku, n.hub, src] = solver.NumVar(0, spare, f"{n.sku}@{n.hub}@{src}")
        solver.Add(sum(x[n.sku, n.hub, s] for s in LEAD_HOURS) <= n.shortfall)
    hubs = list(dict.fromkeys(n.hub for n in needs))
    for hub in hubs:  # one truck per DC per hub
        for src, cap in TRUCK_UNITS.items():
            solver.Add(sum(x[n.sku, n.hub, src] for n in needs if n.hub == hub) <= cap)
    objective = sum(
        (n.price - cost[n.hub][s]) * x[n.sku, n.hub, s] for n in needs for s in LEAD_HOURS
    )

    by_sku: dict[str, list[Need]] = defaultdict(list)
    for n in needs:
        by_sku[n.sku].append(n)
    for sku, group in by_sku.items():
        if len(group) < 2:
            continue
        # Shared stock: what a DC can spare of this product, across every hub that needs it.
        daily = sum(n.daily for n in group)
        for src in LEAD_HOURS:
            spare = max(0.0, group[0].stock.get(src, 0) - RESERVE_DAYS[src] * daily)
            solver.Add(sum(x[sku, n.hub, src] for n in group) <= spare)
        # Fair share first: every hub gets at least `fill` of its shortfall.
        fill = solver.NumVar(0, 1, f"{sku}@fill")
        for n in group:
            solver.Add(sum(x[sku, n.hub, s] for s in LEAD_HOURS) >= fill * n.shortfall)
        weight = sum(n.price * n.shortfall for n in group) + 1.0  # outranks any route saving
        objective += weight * fill
    solver.Maximize(objective)
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return {}
    out: dict[tuple[str, str], dict[str, int]] = {}
    for n in needs:
        lines = {s: int(x[n.sku, n.hub, s].solution_value()) for s in LEAD_HOURS}
        lines = {s: q for s, q in lines.items() if q > 0}
        if lines:
            out[n.sku, n.hub] = lines
    return out
