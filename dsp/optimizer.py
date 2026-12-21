"""Compare exact production balances using physically placeable modules."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import TYPE_CHECKING

from . import layout
from .allocation import NO_FEEDS, Choice, Factory, Family, SprayFeeds, Tile
from .catalog import (
    AUX_MACHINES, ITEMS, MACHINES, MASS_LIMITS, RESEARCH, STATION_SLOTS, Machine, Recipe, Research, item_id,
)
from .chain import Plan, Stage
from .codec import encode
from .search import DEFAULT_SEARCH, DEFAULT_SEARCH_BUDGET, SearchInfo, SprayPolicy, unit_plans
from .upgrades import Upgrades
from .warpers import POLICIES as WARPERS

if TYPE_CHECKING:
    from .compactness import Compaction
    from .shared import Part
    from .station_flow import StationFlow

_EQUIPMENT = MACHINES | AUX_MACHINES
_REUSED = SprayFeeds(reused=1)
_BOX = SprayFeeds(boxes=1)
_DEDICATED = SprayFeeds(dedicated=1)
_EXPOSED = SprayFeeds(exposed=1)
Item = str | int
Rate = str | int | float | Fraction
DEFAULT_RESEARCH = "all"
OBJECTIVES = ("buildings", "footprint", "power", "throughput")
STATIONS = ("auto", "ils", "pls", "none")
STARTUPS = ("manual", "belt", "station")


def _stations(counts: Mapping[int, int]) -> int:
    return counts.get(2103, 0) + counts.get(2104, 0)


def _base_power(counts: Mapping[int, int]) -> int:
    return sum(_EQUIPMENT[i].kw * n for i, n in counts.items())


def _delivered(stage: Stage, delivery: str | None) -> Stage:
    if (stage.spray is None or delivery is None or delivery == stage.spray.delivery
            or not stage.spray.needs_supply(stage.recipe)):
        return stage
    return replace(stage, spray=replace(stage.spray, delivery=delivery))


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
    design: str  # row, spatial, shared, array or refinery
    parts: tuple[Part, ...] = ()
    lab_layers: tuple[int, ...] = ()  # height at each horizontal base; count includes every layer
    array_lines: int = 0  # separate production lines sharing one hub, per array stamp

    @property
    def stage(self) -> Stage:
        """The sole stage for ordinary rows; the terminal stage for shared layouts."""
        return self.stages[-1]

    @property
    def seed(self) -> int:
        """Recommended one-time stock per stamp: one returned batch per refinery."""
        loop = self.stage.feedback
        return loop.seed * self.count if loop else 0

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
    max_stations: int | None = None
    warpers: str = "none"
    compaction: tuple[Compaction, ...] = ()
    startup: str = "manual"
    auto_feeds: SprayFeeds | None = None  # only for automatic station-throughput delivery

    @property
    def seeds(self) -> Counter[int]:
        """Recommended initial stock across all stamps, separate from steady-state imports."""
        totals = Counter()
        for module in self.modules:
            if loop := module.stage.feedback:
                totals[loop.item] += module.seed * module.repeat
        return totals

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
    def stations(self) -> int:
        """All production and auxiliary stations across all stamp repetitions."""
        return _stations(self.counts)

    @property
    def station_flow(self) -> StationFlow:
        """Inspect physical station ports and scheduled product returns."""
        from .station_flow import summarize

        return summarize(self)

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
    research: Research
    objective: str
    info: SearchInfo
    max_lab_height: int
    max_stations: int | None
    warpers: str
    auto_sources: bool
    building_budget: int | None
    startup: str
    cache: dict[tuple, Family] = field(default_factory=dict)

    @property
    def limit(self) -> int | None:
        return self.research.limit

    @property
    def upgrades(self) -> Upgrades:
        return self.research.upgrades

    def _sorters(self, stage: Stage) -> list[Machine]:
        """Only prune when another sorter matches or beats every relevant rate."""
        available = self.equipment["sorter"]
        # The refinery's internal arm lifts cargo from its own discharge,
        # not the station. Ordinary open-lane dominance doesn't apply.
        if self.objective == "power" or stage.feedback:
            return available
        selected = {}
        u = self.upgrades
        for sorter in sorted(available, key=lambda s: s.speed, reverse=True):
            limits = [u.sorter_rate(sorter, r, self.station, d) for d in (True, False) for r in (1, 2, 3)]
            limits.extend(u.belt_rate(self.belt, sorter, self.station, d) for d in (True, False))
            if stage.spray and stage.spray.needs_supply(stage.recipe):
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

    def _sources(self, stages):
        # Delivery changes the physical bill and capacity, never the material
        # balance. Compare it inside the family, not as another mode graph.
        spray = next((s.spray for s in stages if s.spray and s.spray.needs_supply(s.recipe)), None)
        yield spray.delivery if spray else None
        if self.auto_sources and spray:
            yield "belt"
            if {86, 122} <= self.research.recipes:
                yield "box"

    def _auto_feeds(self, source: str | None, stations: int, regular: Recipe | None = None) -> SprayFeeds:
        if not self.auto_sources or self.objective != "throughput" or not source:
            return NO_FEEDS
        if source == "belt":
            return _EXPOSED
        if source == "box":
            return _BOX
        # Matching the station *kind* does not mean the spray fits on an
        # existing hub. Only standard rows can have two production hubs: they
        # split the cargo banks when the item types exceed one hub's storage.
        production_hubs = 1
        if regular and len(regular.inputs | regular.outputs) > STATION_SLOTS[self.station]:
            production_hubs = 2
        return _DEDICATED if stations > production_hubs else _REUSED

    def materialize(self, tile: Tile, terminal: Stage) -> layout.Row:
        if tile.fitted is not None:
            return tile.fitted
        args = terminal.recipe, tile.machine, self.belt, tile.sorter, self.station, tile.count
        if tile.shared is not None:
            row = tile.shared.row
        elif tile.array is not None:
            row = tile.array.row()
        elif tile.variant is not None:
            from . import spatial

            row = spatial.row(*args, tile.variant, spray=terminal.spray, upgrades=self.upgrades)
        else:
            row = layout.row(*args, spray=terminal.spray, upgrades=self.upgrades,
                             lab_layers=tile.lab_layers or None)
        if self.warpers != "none" and row.counts.get(2104) and not getattr(tile.array, "warpers_fitted", False):
            from .warpers import fit

            row = fit(row, self.warpers, self.belt, tile.sorter, self.research)
        return row

    def _check(self, tile: Tile, estimate: layout.Estimate, stages: tuple[Stage, ...]) -> Tile:
        if self.max_stations is not None and tile.stations > self.max_stations:
            raise ValueError(f"stamp needs {tile.stations} stations; station limit is {self.max_stations}")
        if self.limit is not None and tile.buildings > self.limit:
            raise ValueError(f"module exceeds the {self.limit}-building research limit")
        if self.warpers == "none" or not estimate.counts.get(2104) or getattr(tile.array, "warpers_fitted", False):
            return tile
        from .warpers import needs_fit, regular_belts

        items = set(stages[-1].outputs)
        for stage in stages:
            items.update(stage.inputs)
        for stage in stages[:-1]:
            items.difference_update(stage.outputs)
        spray = next((s.spray for s in stages if s.spray and s.spray.needs_supply(s.recipe)), None)
        # A free storage slot has no physical cost; only the selected layout
        # needs materializing in that case. External service must be priced.
        if not needs_fit(estimate, self.warpers, items, spray):
            return tile
        if tile.shared is None and tile.array is None:
            extra = regular_belts(estimate, self.warpers, items, spray, self.station)
            if extra is not None:
                if self.limit is not None and tile.buildings + extra > self.limit:
                    raise ValueError(f"warper delivery exceeds the {self.limit}-building research limit")
                return replace(tile, buildings=tile.buildings + extra) if extra else tile
        row = self.materialize(tile, stages[-1])
        if self.limit is not None and len(row.buildings) > self.limit:
            raise ValueError(f"warper delivery exceeds the {self.limit}-building research limit")
        return replace(tile, buildings=len(row.buildings), footprint=row.width * row.height,
                       power=tile.power + _base_power(row.counts) - _base_power(estimate.counts),
                       fitted=row if tile.shared is not None else None)

    def _single_tiles(self, stage: Stage, machine: Machine, sorter: Machine):
        multi = self.max_stations is not None and self.info.method == "joint"
        if stage.feedback:
            from . import refinery

            # A plain recipe row would export the gross discharge, without a
            # priority return or a way to prime it. Only real loops are valid.
            candidates = refinery.candidates(stage, machine, self.belt, sorter, self.station,
                                               upgrades=self.upgrades, startup=self.startup,
                                               warpers=self.warpers, limit=self.limit, multi=multi)
            for loop in candidates:
                yield loop.count, None, (), loop.estimate, loop
            return
        for count in range(1, layout.MAX_COUNT + 1):
            for variant, layers, row in self._estimates(stage, machine, sorter, count):
                yield count, variant, layers, row, None
        if multi:
            from . import arrays

            for array in arrays.candidates(stage.recipe, machine, self.belt, sorter, self.station,
                                           spray=stage.spray, upgrades=self.upgrades, limit=self.limit,
                                           max_lab_height=self.max_lab_height, warpers=self.warpers):
                yield array.count, None, array.lab_layers, array.estimate, array

    def _proposals(self, stage: Stage):
        recipe = stage.recipe
        if recipe.kind not in self.equipment:
            raise ValueError(f"{recipe.name}: no unlocked {recipe.kind} available")
        for source in self._sources((stage,)):
            trial = _delivered(stage, source)
            spray = trial.spray
            sorters = self._sorters(trial)
            for machine in self.equipment[recipe.kind]:
                for sorter in sorters:
                    for count, variant, layers, row, array in self._single_tiles(trial, machine, sorter):
                        power = _base_power(row.counts)
                        if spray:
                            power += machine.kw * row.counts[machine.id] * (spray.power_factor - 1)
                            power += self.upgrades.spray_power_extra(
                                row.counts, self.station, spray, sorter=sorter, output_coaters=row.output_coaters,
                            )
                        stations = _stations(row.counts)
                        regular = recipe if variant is None and array is None else None
                        tile = Tile(machine, sorter, count, row.capacity, sum(row.counts.values()),
                                    row.width * row.height, power, (recipe.id,), variant, lab_layers=layers,
                                    stations=stations, delivery=source, array=array,
                                    auto_feeds=self._auto_feeds(source, stations, regular))
                        if stage.feedback:
                            self.info.refineries += 1
                        elif array is not None:
                            self.info.arrays += 1
                        elif variant is None:
                            self.info.rows += 1
                        else:
                            self.info.spatial += 1
                        yield tile, row, trial

    def _price(self, tile, extra=0):
        return tile.price(self.objective, station_cap=self.max_stations is not None, extra=extra)

    def single(self, stage: Stage) -> Family:
        proposals = self._proposals(stage)
        # A fitted, no-slower stamp with the same resources and a better score
        # dominates at every repeat count. Forced warper feeds add >=3 belt
        # cells per ILS (plus a depot, distributor and arm for box); they can
        # never shrink the footprint or reduce power. Use these lower bounds
        # before expensive physical port fitting. Do not prune on estimates alone.
        prune = self.max_stations is not None or self.warpers in ("belt", "box")
        if prune:
            proposals = sorted(proposals, key=lambda p: (-p[0].capacity, self._price(p[0])))
        best = {}
        tiles = []
        problem = None
        for tile, row, trial in proposals:
            if prune:
                extra = 0
                if tile.array is None:
                    extra = {"belt": 3, "box": 6}.get(self.warpers, 0) * row.counts.get(2104, 0)
                spend = tile.buildings + extra if self.building_budget is not None else 0
                known = best.get((tile.stations, spend))
                if known is not None and known <= self._price(tile, extra):
                    continue
            try:
                tile = self._check(tile, row, (trial,))
            except ValueError as exc:
                problem = problem or str(exc)
                continue
            if prune:
                spend = tile.buildings if self.building_budget is not None else 0
                key = tile.stations, spend
                price = self._price(tile)
                if key in best and best[key] <= price:
                    continue
                best[key] = price
            tiles.append(tile)
        if not tiles:
            if stage.feedback and not problem:
                problem = f"no feasible feedback layout for {self.startup} startup within the selected limits"
            self.info.reject(ValueError(f"{stage.recipe.name}: {problem or 'no feasible row'}"))
        return Family(tiles)

    def merged(self, group: Plan) -> Family:
        from . import shared

        tiles = []
        for source in self._sources(group.stages):
            stages = tuple(_delivered(s, source) for s in group.stages)
            candidates = shared.candidates(replace(group, stages=stages), self.equipment, self.belt,
                                           self.station, objective=self.objective, upgrades=self.upgrades)
            for candidate in candidates:
                row = candidate.row
                part = candidate.stages[-1]
                stations = _stations(row.counts)
                tile = Tile(part.machine, part.sorter, part.count, row.capacity, len(row.buildings),
                            row.width * row.height, candidate.power_kw, group.recipe_ids,
                            shared=candidate, stations=stations, delivery=source,
                            auto_feeds=self._auto_feeds(source, stations))
                try:
                    tiles.append(self._check(tile, row, stages))
                except ValueError:
                    continue  # The constituent stages can still use separate stamps.
        self.info.shared += len(tiles)
        return Family(tiles)

    def factory(self, unit: Plan) -> Factory:
        if self.startup != "manual" and not any(stage.feedback for stage in unit.stages):
            raise ValueError("--startup requires a running feedback recipe selected with --recipe")
        if self.warpers not in ("none", "auto") and self.station != "ils":
            if not any(s.spray_rate and s.spray.delivery == "ils" for s in unit.stages):
                raise ValueError("explicit warper delivery requires an ILS")
        if self.max_stations is not None:
            # Even a fully merged factory needs a production hub per group.
            max_group = 1
            if self.info.method == "joint":
                from .shared import MAX_STAGES

                max_group = MAX_STAGES
            if len(unit.stages) > self.max_stations * max_group:
                raise ValueError("too many recipe stages for the station limit")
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
        if rate is None and budget is None and layouts.max_stations is None:
            raise ValueError("throughput is unbounded: a feasible plan consumes no capped inputs; add --budget")
        try:
            if requested is None and (budget is not None or layouts.max_stations is not None):
                rate = factory.max_rate(budget, cap, max_stations=layouts.max_stations)
            choice = factory.choose(rate, layouts.objective, budget, max_stations=layouts.max_stations)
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
    sources = {rid: t.delivery for t, _ in solution.runs for rid in t.recipe_ids}
    stages = tuple(replace(_delivered(s, sources[s.recipe.id]), cycles=s.cycles * rate) for s in unit.stages)
    actual = replace(unit, stages=stages,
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
        row = layouts.materialize(tile, stage)
        parts = tile.shared.stages if tile.shared is not None else ()
        design = ("refinery" if stage.feedback else "shared" if parts else "array" if tile.array is not None
                  else "spatial" if tile.variant is not None else "row")
        if (len(row.buildings) != tile.buildings or row.capacity != tile.capacity
                or row.width * row.height != tile.footprint or _stations(row.counts) != tile.stations):
            raise ValueError(f"{design} placement differs from its estimated cost or capacity")
        outputs = stage.outputs
        icon = product if product in outputs else next(iter(outputs))
        installed = sum(tile.lab_layers) if tile.lab_layers else tile.count
        lines = tile.array.arms if tile.array is not None else 0
        modules.append(Module(stages, tile.machine, layouts.belt, tile.sorter, installed, repeat, row, icon,
                              tile.power, design, parts, tile.lab_layers, lines))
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
    startup: str = "manual",
    optimize: str = "buildings",
    budget: int | None = None,
    max_stations: int | None = None,
    warpers: str = "none",
    use: Iterable[Item] | Item = (),
    caps: Iterable[Item] | Item = (),
    mass_construction: int | None = None,
    pile_sorter_level: int | None = None,
    station_stacking: int | None = None,
    vertical_construction: int | None = None,
    max_lab_height: int | None = None,
    proliferator: int = 0,
    spray_target: str = "both",
    spray_mode: str = "auto",
    spray_delivery: str = "auto",
    spray_recipes: Iterable[int] | int = (),
    self_spray: bool = False,
    search: str = DEFAULT_SEARCH,
    search_budget: int = DEFAULT_SEARCH_BUDGET,
    compact: bool | str = False,
) -> Result:
    """Generate blueprints for `rate` products/min (default 60).

    `inputs` expands direct ingredients, N production levels or all the way to
    raw resources. `imports` stops expansion at particular items; `supply`
    also stops it and sets maximum rates per minute. `budget` counts every
    building over all placements. `max_stations` counts all ILS and PLS,
    including auxiliary hubs. `warpers` selects auto, ils, belt, box or none
    for all ILS. For optimize='throughput', omit `rate` and provide a supply,
    station or building constraint. `use` forces equipment
    and `caps` sets maximum speeds by kind, both within current research.
    Pin a positive-return refinery recipe to opt into a feedback loop. Choose
    `startup='manual'`, 'belt' or 'station' for its one-time seed. Requested
    rates count only exported production, not the internal return flow.
    Research defaults to 'all', including Dark Fog equipment and all upgrades.
    Level overrides do not unlock equipment.
    `max_lab_height` may lower its lab cap (1 forces single-layer labs).

    `proliferator` 1–3 coats selected recipes' inputs and outputs by default.
    `spray_target` also accepts inputs, outputs, none and auto (optional inputs).
    `spray_mode` selects extra products, speedup or automatic effect selection.
    Painting outputs helps eligible consumers, not the machine producing them.
    Proliferator is supplied externally via `spray_delivery` even in raw plans.
    With a station cap, equal throughput favors automatic sources in this order:
    existing production hub, distributor box, dedicated hub, exposed belt.
    The default `search='joint'` compares ordinary rows, routed layouts and
    alternate recipe graphs. `search='rows'` uses only the standard or pinned
    graph and repeatable rows. `search_budget` limits graph/mode plans.
    `compact=True` folds winning arrays toward a square without reducing output;
    `compact='dense'` prioritizes less unused ground instead.
    """
    if type(compact) is not bool and compact != "dense":
        raise ValueError("compact must be a boolean or 'dense'")
    if optimize not in OBJECTIVES or station not in STATIONS:
        raise ValueError(f"invalid objective or station: {optimize!r}, {station!r}")
    if warpers not in WARPERS:
        raise ValueError(f"invalid warper delivery: {warpers!r}")
    if startup not in STARTUPS:
        raise ValueError(f"invalid startup mode: {startup!r}")
    for value, label in ((budget, "building budget"), (max_stations, "station limit")):
        if value is not None and (type(value) is not int or value <= 0 or value.bit_length() > 256):
            raise ValueError(f"{label} must be a positive integer of at most 256 bits")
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
    if max_stations is not None and station == "none":
        raise ValueError("a station limit requires ILS or PLS production, not belt-only output")
    if startup == "station" and station == "none":
        raise ValueError("station startup requires an ILS or PLS production station")
    if warpers == "box" and not {86, 122} <= research.recipes:
        raise ValueError("box warper delivery requires Depot Mk.I and Logistics Distributor research")
    belt = max(equipment["belt"], key=lambda m: m.speed)
    product = item_id(product)
    supplies = {i: _rate(v) for i, v in _by_id(supply).items()}
    if optimize == "throughput":
        if rate is not None:
            raise ValueError("omit the target rate when optimizing throughput")
        if budget is None and not supplies and max_stations is None:
            raise ValueError("throughput needs a station limit, building budget or at least one supply rate")
        requested = None
    else:
        requested = _rate(60 if rate is None else rate)

    policy = SprayPolicy.resolve(proliferator, spray_mode, spray_delivery, spray_recipes,
                                 self_spray, station, spray_target)
    info = SearchInfo(search, search_budget)
    plans = unit_plans(product, research, inputs, frozenset(_ids(imports)), supplies,
                       _by_id(recipes), policy, info)
    layouts = _Layouts(equipment, belt, station, research, optimize, info, max_lab_height,
                       max_stations, warpers, max_stations is not None and spray_delivery == "auto", budget, startup)
    rate, choice, unit = _select(plans, requested, supplies, budget, layouts)
    actual, modules = _build(product, rate, choice, unit, layouts)
    info.selected_modes = {s.recipe.id: s.spray for s in actual.stages if s.spray}
    if layouts.auto_sources and info.selected_modes:
        sources = {s.spray.delivery for s in actual.stages if s.spray_rate}
        if sources:
            policy = replace(policy, delivery=sources.pop() if len(sources) == 1 else "auto")
    result = Result(product, rate, research, station, optimize, actual, modules, policy, info,
                    max_lab_height, max_stations, warpers, startup=startup,
                    auto_feeds=choice.feeds if choice.feeds.total else None)
    if compact:
        from .compactness import refine

        result = refine(result, choice, budget, dense=compact == "dense")
    loops = [m for m in result.modules if m.stage.feedback]
    for module in loops:
        lines = module.array_lines
        if not lines or module.count % lines:
            raise ValueError("feedback layout requires equal, nonempty refinery banks")
        inlets = sum(port.startswith("startup belt input ") for port in module.row.ports)
        if inlets != (lines if startup == "belt" else 0):
            raise ValueError("feedback layout is missing a dedicated startup belt")
    if max_stations is not None or warpers != "none" or loops:
        flow = result.station_flow
        if max_stations is not None and (flow.stations > max_stations or flow.returned != rate
                                         or flow.stations != choice.stations):
            raise ValueError("station connections cannot sustain the selected product rate within the cap")
        if loops and station != "none" and flow.returned != rate:
            raise ValueError("station returns cannot sustain net production after priority recycling")
        if loops:
            starters = sum(m.array_lines * m.repeat for m in loops) if startup == "station" else 0
            if flow.startup_ports != starters:
                raise ValueError("each station-seeded loop needs one dedicated supply-slot outlet")
        if warpers != "none":
            for hub in flow.hubs:
                if hub.kind == "ils" and (hub.warpers == "none" or warpers not in ("auto", hub.warpers)):
                    raise ValueError("a placed ILS is missing the requested warper service")
    return result
