"""Size and partition a balanced production plan, given candidate physical stamps.

Only exclusive suppliers can be merged with their consumer. That makes the
mergeable edges a forest, even when the original recipe graph is a DAG. A
choice at one node covers that stage and zero or more descendants. Its
remaining dependencies are independent trees, so we can compare overlapping
merges without enumerating all partitions.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cached_property
from typing import TYPE_CHECKING

from .catalog import Machine
from .chain import Plan

if TYPE_CHECKING:
    from .layout import Row
    from .shared import Candidate


@dataclass(frozen=True, order=True, slots=True)
class SprayFeeds:
    """Automatic station-throughput tie-break, counted per physical service.

    Minimize exposed inlets first, then dedicated spray-only stations, then
    boxes. Reuse is recorded but not rewarded: an uncoated stamp costs zero
    too, and adding another station can never earn preference points.
    """

    exposed: int = 0
    dedicated: int = 0
    boxes: int = 0
    reused: int = field(default=0, compare=False)

    @property
    def total(self) -> int:
        return self.exposed + self.dedicated + self.boxes + self.reused

    def repeated(self, n: int) -> SprayFeeds:
        if self is NO_FEEDS or n == 1:
            return self
        return SprayFeeds(self.exposed * n, self.dedicated * n, self.boxes * n, self.reused * n)

    def __add__(self, other: SprayFeeds) -> SprayFeeds:
        if self is NO_FEEDS:
            return other
        if other is NO_FEEDS:
            return self
        return SprayFeeds(self.exposed + other.exposed, self.dedicated + other.dedicated,
                          self.boxes + other.boxes, self.reused + other.reused)


NO_FEEDS = SprayFeeds()


@dataclass(frozen=True)
class Tile:
    machine: Machine
    sorter: Machine
    count: int
    capacity: Fraction  # stage cycles/min or shared group's terminal products/min
    buildings: int
    footprint: int
    power: int | Fraction
    recipe_ids: tuple[int, ...]
    variant: int | None = None
    shared: Candidate | None = None
    lab_layers: tuple[int, ...] = ()  # count is horizontal bases; capacity includes every layer
    stations: int = 0  # physical PLS + ILS, including auxiliaries, per stamp
    delivery: str | None = None
    array: object | None = None
    fitted: Row | None = None
    auto_feeds: SprayFeeds = NO_FEEDS
    width: int = 0  # reserved cell pitches, including auxiliary services
    height: int = 0
    box_fallback: bool = False  # request a box only at ILSs without a spare slot
    open_warpers: int | None = None  # exposed tanks; None when not ranking joint services
    splitter_boxes: bool = False  # direct belt ports under the depots instead of transfer arms
    depots: int = 0  # prefer fewer box transfers at identical production footprints

    def price(self, objective: str, *, station_cap: bool, extra: int = 0):
        """Same ordering for pre-fit dominance and final, repeated choices."""
        size = self.buildings + extra
        rank_services = objective == "throughput" and (station_cap or self.open_warpers is not None)
        feeds = self.auto_feeds if rank_services else NO_FEEDS
        primary = {"footprint": self.footprint, "power": self.power}.get(objective, size)
        if objective == "throughput" and station_cap:
            primary = self.footprint
        depots = self.depots if objective == 'footprint' else 0
        return (self.open_warpers or 0) + feeds.exposed, feeds, primary, depots, size, self.footprint

    def run(self, demand: Fraction, objective: str, *, station_cap: bool = False) -> Choice:
        n = math.ceil(demand / self.capacity)
        inlets, feeds, primary, depots, size, area = self.price(objective, station_cap=station_cap)
        return Choice(n * primary, n * size, n * area, n, ((self, n),), n * self.stations,
                      open_inlets=n * inlets, feeds=feeds.repeated(n), depots=n * depots)


@dataclass(frozen=True, order=True)
class Choice:
    """An additive, lexicographically ordered score and the stamps that achieve it."""

    # Compare all automatically exposed services before preferring a spray
    # source. Shifting the manual hookup to another item isn't automation.
    open_inlets: int = field(default=0, kw_only=True)
    feeds: SprayFeeds = field(default=NO_FEEDS, kw_only=True)
    primary: int | Fraction = 0
    depots: int = field(default=0, kw_only=True)
    buildings: int = 0
    footprint: int = 0
    placements: int = 0
    runs: tuple[tuple[Tile, int], ...] = field(default=(), compare=False)
    stations: int = field(default=0, compare=False)  # constraint, not an objective

    def __add__(self, other: Choice) -> Choice:
        return Choice(self.primary + other.primary, self.buildings + other.buildings,
                      self.footprint + other.footprint, self.placements + other.placements,
                      self.runs + other.runs, self.stations + other.stations,
                      open_inlets=self.open_inlets + other.open_inlets, feeds=self.feeds + other.feeds,
                      depots=self.depots + other.depots)


def _frontier(states: Iterable[Choice]) -> list[Choice]:
    """Pareto frontier ordered from minimum spend to minimum objective."""
    by_spend = {}
    for state in states:
        spent = state.buildings
        if spent not in by_spend or state < by_spend[spent]:
            by_spend[spent] = state
    best = []
    for spent in sorted(by_spend):
        if not best or by_spend[spent] < best[-1]:
            best.append(by_spend[spent])
    return best


@dataclass
class Family:
    """Reusable physical alternatives for the same recipes, ratios and modes."""

    tiles: list[Tile]
    cache: dict[tuple[Fraction, str], list[Choice]] = field(default_factory=dict)

    def options(self, demand: Fraction, objective: str) -> list[Choice]:
        key = demand, objective
        if key not in self.cache:
            self.cache[key] = _frontier(t.run(demand, objective) for t in self.tiles)
        return self.cache[key]

    @cached_property
    def station_rates(self) -> list[tuple[Fraction, int, int]]:
        from ._station_allocation import family_rates

        return family_rates(self, dual=False)

    @cached_property
    def dual_rates(self) -> list[tuple[Fraction, int, int]]:
        from ._station_allocation import family_rates

        return family_rates(self, dual=True)

    @cached_property
    def rates(self) -> list[tuple[Fraction, int]]:
        """Remove stamps that cannot improve a throughput feasibility check."""
        fastest = {}
        for t in self.tiles:
            fastest[t.buildings] = max(t.capacity, fastest.get(t.buildings, 0))
        result = []
        for size in sorted(fastest):
            if not result or fastest[size] > result[-1][0]:
                result.append((fastest[size], size))
        return result


@dataclass(eq=False)
class _Block:
    demand: Fraction  # per final product
    family: Family
    dependencies: tuple[int, ...]


class Factory:
    def __init__(self, plan: Plan, groups: list[tuple[tuple[int, ...], Fraction, Family]]):
        # A hidden producer has exactly one output, consumed only by its parent.
        # Other edges remain ordinary belt/station interfaces between modules.
        hidden = {i for indices, _, _ in groups for i in indices[:-1]}
        consumers = defaultdict(list)
        for i, stage in enumerate(plan.stages):
            for item in stage.inputs:
                consumers[item].append(i)
        children = defaultdict(list)
        for i in sorted(hidden):
            item, = plan.stages[i].outputs
            parent, = consumers[item]
            children[parent].append(i)

        self.nodes: list[list[_Block]] = [[] for _ in plan.stages]
        self.roots = [i for i in range(len(plan.stages)) if i not in hidden]
        for indices, demand, family in groups:
            outside = tuple(c for i in indices for c in children[i] if c not in indices)
            self.nodes[indices[-1]].append(_Block(demand, family, outside))
        if self._best(lambda block: 0, 0) is None:
            raise ValueError("no complete layout within the research limit")

    def _best(self, price, zero):
        """Minimize an additive scalar spend or lexicographic Choice over the forest."""
        values = []
        for options in self.nodes:
            possible = (
                cost + sum((values[i] for i in block.dependencies), zero)
                for block in options if all(values[i] is not None for i in block.dependencies)
                if (cost := price(block)) is not None
            )
            values.append(min(possible, default=None))
        if any(values[i] is None for i in self.roots):
            return None
        return sum((values[i] for i in self.roots), zero)

    def max_rate(self, budget: int | None, cap: Fraction | None, max_stations: int | None = None) -> Fraction:
        if max_stations is not None:
            from ._station_allocation import max_rate

            return max_rate(self, budget, cap, max_stations)
        if budget is None:
            if cap is None:
                raise ValueError("throughput needs a building, station or supply limit")
            return cap
        rates = {b: [(r / b.demand, n) for r, n in b.family.rates]
                 for options in self.nodes for b in options}
        if cap is not None and self._best(
            lambda b: min(math.ceil(cap / r) * n for r, n in rates[b]), 0
        ) <= budget:
            return cap

        # A budget optimum occurs at a whole number of stamps of a bottleneck
        # tile. All such rates lie on this exact lattice. Feasibility is monotone.
        scale = math.lcm(*(r.denominator for entries in rates.values() for r, _ in entries))
        costs = {b: [(int(r * scale), n) for r, n in entries] for b, entries in rates.items()}
        high = min(max((budget // n) * r for b in self.nodes[i] for r, n in costs[b]) for i in self.roots)
        low = 0
        while low < high:
            mid = (low + high + 1) // 2
            total = self._best(lambda b: min(((mid + r - 1) // r) * n for r, n in costs[b]), 0)
            if total <= budget:
                low = mid
            else:
                high = mid - 1
        if not low:
            raise ValueError("building budget is too small for a complete factory")
        return Fraction(low, scale)

    def choose(self, rate: Fraction, objective: str, budget: int | None,
               max_stations: int | None = None) -> Choice:
        if max_stations is not None:
            from ._station_allocation import choose

            return choose(self, rate, objective, budget, max_stations)

        def options(block):
            return block.family.options(block.demand * rate, objective)

        best = self._best(lambda b: options(b)[-1], Choice())
        if budget is None or best.buildings <= budget:
            return best
        minimum = self._best(lambda b: options(b)[0].buildings, 0)
        if minimum > budget:
            raise ValueError(f"target requires at least {minimum} buildings; budget is {budget}")

        # Area and power can trade off against building spend across stages.
        # Keep non-dominated partial factories instead of imposing local quotas.
        states = []

        def combine(current, dependencies):
            for i in dependencies:
                current = _frontier(a + b for a in current for b in states[i]
                                    if a.buildings + b.buildings <= budget)
            return current

        for node in self.nodes:
            states.append(_frontier(choice for b in node for choice in combine(options(b), b.dependencies)))
        return combine([Choice()], self.roots)[-1]
