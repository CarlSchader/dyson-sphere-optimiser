"""Choose a repeatable, placeable production row for each step of a recipe chain."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction

from . import layout
from .catalog import ITEMS, MACHINES, MASS_LIMITS, RESEARCH, Machine, Research, item_id
from .chain import Plan, Stage, plan
from .codec import encode

Item = str | int
Rate = str | int | float | Fraction
OBJECTIVES = ("buildings", "footprint", "power", "throughput")
STATIONS = ("auto", "ils", "pls", "none")


@dataclass(frozen=True)
class Module:
    """One blueprint, to be stamped `repeat` times. `count` is machines per stamp."""

    stage: Stage
    machine: Machine
    belt: Machine
    sorter: Machine
    count: int
    repeat: int
    row: layout.Row
    icon: int

    @property
    def blueprint(self) -> str:
        return encode(self.row.buildings, f"{self.stage.recipe.name} x{self.count}", self.icon)


@dataclass(frozen=True)
class Result:
    product: int
    rate: Fraction
    research: Research
    station: str
    optimize: str
    plan: Plan
    modules: tuple[Module, ...]

    @property
    def counts(self) -> Counter[int]:
        """Total construction bill by item ID, including every repetition."""
        totals = Counter()
        for module in self.modules:
            for item, count in module.row.counts.items():
                totals[item] += count * module.repeat
        return totals

    @property
    def buildings(self) -> int:
        return self.counts.total()

    @property
    def footprint(self) -> int:
        return sum(m.repeat * m.row.width * m.row.height for m in self.modules)

    @property
    def power_kw(self) -> int:
        return _power(self.counts)

    def combined_blueprint(self) -> str:
        """Pack a small station-connected factory in one paste, or raise ValueError."""
        from .packing import pack

        buildings = pack(self.modules, self.research.limit)
        return encode(buildings, ITEMS[self.product], self.product)


def _power(counts: Mapping[int, int]) -> int:
    return sum(MACHINES[i].kw * n for i, n in counts.items())


def _rate(value: Rate) -> Fraction:
    # Bound the exponent *before* asking Fraction to expand user-supplied input.
    if type(value) is int or isinstance(value, Fraction):
        number = Fraction(value)
    elif isinstance(value, (str, float)):
        text = str(value).strip()
        if len(text) > 80 or not re.fullmatch(
            r"(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)",
            text,
        ):
            raise ValueError("rate must be a positive decimal or fraction, e.g. 60 or 5/2")
        try:
            number = Fraction(text)
        except ZeroDivisionError:
            raise ValueError("rate denominator cannot be zero") from None
    else:
        raise ValueError("rate must be a positive number")
    if number <= 0 or max(number.numerator.bit_length(), number.denominator.bit_length()) > 256:
        raise ValueError("rate must be positive and fit in a 256-bit fraction")
    return number


def _ids(items: Iterable[Item] | Item) -> set[int]:
    if isinstance(items, (str, int)):
        items = (items,)
    if not isinstance(items, Iterable):
        raise ValueError("expected an item or collection of items")
    return {item_id(i) for i in items}


def _by_id(values: Mapping | None) -> dict:
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise ValueError("supply and recipes must be mappings keyed by item")
    result = {}
    for item, value in values.items():
        key = item_id(item)
        if key in result:
            raise ValueError(f"duplicate entry for {ITEMS[key]}")
        result[key] = value
    return result


def _equipment(research: Research, use, caps) -> dict[str, list[Machine]]:
    allowed = set(research.machines)
    restricted = set()
    for forced, items in ((True, use), (False, caps)):
        for key in _ids(items):
            m = MACHINES.get(key)
            if m is None or m.kind in ("power", "pls", "ils"):
                raise ValueError(f"{ITEMS[key]} is not a production machine, belt or sorter")
            if m.kind in restricted:
                raise ValueError(f"multiple tier restrictions for {m.kind}")
            restricted.add(m.kind)
            if forced and key not in allowed:
                raise ValueError(f"{ITEMS[key]} is locked by research")
            for other in MACHINES.values():
                if other.kind == m.kind and (other.id != key if forced else other.speed > m.speed):
                    allowed.discard(other.id)
    machines = {}
    for key in sorted(allowed):
        m = MACHINES[key]
        machines.setdefault(m.kind, []).append(m)
    for kind in ("belt", "sorter"):
        if kind not in machines:
            raise ValueError(f"no unlocked {kind} matches the equipment restrictions")
    if 2201 not in allowed:
        raise ValueError("rows require a Tesla tower (2201)")
    return machines


@dataclass(frozen=True)
class _Tile:
    machine: Machine
    sorter: Machine
    count: int
    output: Fraction  # Supported final products/min, not this intermediate's rate
    buildings: int
    footprint: int
    power: int

    def run(self, rate: Fraction, objective: str) -> _Choice:
        n = math.ceil(rate / self.output)
        # Throughput has already been maximized; break ties by building count.
        primary = {"footprint": self.footprint, "power": self.power}.get(objective, self.buildings)
        return _Choice(n * primary, n * self.buildings, n * self.footprint, n, ((self, n),))


@dataclass(frozen=True, order=True)
class _Choice:
    """An additive, lexicographically ordered score and the rows that achieve it."""

    primary: int = 0
    buildings: int = 0
    footprint: int = 0
    placements: int = 0
    runs: tuple[tuple[_Tile, int], ...] = field(default=(), compare=False)

    def __add__(self, other: _Choice) -> _Choice:
        return _Choice(self.primary + other.primary, self.buildings + other.buildings,
                       self.footprint + other.footprint, self.placements + other.placements,
                       self.runs + other.runs)


def _tiles(stage: Stage, equipment: dict[str, list[Machine]], belt: Machine,
           station: str, limit: int | None, objective: str) -> list[_Tile]:
    recipe = stage.recipe
    if recipe.kind not in equipment:
        raise ValueError(f"{recipe.name}: no unlocked {recipe.kind} available")
    # Sorter tiers have identical geometry. Faster never needs more buildings,
    # but slower tiers can save power even if they need more machines.
    sorters = equipment["sorter"]
    if objective != "power":
        sorters = [max(sorters, key=lambda m: m.speed)]
    tiles = []
    problem = None
    for machine in equipment[recipe.kind]:
        for sorter in sorters:
            for count in range(1, layout.MAX_COUNT + 1):
                try:
                    row = layout.estimate(recipe, machine, belt, sorter, station, count)
                except ValueError as exc:
                    problem = problem or str(exc)
                    continue
                size = sum(row.counts.values())
                if limit is not None and size > limit:
                    problem = f"module exceeds the {limit}-building research limit"
                    continue
                tiles.append(_Tile(machine, sorter, count, row.capacity / stage.cycles,
                                   size, row.width * row.height, _power(row.counts)))
    if not tiles:
        raise ValueError(f"{recipe.name}: {problem or 'no feasible row'}")
    return tiles


def _max_rate(groups: list[list[_Tile]], budget: int | None, cap: Fraction | None) -> Fraction:
    if budget is None:
        if cap is None:
            raise ValueError("throughput needs a building budget or at least one supply rate")
        return cap
    if cap is not None and sum(
        min(math.ceil(cap / t.output) * t.buildings for t in group) for group in groups
    ) <= budget:
        return cap

    # Without a binding input cap, a budget optimum occurs at a whole number
    # of stamps of a bottleneck tile. All such rates lie on this exact lattice.
    scale = math.lcm(*(t.output.denominator for group in groups for t in group))
    costs = [[(int(t.output * scale), t.buildings) for t in group] for group in groups]
    high = min(max((budget // b) * r for r, b in group) for group in costs)
    low = 0
    while low < high:
        mid = (low + high + 1) // 2
        total = sum(min(((mid + r - 1) // r) * b for r, b in group) for group in costs)
        if total <= budget:
            low = mid
        else:
            high = mid - 1
    if not low:
        raise ValueError("building budget is too small for one module of each recipe")
    return Fraction(low, scale)


def _frontier(states: Iterable[_Choice]) -> list[_Choice]:
    """Discard partial plans dominated in both building spend and objective."""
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


def _choose(groups: list[list[_Tile]], rate: Fraction, objective: str, budget: int | None):
    options = [_frontier(t.run(rate, objective) for t in group) for group in groups]
    minimum = sum(group[0].buildings for group in options)
    if budget is not None and minimum > budget:
        raise ValueError(f"target requires at least {minimum} buildings; budget is {budget}")
    # Last entry has the best score; use the independent optima if possible.
    best = sum((group[-1] for group in options), _Choice())
    if budget is None or best.buildings <= budget:
        return best.runs

    # Area and power can trade off against building spend across stages. Keep
    # the non-dominated partial factories instead of imposing per-stage quotas.
    states = [_Choice()]
    for group in options:
        states = _frontier(a + b for a in states for b in group if a.buildings + b.buildings <= budget)
    return states[-1].runs


def generate(
    product: Item,
    rate: Rate | None = None,
    *,
    research: str | Research = "late",
    inputs: str | int = "direct",
    imports: Iterable[Item] | Item = (),
    supply: Mapping[Item, Rate] | None = None,
    recipes: Mapping[Item, int] | None = None,
    station: str = "auto",
    optimize: str = "buildings",
    budget: int | None = None,
    use: Iterable[Item] | Item = (),
    caps: Iterable[Item] | Item = (),
    mass_construction: int | None = None,
) -> Result:
    """Generate blueprints for `rate` products/min (default 60).

    `inputs` expands direct ingredients, N production levels or all the way to
    raw resources. `imports` stops expansion at particular items; `supply`
    also stops it and sets maximum rates per minute. `budget` counts every
    building over all placements. For optimize='throughput', omit `rate` and
    provide at least one supply or budget constraint. `use` forces equipment
    and `caps` sets maximum speeds by kind, both within current research.
    """
    if optimize not in OBJECTIVES or station not in STATIONS:
        raise ValueError(f"invalid objective or station: {optimize!r}, {station!r}")
    if budget is not None and (type(budget) is not int or budget <= 0 or budget.bit_length() > 256):
        raise ValueError("building budget must be a positive integer of at most 256 bits")
    if isinstance(research, str):
        if research not in RESEARCH:
            raise ValueError(f"unknown research preset {research!r}")
        research = RESEARCH[research]
    if not isinstance(research, Research):
        raise ValueError("research must be a preset name or Research instance")
    if mass_construction is not None:
        if type(mass_construction) is not int or mass_construction not in MASS_LIMITS:
            raise ValueError("invalid mass construction level")
        research = replace(research, limit=MASS_LIMITS[mass_construction])

    equipment = _equipment(research, use, caps)
    if station == "auto":
        station = next((s for s in ("ils", "pls") if s in equipment), "none")
    if station != "none" and station not in equipment:
        raise ValueError(f"{station.upper()} is locked by research")
    belt = max(equipment["belt"], key=lambda m: m.speed)
    product = item_id(product)
    supplies = {i: _rate(v) for i, v in _by_id(supply).items()}
    kwargs = dict(inputs=inputs, imports=frozenset(_ids(imports) | supplies.keys()), recipes=_by_id(recipes))
    unit = plan(product, Fraction(1), research, **kwargs)
    for i in supplies:
        if i not in unit.imports:
            raise ValueError(f"{ITEMS[i]} is not an external input at this depth")
    cap = min((v / unit.imports[i] for i, v in supplies.items()), default=None)
    if optimize == "throughput":
        if rate is not None:
            raise ValueError("omit the target rate when optimizing throughput")
    else:
        rate = _rate(60 if rate is None else rate)
        for i, available in supplies.items():
            needed = unit.imports[i] * rate
            if needed > available:
                raise ValueError(f"need {needed}/min of {ITEMS[i]}; supply is {available}/min")

    groups = [_tiles(stage, equipment, belt, station, research.limit, optimize) for stage in unit.stages]
    if optimize == "throughput":
        rate = _max_rate(groups, budget, cap)
    runs = _choose(groups, rate, optimize, budget)
    actual = plan(product, rate, research, **kwargs)
    modules = []
    for stage, (tile, repeat) in zip(actual.stages, runs, strict=True):
        row = layout.row(stage.recipe, tile.machine, belt, tile.sorter, station, tile.count)
        outputs = stage.recipe.outputs
        icon = product if product in outputs else next(iter(outputs))
        modules.append(Module(stage, tile.machine, belt, tile.sorter, tile.count, repeat, row, icon))
    return Result(product, rate, research, station, optimize, actual, tuple(modules))
