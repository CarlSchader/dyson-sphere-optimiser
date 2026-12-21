"""Compare exact production balances using physically placeable modules."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import TYPE_CHECKING

from . import layout
from .allocation import Choice, Factory, Family, Tile
from .catalog import AUX_MACHINES, ITEMS, MACHINES, MASS_LIMITS, RESEARCH, Machine, Research, item_id
from .chain import Plan, Stage
from .codec import encode
from .search import DEFAULT_SEARCH, DEFAULT_SEARCH_BUDGET, SearchInfo, SprayPolicy, unit_plans
from .upgrades import Upgrades

if TYPE_CHECKING:
    from .shared import Part

_EQUIPMENT = MACHINES | AUX_MACHINES
Item = str | int
Rate = str | int | float | Fraction
DEFAULT_RESEARCH = "all"
OBJECTIVES = ("buildings", "footprint", "power", "throughput")
STATIONS = ("auto", "ils", "pls", "none")


@dataclass(frozen=True)
class Module:
    """One blueprint to stamp `repeat` times. Stage rates include all repetitions.

    For a shared module, `parts` describes the equipment per stamp in `stages`
    order. Its row capacity is terminal products/min instead of cycles/min.
    """

    stages: tuple[Stage, ...]
    machine: Machine
    belt: Machine
    sorter: Machine
    count: int
    repeat: int
    row: layout.Row
    icon: int
    power_kw: int | Fraction  # per stamp
    design: str  # row, spatial or shared
    parts: tuple[Part, ...] = ()
    lab_layers: tuple[int, ...] = ()  # height at each horizontal base; count includes every layer

    @property
    def stage(self) -> Stage:
        """The sole stage for ordinary rows; the terminal stage for shared layouts."""
        return self.stages[-1]

    @property
    def blueprint(self) -> str:
        name = f"{ITEMS[self.icon]} factory" if self.parts else f"{self.stage.recipe.name} x{self.count}"
        return encode(self.row.buildings, name, self.icon)


@dataclass(frozen=True)
class Result:
    product: int
    rate: Fraction
    research: Research
    station: str
    optimize: str
    plan: Plan
    modules: tuple[Module, ...]
    policy: SprayPolicy
    search: SearchInfo
    max_lab_height: int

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
    def power_kw(self) -> int | Fraction:
        return sum(m.power_kw * m.repeat for m in self.modules)

    @property
    def spray_rate(self) -> Fraction:
        return sum((s.spray_rate for s in self.plan.stages), Fraction(0))

    def combined_blueprint(self) -> str:
        """Pack a small station-connected factory in one paste, or raise ValueError."""
        from .packing import pack

        buildings = pack(self.modules, self.research.limit)
        return encode(buildings, ITEMS[self.product], self.product)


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


def resolve_research(research: str | Research, *, mass_construction: int | None = None,
                     pile_sorter_level: int | None = None, station_stacking: int | None = None,
                     vertical_construction: int | None = None) -> Research:
    """Resolve a preset or profile and apply explicit level overrides last."""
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
    return research.with_upgrades(pile_sorter=pile_sorter_level, station_stacking=station_stacking,
                                  vertical_construction=vertical_construction)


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


@dataclass
class _Layouts:
    """Cache physical candidates across graph/mode choices within one request."""

    equipment: dict[str, list[Machine]]
    belt: Machine
    station: str
    limit: int | None
    objective: str
    info: SearchInfo
    upgrades: Upgrades
    max_lab_height: int
    cache: dict[tuple, Family] = field(default_factory=dict)

    def _sorters(self, stage: Stage) -> list[Machine]:
        """Only prune when another sorter matches or beats every relevant rate."""
        available = self.equipment["sorter"]
        if self.objective == "power":
            return available
        selected = {}
        u = self.upgrades
        for sorter in sorted(available, key=lambda s: s.speed, reverse=True):
            limits = [u.sorter_rate(sorter, r, self.station, d) for d in (True, False) for r in (1, 2, 3)]
            limits.extend(u.belt_rate(self.belt, sorter, self.station, d) for d in (True, False))
            if stage.spray:
                stack = u.spray_stack(sorter, stage.spray.delivery)
                limits.extend((stack, u.return_rate(sorter, 1, stack)))
            if not any(all(a >= b for a, b in zip(other, limits)) for other in selected.values()):
                selected[sorter] = limits
        return list(selected)

    def _estimates(self, stage, machine, sorter, count):
        args = stage.recipe, machine, self.belt, sorter, self.station, count
        kwargs = dict(spray=stage.spray, upgrades=self.upgrades)
        if stage.recipe.kind == "lab":
            for layers, estimate in layout.lab_options(*args, **kwargs, max_lab_height=self.max_lab_height):
                yield None, layers, estimate
            return
        yield None, (), layout.estimate(*args, **kwargs)
        if self.info.method == "joint":
            from . import spatial

            if count <= spatial.MAX_COUNT:
                for variant, estimate in enumerate(spatial.candidates(*args, **kwargs)):
                    yield variant, (), estimate

    def single(self, stage: Stage) -> Family:
        recipe, spray = stage.recipe, stage.spray
        if recipe.kind not in self.equipment:
            raise ValueError(f"{recipe.name}: no unlocked {recipe.kind} available")
        sorters = self._sorters(stage)
        tiles = []
        problem = None
        for machine in self.equipment[recipe.kind]:
            for sorter in sorters:
                for count in range(1, layout.MAX_COUNT + 1):
                    for variant, layers, row in self._estimates(stage, machine, sorter, count):
                        size = sum(row.counts.values())
                        if self.limit is not None and size > self.limit:
                            problem = f"module exceeds the {self.limit}-building research limit"
                            continue
                        power = sum(_EQUIPMENT[i].kw * n for i, n in row.counts.items())
                        if spray:
                            power += machine.kw * row.counts[machine.id] * (spray.power_factor - 1)
                            power += self.upgrades.spray_power_extra(row.counts, self.station, spray, sorter=sorter)
                        tiles.append(Tile(machine, sorter, count, row.capacity, size, row.width * row.height,
                                          power, (recipe.id,), variant, lab_layers=layers))
                        if variant is None:
                            self.info.rows += 1
                        else:
                            self.info.spatial += 1
        if not tiles:
            self.info.reject(ValueError(f"{recipe.name}: {problem or 'no feasible row'}"))
        return Family(tiles)

    def merged(self, group: Plan) -> Family:
        from . import shared

        tiles = []
        for candidate in shared.candidates(group, self.equipment, self.belt, self.station,
                                           objective=self.objective, upgrades=self.upgrades):
            row = candidate.row
            size = sum(row.counts.values())
            if self.limit is None or size <= self.limit:
                part = candidate.stages[-1]
                tiles.append(Tile(part.machine, part.sorter, part.count, row.capacity, size,
                                  row.width * row.height, candidate.power_kw, group.recipe_ids,
                                  shared=candidate))
        self.info.shared += len(tiles)
        return Family(tiles)

    def factory(self, unit: Plan) -> Factory:
        groups = []
        for i, stage in enumerate(unit.stages):
            key = stage.recipe.id, stage.spray
            if key not in self.cache:
                self.cache[key] = self.single(stage)
            if self.cache[key].tiles:
                groups.append(((i,), stage.cycles, self.cache[key]))
        if self.info.method == "joint" and len(unit.stages) > 1:
            from . import shared

            for indices, demand, group in shared.subplans(unit):
                key = tuple((s.recipe.id, s.spray, s.cycles) for s in group.stages)
                if key not in self.cache:
                    self.cache[key] = self.merged(group)
                if self.cache[key].tiles:
                    groups.append((indices, demand, self.cache[key]))
        return Factory(unit, groups)


def _select(plans: Iterable[Plan], requested: Fraction | None, supplies: dict[int, Fraction],
            budget: int | None, layouts: _Layouts) -> tuple[Fraction, Choice, Plan]:
    info = layouts.info
    seen_inputs = set()
    best = None
    for unit in plans:
        seen_inputs.update(unit.imports)
        cap = min((supplies[i] / needed for i, needed in unit.imports.items() if i in supplies), default=None)
        if requested is not None and cap is not None and requested > cap:
            i = next(i for i, n in unit.imports.items() if i in supplies and requested * n > supplies[i])
            info.reject(ValueError(f"need {unit.imports[i] * requested}/min of {ITEMS[i]}; "
                                   f"supply is {supplies[i]}/min"))
            continue
        try:
            factory = layouts.factory(unit)
        except ValueError as exc:
            info.reject(exc)
            continue
        # Only a physically realizable plan bypassing every cap is unbounded.
        rate = requested if requested is not None else cap
        if rate is None and budget is None:
            raise ValueError("throughput is unbounded: a feasible plan consumes no capped inputs; add --budget")
        try:
            if requested is None and budget is not None:
                rate = factory.max_rate(budget, cap)
            choice = factory.choose(rate, layouts.objective, budget)
        except ValueError as exc:
            info.reject(exc)
            continue
        info.feasible += 1
        if best is None or (-rate, choice) < (-best[0], best[1]):
            best = rate, choice, unit
            info.selected_modes = {s.recipe.id: s.spray for s in unit.stages if s.spray}

    if best is None:
        reason = info.first_failure or "no feasible factory found"
        if info.truncated:
            raise ValueError(f"no solution found within search budget {info.budget}; first rejection: {reason}")
        raise ValueError(reason)
    unused = supplies.keys() - seen_inputs
    if unused and not info.truncated:
        raise ValueError(f"{ITEMS[min(unused)]} is not an external input at this depth")
    info.unobserved_caps = tuple(sorted(unused))
    return best


def _build(product: int, rate: Fraction, solution: Choice, unit: Plan, layouts: _Layouts):
    # All stage and external rates scale linearly with the final product.
    actual = replace(unit, stages=tuple(replace(s, cycles=s.cycles * rate) for s in unit.stages),
                     imports={i: n * rate for i, n in unit.imports.items()},
                     surplus={i: n * rate for i, n in unit.surplus.items()})
    by_id = {s.recipe.id: s for s in actual.stages}
    order = {rid: i for i, rid in enumerate(by_id)}
    modules = []
    # A group may merge nonconsecutive stages. Only its terminal exports, so
    # ordering by terminal keeps every external supplier ahead of its consumer.
    for tile, repeat in sorted(solution.runs, key=lambda run: order[run[0].recipe_ids[-1]]):
        stages = tuple(by_id[rid] for rid in tile.recipe_ids)
        stage = stages[-1]
        args = stage.recipe, tile.machine, layouts.belt, tile.sorter, layouts.station, tile.count
        parts = ()
        if tile.shared is not None:
            row, design, parts = tile.shared.row, "shared", tile.shared.stages
        elif tile.variant is not None:
            from . import spatial

            row = spatial.row(*args, tile.variant, spray=stage.spray, upgrades=layouts.upgrades)
            design = "spatial"
        else:
            row = layout.row(*args, spray=stage.spray, upgrades=layouts.upgrades,
                             lab_layers=tile.lab_layers or None)
            design = "row"
        if len(row.buildings) != tile.buildings or row.capacity != tile.capacity:
            raise ValueError(f"{design} placement differs from its estimated cost or capacity")
        outputs = stage.recipe.outputs
        icon = product if product in outputs else next(iter(outputs))
        installed = sum(tile.lab_layers) if tile.lab_layers else tile.count
        modules.append(Module(stages, tile.machine, layouts.belt, tile.sorter, installed, repeat, row, icon,
                              tile.power, design, parts, tile.lab_layers))
    return actual, tuple(modules)


def generate(
    product: Item,
    rate: Rate | None = None,
    *,
    research: str | Research = DEFAULT_RESEARCH,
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
    pile_sorter_level: int | None = None,
    station_stacking: int | None = None,
    vertical_construction: int | None = None,
    max_lab_height: int | None = None,
    proliferator: int = 0,
    spray_mode: str = "auto",
    spray_delivery: str = "auto",
    spray_recipes: Iterable[int] | int = (),
    self_spray: bool = False,
    search: str = DEFAULT_SEARCH,
    search_budget: int = DEFAULT_SEARCH_BUDGET,
) -> Result:
    """Generate blueprints for `rate` products/min (default 60).

    `inputs` expands direct ingredients, N production levels or all the way to
    raw resources. `imports` stops expansion at particular items; `supply`
    also stops it and sets maximum rates per minute. `budget` counts every
    building over all placements. For optimize='throughput', omit `rate` and
    provide at least one supply or budget constraint. `use` forces equipment
    and `caps` sets maximum speeds by kind, both within current research.
    Research defaults to 'all', including Dark Fog equipment and all upgrades.
    Level overrides do not unlock equipment.
    `max_lab_height` may lower its lab cap (1 forces single-layer labs).

    `proliferator` 1–3 allows spraying all recipes or the selected recipe IDs.
    `spray_mode` is extra, speed or auto (including no spray per stage).
    Proliferator is supplied externally via `spray_delivery` even in raw plans.
    The default `search='joint'` compares ordinary rows, routed layouts and
    alternate recipe graphs. `search='rows'` uses only the standard or pinned
    graph and repeatable rows. `search_budget` limits graph/mode plans.
    """
    if optimize not in OBJECTIVES or station not in STATIONS:
        raise ValueError(f"invalid objective or station: {optimize!r}, {station!r}")
    if budget is not None and (type(budget) is not int or budget <= 0 or budget.bit_length() > 256):
        raise ValueError("building budget must be a positive integer of at most 256 bits")
    research = resolve_research(research, mass_construction=mass_construction,
                                pile_sorter_level=pile_sorter_level, station_stacking=station_stacking,
                                vertical_construction=vertical_construction)
    height_limit = research.upgrades.lab_cap
    if max_lab_height is None:
        max_lab_height = height_limit
    if type(max_lab_height) is not int or not 1 <= max_lab_height <= height_limit:
        raise ValueError(f"maximum lab height must be between 1 and {height_limit}")

    equipment = _equipment(research, use, caps)
    if station == "auto":
        station = next((s for s in ("ils", "pls") if s in equipment), "none")
    if station != "none" and station not in equipment:
        raise ValueError(f"{station.upper()} is locked by research")
    belt = max(equipment["belt"], key=lambda m: m.speed)
    product = item_id(product)
    supplies = {i: _rate(v) for i, v in _by_id(supply).items()}
    if optimize == "throughput":
        if rate is not None:
            raise ValueError("omit the target rate when optimizing throughput")
        if budget is None and not supplies:
            raise ValueError("throughput needs a building budget or at least one supply rate")
        requested = None
    else:
        requested = _rate(60 if rate is None else rate)

    policy = SprayPolicy.resolve(proliferator, spray_mode, spray_delivery, spray_recipes, self_spray, station)
    info = SearchInfo(search, search_budget)
    plans = unit_plans(product, research, inputs, frozenset(_ids(imports)), supplies,
                       _by_id(recipes), policy, info)
    layouts = _Layouts(equipment, belt, station, research.limit, optimize, info,
                       research.upgrades, max_lab_height)
    rate, choice, unit = _select(plans, requested, supplies, budget, layouts)
    actual, modules = _build(product, rate, choice, unit, layouts)
    return Result(product, rate, research, station, optimize, actual, modules, policy, info, max_lab_height)
