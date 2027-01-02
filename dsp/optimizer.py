"""Compare exact production balances using physically placeable modules."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import TYPE_CHECKING

from . import charging, layout, planet, sail
from .allocation import NO_FEEDS, Choice, Factory, Family, SprayFeeds, Tile
from .catalog import (
    AUX_MACHINES, ITEMS, MACHINES, MASS_LIMITS, RESEARCH, STATION_SLOTS, Machine, Recipe, Research, item_id,
)
from .chain import Plan, Stage
from .codec import bounds, encode
from .fractionation import DEUTERIUM, FRACTIONATOR, LOOP_MODES, Fractionation
from .proliferation import Spray, validate_spray
from .search import (
    DEFAULT_SEARCH, DEFAULT_SEARCH_BUDGET, DEFAULT_SPRAY_MODE, SearchInfo, SprayPolicy, unit_plans,
)
from .upgrades import Upgrades
from .warpers import POLICIES as WARPERS

if TYPE_CHECKING:
    from .compactness import Compaction
    from .photons import Photons
    from .pizza import Placement
    from .planet import Polar
    from .polar import PolarRing
    from .sail import Sail
    from .sail_polar import Ring
    from .science import Science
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
STATIONS = ("auto", "ils", "pls", "box", "none")
INTERMEDIATES = ('auto', 'belt', 'box', 'native')
STARTUPS = ("manual", "belt", "station")


def _stations(counts: Mapping[int, int]) -> int:
    return counts.get(2103, 0) + counts.get(2104, 0)


def _rank_warpers(station: str, objective: str, warpers: str, sector: planet.Pizza | None,
                  polar: planet.Polar | None = None) -> bool:
    return sector is None and polar is None and station == "ils" and objective == "throughput" and warpers == "auto"


def _base_power(counts: Mapping[int, int]) -> int:
    return sum(_EQUIPMENT[i].kw * n for i, n in counts.items() if i in _EQUIPMENT)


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
    design: str  # row, spatial, shared, belt, linked-box, array, refinery, charger, discharger, balanced or fractionator
    parts: tuple[Part, ...] = ()
    lab_layers: tuple[int, ...] = ()  # height at each horizontal base; count includes every layer
    array_lines: int = 0  # separate production lines sharing the stamp's production hub(s)
    segments: int | None = 200  # None means placement-only within a multi-area slice
    original_row: layout.Row | None = field(default=None, repr=False, compare=False)
    # A tall collider fold is certified at this encoded cursor, not at any
    # shelf offset. Keep the pristine geometry in original_row as usual.
    fold_center: planet.Latitude | None = field(default=None, repr=False, compare=False, kw_only=True)
    fractionation: Fractionation | None = field(default=None, kw_only=True)
    belt_items: tuple[int, ...] = field(default=(), kw_only=True)  # material pools connected within this stamp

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
        if self.segments is None:
            raise ValueError("multi-area pizza and polar modules require the full paste; use result.combined_blueprint()")
        name = f"{ITEMS[self.icon]} factory" if self.parts else f"{self.stage.recipe.name} x{self.count}"
        if self.design == 'balanced':
            name = f'Balanced Energy Exchangers x{self.count // 2} pairs'
        return encode(self.row.buildings, name, self.icon, segments=self.segments)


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
    latitude: planet.Latitude | None = None
    pizza: planet.Pizza | None = None
    placements: tuple[Placement | PolarRing | Ring, ...] = ()
    science: Science | None = None
    photons: Photons | None = None
    polar: Polar | None = None
    sail: Sail | None = None
    icarus_delivery: bool = field(default=True, kw_only=True)
    intermediates: str = field(default='auto', kw_only=True)

    @property
    def hemisphere_rate(self) -> Fraction | None:
        """Total if the selected slice is repeated around its hemisphere."""
        return self.rate * self.pizza.slices if self.pizza else None

    @property
    def planet_rate(self) -> Fraction | None:
        """Projection assuming equal production from the opposite hemisphere."""
        return self.rate * (2 * self.pizza.slices) if self.pizza else None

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
    def rank_warpers(self) -> bool:
        """Whether automatic tank inlets contribute to the throughput tie-break."""
        return _rank_warpers(self.station, self.optimize, self.warpers, self.pizza, self.polar)

    @property
    def station_flow(self) -> StationFlow:
        """Inspect physical station ports and scheduled product returns."""
        from .station_flow import summarize

        return summarize(self)

    @property
    def footprint(self) -> int:
        if self.pizza is not None:
            # The allocator scores nominal repeat rectangles. Occupied
            # envelopes and rotations in the actual slice can differ.
            return sum(p.tile.footprint for p in self.placements)
        return sum(m.repeat * m.row.width * m.row.height for m in self.modules)

    @property
    def power_kw(self) -> int | Fraction:
        return sum(m.power_kw * m.repeat for m in self.modules)

    @property
    def charging_mw(self) -> Fraction:
        """Average grid surplus stored in Accumulators at the planned rate."""
        return self.plan.charging_mw

    @property
    def discharge_mw(self) -> Fraction:
        """Power supplied at the planned cell rate before auxiliary loads."""
        return self.plan.discharge_mw

    @property
    def discharge_capacity_mw(self) -> Fraction:
        """Installed sustained discharge ceiling, including transport limits."""
        return sum((m.row.capacity * m.repeat * charging.MW_PER_CELL_MIN for m in self.modules
                    if m.design in ('discharger', 'balanced')), Fraction(0))

    @property
    def exchanger_mode(self) -> str | None:
        if self.discharge_mw:
            return 'balanced' if self.modules[0].design == 'balanced' else 'discharge'
        return 'charge' if self.charging_mw else None

    @property
    def spray_rate(self) -> Fraction:
        return sum((s.spray_rate for s in self.plan.stages), Fraction(0))

    def _original_modules(self) -> tuple[Module, ...]:
        # Refit the entire packed selection at once; never scale an already
        # latitude-adjusted module a second time or reuse its standalone Y.
        return tuple(replace(m, row=m.original_row) if m.original_row else m for m in self.modules)

    def _packed_buildings(self):
        from .packing import MAX_HEIGHT, MAX_WIDTH, pack

        if self.station == 'none' and len(self.modules) == 1:
            m, = self.modules
            if m.design in ('belt', 'linked-box', 'discharger', 'balanced') and m.repeat == 1:
                # A routed chain already has one set of labeled outside
                # connections. Don't repack it or project its sockets twice.
                return m.row.buildings
        if any(m.fold_center is not None for m in self.modules):
            from .compact_arrays import COLLIDER_MAX_HEIGHT

            # A single verified stamp needs neither shelf padding nor a
            # second projection. Never extend the general packer's bounds
            # or translate this geometry into a row it was not checked at.
            if self.pizza is not None or len(self.modules) != 1 or self.modules[0].repeat != 1:
                raise ValueError("a tall collider stamp cannot share a packed blueprint; use separate blueprints")
            m, = self.modules
            row = m.row
            center = self.latitude or planet.latitude(0)
            if (m.design != "array" or m.machine.kind != "collider" or m.original_row is None
                    or m.fold_center is None or m.fold_center.row != center.row
                    or m.fold_center.segments != m.segments or m.segments != center.segments
                    or not 0 < row.width <= MAX_WIDTH or not MAX_HEIGHT < row.height <= COLLIDER_MAX_HEIGHT
                    or not _stations(row.counts) or row.counts != m.original_row.counts):
                raise ValueError("tall collider stamp was not fitted at this latitude and size")
            if self.research.limit is not None and len(row.buildings) > self.research.limit:
                raise ValueError(f"combined blueprint exceeds Mass Construction limit of {self.research.limit}")
            return row.buildings

        preference = self.compaction[0].preference if self.compaction else None
        if not preference and self.optimize == 'footprint':
            preference = 'dense'
        buildings = pack(self._original_modules(), self.research.limit,
                         preference=preference, latitude=self.latitude)
        if self.sail and self.latitude is None:
            _, south, _, height = bounds(buildings)
            sail.check_clearance([(buildings, -south - height // 2, planet.EQUATOR_CELLS)])
        if self.latitude is not None:
            from .lat_layout import fit_centered

            _, _, width, height = bounds(buildings)
            raw = layout.Row(width, height, self.rate, dict(self.counts), buildings, ())
            try:
                fitted = fit_centered(raw, self.latitude)
            except ValueError as exc:
                raise ValueError(f"combined factory does not fit this latitude: {exc}; "
                                 "omit --combine to use separate stamps") from None
            return fitted.buildings
        return buildings

    def combined_blueprint(self) -> str:
        """Pack one factory, or export a multi-area pizza or polar blueprint."""
        return self._combined_export()[0]

    def _combined_export(self):
        """Return the wire and its single-area records so the CLI only packs once."""
        label = (self.modules[0].stage.recipe.name
                 if self.science or self.photons or self.sail or self.discharge_mw else ITEMS[self.product])
        if self.exchanger_mode == 'balanced':
            label = 'Balanced Energy Exchangers'
        if self.pizza is not None:
            from .codec import encode_slice

            stamps = [(p.band, p.x, p.y, p.row.buildings) for p in self.placements]
            title = f"{label} 1/{self.pizza.slices} {self.pizza.hemisphere}"
            return encode_slice(self.pizza, stamps, title, self.product), None
        if self.polar is not None:
            from .codec import encode_polar

            stamps = [(p.band, p.x, p.y, p.row.buildings) for p in self.placements]
            title = f"{label} {self.polar.hemisphere} polar"
            return encode_polar(self.polar, stamps, title, self.product), None
        segments = self.latitude.segments if self.latitude else 200
        buildings = self._packed_buildings()
        return encode(buildings, label, self.product, segments=segments), buildings


def _finish_boxes(result: Result, icarus_delivery: bool) -> Result:
    """Apply the inventory opt-out to the winning records only, after folding.

    This setting changes neither routing nor cost. The generated rows belong
    to this request; repeated slice placements can share the same fitted row.
    Combined latitude exports re-fit original_row, so cover that copy too.
    """
    if icarus_delivery:
        return result
    rows = {id(r): r for m in result.modules for r in (m.row, m.original_row) if r is not None}
    for placement in result.placements:
        row = placement.row
        rows[id(row)] = row
    for row in rows.values():
        if row.counts.get(2107):
            for b in row.buildings:
                if b.item == 2107:
                    b.params = (0, *b.params[1:])  # Player off; preserve the distributor network.
    return replace(result, icarus_delivery=False)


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
    if research.limit == 0:
        raise ValueError("Blueprints are locked: research Mass Construction I or override with --mass-construction")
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


def _resolve_station(station, research, equipment, *, spray_delivery, warpers, max_stations):
    if station == "auto":
        return next((s for s in ("ils", "pls") if s in equipment), "none")
    if station == "box":
        if not {86, 122} <= research.recipes:
            raise ValueError("--station box requires Depot Mk.I and Logistics Distributor research")
        if max_stations is not None:
            raise ValueError("--station box uses no logistics stations; use --budget instead of --max-stations")
        if warpers not in ("auto", "none"):
            raise ValueError("warper delivery requires an ILS, not --station box")
        if spray_delivery not in ("auto", "box", "belt"):
            raise ValueError("--station box supports proliferator delivery by box or belt")
    elif station != "none" and station not in equipment:
        raise ValueError(f"{station.upper()} is locked by research")
    return station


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
    auto_warpers: bool
    building_budget: int | None
    startup: str
    latitude: planet.Latitude | None
    sector: planet.Pizza | None
    lenses: str | None = None
    sail_orbit: int | str | None = None
    fractionator_loop: str = "auto"
    balance_exchange: bool = False
    intermediates: str = 'native'
    product: int | None = None
    balanced: bool = False
    pizza_cache: object | None = None
    cache: dict[tuple, Family] = field(default_factory=dict)

    @property
    def limit(self) -> int | None:
        return self.research.limit

    @property
    def upgrades(self) -> Upgrades:
        return self.research.upgrades

    def _can_split_boxes(self, sorter: Machine) -> bool:
        # Pile Sorters retain their stacking advantage on both depot arms.
        return self.station == 'box' and sorter.id != 2014 and 87 in self.research.recipes

    def _sorters(self, stage: Stage) -> list[Machine]:
        """Only prune when another sorter matches or beats every relevant rate."""
        available = self.equipment["sorter"]
        if stage.recipe.kind == "ejector":
            # Even a Mk.I at one grid exceeds 40 sails/min per launcher.
            return [min(available, key=lambda s: s.kw)]
        if (stage.recipe.kind == "receiver" and self.lenses == "none"
                and (stage.spray is None or (stage.spray.delivery != "box" and not stage.spray.self_spray))):
            return available[:1]
        # The refinery's internal arm lifts cargo from its own discharge,
        # not the station. Ordinary open-lane dominance doesn't apply.
        if self.objective == "power" or stage.feedback:
            return available
        selected = {}
        u = self.upgrades
        for sorter in sorted(available, key=lambda s: s.speed, reverse=True):
            limits = [u.sorter_rate(sorter, r, self.station, d) for d in (True, False) for r in (1, 2, 3)]
            # A slower machine arm may still win if the splitter feeds the
            # full unstacked belt faster than an early Pile Sorter can.
            limits.extend(self.belt.speed if self._can_split_boxes(sorter) else
                          u.belt_rate(self.belt, sorter, self.station, d) for d in (True, False))
            if stage.spray and stage.spray.needs_supply(stage.recipe):
                stack = u.spray_stack(sorter, stage.spray.delivery)
                limits.extend((stack, u.return_rate(sorter, 1, stack)))
            if not any(all(a >= b for a, b in zip(other, limits)) for other in selected.values()):
                selected[sorter] = limits
        return list(selected)

    def _estimates(self, stage, machine, sorter, count):
        args = stage.recipe, machine, self.belt, sorter, self.station, count
        kwargs = dict(spray=stage.spray, upgrades=self.upgrades)
        if stage.recipe.kind == "receiver":
            from . import photons

            pitches = (8, 9, 10) if self.latitude is not None or self.sector is not None else (8,)
            for pitch in pitches:
                yield pitch, (), photons.row_estimate(
                    stage.recipe, self.belt, sorter, self.station, count,
                    lenses=self.lenses, spray=stage.spray, upgrades=self.upgrades, pitch=pitch,
                )
            return
        connections = (False, True) if self._can_split_boxes(sorter) else (False,)
        if stage.recipe.kind == "lab":
            from . import science

            options = science.row_options if stage.recipe.id == 0 else layout.lab_options
            for split in connections:
                for layers, estimate in options(*args, **kwargs, max_lab_height=self.max_lab_height,
                                                splitter_boxes=split):
                    yield None, layers, estimate
            return
        for split in connections:
            yield None, (), layout.estimate(*args, **kwargs, splitter_boxes=split)
        if self.info.method == "joint" and self.station != "box":
            from . import spatial

            if count <= spatial.MAX_COUNT:
                for variant, estimate in enumerate(spatial.candidates(*args, **kwargs)):
                    yield variant, (), estimate

    def _joint_services(self, stages):
        """Without a station cap, only expand auto spray if it can displace warpers."""
        if not self.auto_warpers or not self.auto_sources or self.max_stations is not None:
            return False
        cargo, spray = self._cargo(stages)
        return spray is not None and len((cargo | {spray.item}) - {1210}) >= STATION_SLOTS["ils"]

    def _sources(self, stages):
        # Delivery changes the physical bill and capacity, never the material
        # balance. Compare it inside the family, not as another mode graph.
        spray = next((s.spray for s in stages if s.spray and s.spray.needs_supply(s.recipe)), None)
        yield spray.delivery if spray else None
        if self.auto_sources and spray:
            if self.sector is None:
                if self.max_stations is not None:
                    yield "belt"
                elif not self._joint_services(stages):
                    return
            if {86, 122} <= self.research.recipes:
                yield "box"

    def _auto_feeds(self, source: str | None, stations: int, recipe: Recipe | None = None) -> SprayFeeds:
        if not self.auto_sources or self.objective != "throughput" or not source:
            return NO_FEEDS
        if source == "belt":
            return _EXPOSED
        if source == "box":
            return _BOX
        # Matching the station *kind* does not mean the spray fits on an
        # existing hub. Both the short end-unloading row and the parallel
        # Universe Matrix banks need a second hub for *production*, not spray.
        production_hubs = 1
        if recipe and len(recipe.inputs | recipe.outputs) > STATION_SLOTS[self.station]:
            production_hubs = 2
        return _DEDICATED if stations > production_hubs else _REUSED

    def materialize(self, tile: Tile, terminal: Stage) -> layout.Row:
        if tile.fitted is not None:
            return tile.fitted
        terminal = _delivered(terminal, tile.delivery)
        args = terminal.recipe, tile.machine, self.belt, tile.sorter, self.station, tile.count
        if tile.shared is not None:
            row = tile.shared.row
        elif tile.array is not None:
            row = tile.array.row()
        elif terminal.recipe.kind == "receiver":
            from . import photons

            row = photons.row(
                terminal.recipe, self.belt, tile.sorter, self.station, tile.count,
                lenses=self.lenses, spray=terminal.spray, upgrades=self.upgrades,
                pitch=tile.variant or 8,
            )
        elif tile.variant is not None:
            from . import spatial

            row = spatial.row(*args, tile.variant, spray=terminal.spray, upgrades=self.upgrades)
        elif terminal.recipe.id == 0 and terminal.recipe.kind == 'lab':
            from . import science

            row = science.row(*args, spray=terminal.spray, upgrades=self.upgrades,
                              lab_layers=tile.lab_layers or None, splitter_boxes=tile.splitter_boxes)
        else:
            row = layout.row(*args, spray=terminal.spray, upgrades=self.upgrades,
                             lab_layers=tile.lab_layers or None, splitter_boxes=tile.splitter_boxes)
        if self.warpers != "none" and row.counts.get(2104) and not getattr(tile.array, "warpers_fitted", False):
            from .warpers import fit

            serviced = fit(row, self.warpers, self.belt, tile.sorter, self.research,
                           box_fallback=tile.box_fallback)
            if self.sector and self.warpers == "auto" and serviced.ports:
                # A wedge cannot rely on an exposed warper inlet.
                serviced = fit(row, "box", self.belt, tile.sorter, self.research)
            row = serviced
        return row

    def _check(self, tile: Tile, estimate: layout.Estimate, stages: tuple[Stage, ...]) -> Tile:
        if self.latitude is None:
            return self._services(tile, estimate, stages)
        from .lat_layout import fit_centered, may_fit_centered

        if not may_fit_centered(estimate, self.latitude):
            raise ValueError("stamp would cross a latitude band boundary")
        if tile.array is not None:
            from .lat_screen import may_fit_array

            if not may_fit_array(tile.array, self.latitude):
                raise ValueError("array exceeds the available latitude or station clearance")
        tile = self._services(tile, estimate, stages)
        row = fit_centered(self.materialize(tile, stages[-1]), self.latitude)
        if row.width != tile.width or row.height != tile.height:
            tile = replace(tile, width=row.width, height=row.height, footprint=row.width * row.height)
        return tile

    @staticmethod
    def _cargo(stages):
        items = set(stages[-1].outputs)
        for stage in stages:
            items.update(stage.inputs)
        for stage in stages[:-1]:
            items.difference_update(stage.outputs)
        spray = next((s.spray for s in stages if s.spray and s.spray.needs_supply(s.recipe)), None)
        return items, spray

    def _warper_options(self, tile: Tile, estimate: layout.Estimate, stages: tuple[Stage, ...]):
        """Extra physical alternative for full hubs in regular, spatial or shared rows."""
        if self._joint_services(stages):
            tile = replace(tile, open_warpers=0)
        yield tile
        if (not self.auto_warpers or tile.array is not None or not estimate.counts.get(2104)
                or not {86, 122} <= self.research.recipes):
            return
        from .warpers import needs_fit, regular_belts

        items, spray = self._cargo(stages)
        if not needs_fit(estimate, "auto", items, spray):
            return
        if tile.shared is None and regular_belts(estimate, "auto", items, spray, self.station) == 0:
            return
        yield replace(tile, box_fallback=True)

    def _services(self, tile: Tile, estimate: layout.Estimate, stages: tuple[Stage, ...]) -> Tile:
        if self.max_stations is not None and tile.stations > self.max_stations:
            raise ValueError(f"stamp needs {tile.stations} stations; station limit is {self.max_stations}")
        if self.limit is not None and tile.buildings > self.limit:
            raise ValueError(f"module exceeds the {self.limit}-building research limit")
        if self.warpers == "none" or not estimate.counts.get(2104):
            return tile
        if getattr(tile.array, "warpers_fitted", False):
            # The array head already reserves and prices the real feed hardware.
            # No need to expand long banks merely to count its loose tank belts.
            if self.auto_warpers and (exposed := tile.array.open_warpers):
                return replace(tile, open_warpers=exposed)
            return tile
        from .warpers import needs_fit, regular_belts

        items, spray = self._cargo(stages)
        # A free storage slot has no physical cost; only the selected layout
        # needs materializing in that case. External service must be priced.
        if not needs_fit(estimate, self.warpers, items, spray):
            return tile
        if self.sector is None and tile.shared is None and tile.array is None and not tile.box_fallback:
            extra = regular_belts(estimate, self.warpers, items, spray, self.station)
            if extra is not None:
                if self.limit is not None and tile.buildings + extra > self.limit:
                    raise ValueError(f"warper delivery exceeds the {self.limit}-building research limit")
                if not extra:
                    return tile
                # Each regular tank inlet has exactly three belt nodes.
                exposed = extra // 3 if self.auto_warpers else tile.open_warpers
                return replace(tile, buildings=tile.buildings + extra, open_warpers=exposed)
        row = self.materialize(tile, stages[-1])
        if self.limit is not None and len(row.buildings) > self.limit:
            raise ValueError(f"warper delivery exceeds the {self.limit}-building research limit")
        exposed = sum(p.startswith("warper belt input ") for p in row.ports) if self.auto_warpers else 0
        return replace(tile, buildings=len(row.buildings), footprint=row.width * row.height,
                       width=row.width, height=row.height, open_warpers=exposed or tile.open_warpers,
                       power=tile.power + _base_power(row.counts) - _base_power(estimate.counts),
                       fitted=row if tile.shared is not None else None)

    def _single_tiles(self, stage: Stage, machine: Machine, sorter: Machine):
        multi = (self.max_stations is not None or self.sector is not None) and self.info.method == "joint"
        if stage.recipe.kind == 'exchanger':
            from .charging_layout import candidates as chargers

            limit = min((c for c in (self.limit, self.building_budget) if c is not None), default=None)
            constrained = limit is not None or self.latitude is not None or self.sector is not None
            for bank in chargers(stage, self.belt, sorter, self.station, self.research, balanced=self.balance_exchange,
                                 projected=self.latitude is not None or self.sector is not None,
                                 warpers=self.warpers, multi=multi, limit=limit, constrained=constrained):
                yield bank.count, None, (), bank.estimate, bank
            return
        if stage.recipe.kind == 'fractionator':
            from .fractionator_layout import candidates as fractionators

            limit = min((c for c in (self.limit, self.building_budget) if c is not None), default=None)
            constrained = limit is not None or self.latitude is not None or self.sector is not None
            for bank in fractionators(stage, self.belt, sorter, self.station, self.research,
                                      warpers=self.warpers, loop_mode=self.fractionator_loop,
                                      joint=self.info.method == 'joint', limit=limit, constrained=constrained):
                yield bank.count, None, (), bank.estimate, bank
            return
        if stage.recipe.kind == "ejector":
            for strip in sail.strips(self.station, self.belt, sorter, self.sail_orbit, self.upgrades,
                                     stage.spray, paired=self.info.method == "joint"):
                yield sum(strip.lengths), None, (), strip.estimate, strip
            return
        if stage.feedback:
            if self.station == "box":
                raise ValueError("seeded refinery loops do not support --station box")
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
        if self.station == "box" and self.info.method == "joint" and machine.kind == "smelter":
            from . import box_smelters

            constrained = any(v is not None for v in (self.limit, self.building_budget, self.latitude))
            connections = (False, True) if self._can_split_boxes(sorter) else (False,)
            for split in connections:
                for array in box_smelters.candidates(stage.recipe, machine, self.belt, sorter,
                                                     spray=stage.spray, upgrades=self.upgrades,
                                                     splitter_boxes=split, constrained=constrained):
                    yield array.count, None, (), array.estimate, array
            return
        if multi and stage.recipe.kind == "receiver":
            from . import photon_arrays

            limit = min((cap for cap in (self.limit, self.building_budget) if cap is not None), default=None)
            for service, fallback in self._science_array_services(stage):
                rows = photon_arrays.candidates(
                    stage.recipe, self.belt, sorter, self.station,
                    lenses=self.lenses, spray=stage.spray, upgrades=self.upgrades,
                    warpers=service, box_fallback=fallback, limit=limit,
                    centered=self.latitude is not None or self.sector is not None,
                )
                for array in rows:
                    if self.latitude is not None and not array.may_fit(self.latitude):
                        continue
                    yield array.count, None, (), array.estimate, array
            return
        if multi and stage.recipe.id == 0 and stage.recipe.kind == 'lab':
            from . import science_arrays

            limit = min((cap for cap in (self.limit, self.building_budget) if cap is not None), default=None)
            for service, fallback in self._science_array_services(stage):
                rows = science_arrays.candidates(
                    stage.recipe, machine, self.belt, sorter, self.station,
                    spray=stage.spray, upgrades=self.upgrades, max_lab_height=self.max_lab_height,
                    warpers=service, box_fallback=fallback, limit=limit, centered=self.latitude is not None,
                )
                for array in rows:
                    if self.latitude is not None and not array.may_fit(self.latitude):
                        continue
                    yield array.count, None, array.lab_layers, array.estimate, array
            return
        if multi and stage.recipe.id == 75:
            # Six ingredient belts and a product collector share two hubs.
            # Keep the end-unloading one/two-tower rows above as alternatives.
            from . import universe

            limit = min((cap for cap in (self.limit, self.building_budget) if cap is not None), default=None)
            rows = universe.candidates(stage.recipe, machine, self.belt, sorter, self.station,
                                       spray=stage.spray, upgrades=self.upgrades, max_lab_height=self.max_lab_height,
                                       warpers=self.warpers, limit=limit, centered=self.latitude is not None)
            for array in rows:
                if self.latitude is not None and not array.may_fit(self.latitude):
                    continue  # necessary size screen; _check still fits the actual record geometry
                if self.sector:
                    # Every other sector band is smaller in both dimensions.
                    # A hub pair occupies at least its centre span plus seven
                    # cells. Each bank spans y=-5..+7 at minimum. Try both axes
                    # and exclude only impossible stamps, not their padded pitches.
                    root = self.sector.bands[0]
                    wide, high = root.width - 1, root.height - 2
                    w, h = array.hub_span + 7, 13 * array.arms
                    if not ((w <= wide and h <= high) or (w <= high and h <= wide)):
                        continue
                yield array.count, None, array.lab_layers, array.estimate, array
            return
        if multi:
            from . import arrays

            for service in self._array_services(stage):
                for array in arrays.candidates(stage.recipe, machine, self.belt, sorter, self.station,
                                               spray=stage.spray, upgrades=self.upgrades, limit=self.limit,
                                               max_lab_height=self.max_lab_height, warpers=service,
                                               centered=self.latitude is not None):
                    # Ordinary arrays have at most four cargo items. Only a
                    # reused spray slot can fill the fifth; a separate spray
                    # hub leaves both ILSs free to request warpers internally.
                    if self.auto_warpers and service == "box" and not array.reuses_station:
                        continue
                    yield array.count, None, array.lab_layers, array.estimate, array

    def _full_ils(self, stage: Stage) -> bool:
        cargo, spray = self._cargo((stage,))
        if spray and spray.delivery == "ils":
            cargo.add(spray.item)
        return len(cargo - {1210}) >= STATION_SLOTS["ils"]

    def _science_array_services(self, stage: Stage):
        if self.warpers != "auto" or self.station != "ils" or not (self.sector or self.auto_warpers):
            yield self.warpers, False
            return
        has_box = {86, 122} <= self.research.recipes
        if self.sector:
            yield ("auto", True) if has_box else ("ils", False)
            return
        yield "auto", False
        if self._full_ils(stage):
            if has_box:
                yield "auto", True
            if (len(stage.inputs) < STATION_SLOTS["ils"]
                    and self.max_stations is not None and self.max_stations > 1):
                yield "ils", False

    def _array_services(self, stage: Stage):
        if self.warpers != "auto" or self.station != "ils" or not (self.sector or self.auto_warpers):
            yield self.warpers
            return
        # A pizza must be closed. Ordinary stamps retain the automatic belt
        # fallback when rate, unlocks or available space bind.
        yield "ils" if self.sector else "auto"
        if self._full_ils(stage):
            if self.auto_warpers and self.max_stations is not None and self.max_stations > 1:
                yield "ils"  # allow a separate spray hub to reserve the warper slot
            if {86, 122} <= self.research.recipes:
                yield "box"

    def _proposals(self, stage: Stage):
        recipe = stage.recipe
        if recipe.kind == "receiver":
            from .photons import RAY_RECEIVER

            machines = [RAY_RECEIVER]
        else:
            if recipe.kind not in self.equipment:
                raise ValueError(f"{recipe.name}: no unlocked {recipe.kind} available")
            machines = self.equipment[recipe.kind]
        if self.info.method == "joint" and recipe.id == 75 and self.max_stations == 1:
            raise ValueError("Universe Matrix needs at least two production stations for its seven cargo types")
        for source in self._sources((stage,)):
            trial = _delivered(stage, source)
            spray = trial.spray
            sorters = self._sorters(trial)
            for machine in machines:
                for sorter in sorters:
                    for count, variant, layers, row, array in self._single_tiles(trial, machine, sorter):
                        power = (sail.power(row.counts, spray, self.upgrades.station_stack)
                                 if recipe.kind == "ejector" else _base_power(row.counts))
                        frac = array.fractionation if recipe.kind == 'fractionator' else None
                        if frac:
                            # Full-circulation working draw, including any speedup power penalty.
                            power += count * (frac.machine_kw - machine.kw)
                        elif recipe == charging.DISCHARGING:
                            # Transfer is generation, not consumption. At the rated
                            # deficit the matched recharge bank is idle. Report
                            # both capacities apart from the auxiliary load.
                            power -= machine.kw * row.counts[machine.id]
                        elif spray and recipe.kind != 'ejector':
                            # Charging accelerates energy transfer without a manufacturing penalty.
                            factor = spray.speed_factor if recipe.kind == 'exchanger' else spray.power_factor
                            power += machine.kw * row.counts[machine.id] * (factor - 1)
                        if spray and recipe.kind != 'ejector':
                            # A direct port tap emits unstacked cargo, even if another arm piles.
                            direct = recipe.kind in ('receiver', 'exchanger') or (frac and not frac.collect_by_sorter)
                            out_sorter = MACHINES[2011] if direct else None
                            power += self.upgrades.spray_power_extra(
                                row.counts, self.station, spray, sorter=sorter,
                                output_coaters=row.output_coaters, output_sorter=out_sorter,
                            )
                        stations = _stations(row.counts)
                        tile = Tile(machine, sorter, count, row.capacity, sum(row.counts.values()),
                                    row.width * row.height, power, (recipe.id,), variant, lab_layers=layers,
                                    stations=stations, delivery=source, array=array,
                                    auto_feeds=self._auto_feeds(source, stations, recipe),
                                    depots=row.counts.get(2101, 0) if self.station == 'box' else 0,
                                    splitter_boxes=(array.request.splitter_boxes
                                                    if frac or recipe.kind == 'exchanger' else
                                                    self.station == 'box' and 2020 in row.counts),
                                    width=row.width, height=row.height)
                        if stage.feedback:
                            self.info.refineries += 1
                        elif array is not None:
                            self.info.arrays += 1
                        elif variant is None or recipe.kind == "receiver":
                            self.info.rows += 1
                        else:
                            self.info.spatial += 1
                        for option in self._warper_options(tile, row, (trial,)):
                            yield option, row, trial

    def _price(self, tile, extra=0):
        return tile.price(self.objective, station_cap=self.max_stations is not None, extra=extra)

    def _best_single(self, stage: Stage, target: Fraction | None) -> Family:
        """Fit in optimistic score order when no other stamp shares our caps.

        A service can add buildings, power or area and a fit can enlarge the
        pitch. Neither can increase capacity. Re-price physically valid stamps
        and stop only when the next bound cannot improve the winner.
        """
        def score(tile):
            if self.limit is not None and tile.buildings > self.limit:
                return None
            limits = []
            if target is not None:
                limits.append(target)
            if self.max_stations is not None:
                limits.append(tile.capacity * (self.max_stations // tile.stations))
            if self.building_budget is not None:
                limits.append(tile.capacity * (self.building_budget // tile.buildings))
            # With no limit we only need a witness for the unbounded-plan check.
            cycles = min(limits, default=tile.capacity)
            if not cycles or (self.objective != "throughput" and cycles < target):
                return None
            return -cycles, tile.run(cycles, self.objective, station_cap=self.max_stations is not None)

        ranked = [(bound, t, row, trial) for t, row, trial in self._proposals(stage)
                  if (bound := score(t)) is not None]
        # Keep the ordinary station-capped preference for faster stamps at
        # otherwise equal scores, even when a material cap limits the rate.
        fastest = self.latitude is None and self.max_stations is not None
        ranked.sort(key=lambda p: (p[0], -p[1].capacity if fastest else 0))
        best = winner = problem = None
        for bound, tile, row, trial in ranked:
            if best is not None and bound >= best:
                break
            try:
                tile = self._check(tile, row, (trial,))
            except ValueError as exc:
                problem = problem or str(exc)
                continue
            actual = score(tile)
            if actual is not None and (best is None or actual < best):
                best, winner = actual, tile
        if winner is None:
            if problem is None:
                limits = "station limit, " if self.max_stations is not None else ""
                problem = f"no stamp within the {limits}building budget or research limit"
            raise ValueError(f"{stage.recipe.name}: {problem}")
        return Family([winner])

    def single(self, stage: Stage) -> Family:
        proposals = self._proposals(stage)
        # A fitted, no-slower stamp with the same resources and a better score
        # dominates at every repeat count. Forced warper feeds add >=3 belt
        # cells per ILS (plus a depot, distributor and arm for box); they can
        # never shrink the footprint or reduce power. Use these lower bounds
        # before expensive physical port fitting. Do not prune on estimates alone.
        # A narrower or rotated alternative can fit a wedge when a cheaper
        # equal-area stamp cannot. Its packer handles geometric dominance.
        prune = self.sector is None and (self.latitude is not None or self.max_stations is not None
                                         or self.warpers in ("belt", "box"))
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
                            auto_feeds=self._auto_feeds(source, stations), width=row.width, height=row.height)
                for option in self._warper_options(tile, row, stages):
                    try:
                        tiles.append(self._check(option, row, stages))
                    except ValueError:
                        continue  # The constituent stages can still use separate stamps.
        self.info.shared += len(tiles)
        return Family(tiles)

    def groups(self, unit: Plan, target: Fraction | None) -> list[tuple[tuple[int, ...], Fraction, Family]]:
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
        # With a single stage the complete limits apply to its own repetitions.
        # Otherwise only optimize a stage in isolation when there is no shared
        # resource to trade off; retain every useful option under joint caps.
        independent = len(unit.stages) == 1 or (self.max_stations is None and self.building_budget is None)
        for i, stage in enumerate(unit.stages):
            # Fit winner-first only where projection or a potential tank
            # requester would otherwise force expansion of many losing rows.
            rank_first = independent and (self.latitude is not None or self.auto_warpers and self._full_ils(stage))
            demand = stage.cycles * target if rank_first and target is not None else None
            key = stage.recipe.id, stage.spray, rank_first, demand
            if key not in self.cache:
                if rank_first:
                    try:
                        self.cache[key] = self._best_single(stage, demand)
                    except ValueError as exc:
                        self.info.reject(exc)
                        self.cache[key] = Family([])  # A shared module might still work.
                else:
                    self.cache[key] = self.single(stage)
            if self.cache[key].tiles:
                groups.append(((i,), stage.cycles, self.cache[key]))
        # Box banks start with priced depot endpoints. Their belt links are
        # routed after row selection, separately from slot-to-slot sorters.
        if self.info.method == "joint" and self.station != "box" and len(unit.stages) > 1:
            from . import shared

            for indices, demand, group in shared.subplans(unit):
                key = tuple((s.recipe.id, s.spray, s.cycles) for s in group.stages)
                if key not in self.cache:
                    self.cache[key] = self.merged(group)
                if self.cache[key].tiles:
                    groups.append((indices, demand, self.cache[key]))
        return groups


def _select(
    plans: Iterable[Plan], requested: Fraction | None, supplies: dict[int, Fraction],
    budget: int | None, layouts: _Layouts, *, rank_hashes: bool = False, charge_power: Fraction | None = None,
    price_links: bool = False,
) -> tuple[Fraction, Choice, Plan, tuple[Placement, ...]]:
    info = layouts.info
    seen_inputs = set()
    best = tentative = None
    link_options = []
    for unit in plans:
        seen_inputs.update(unit.imports)
        cap = min((supplies[i] / needed for i, needed in unit.imports.items() if i in supplies), default=None)
        if requested is not None and cap is not None and requested > cap:
            i = next(i for i, n in unit.imports.items() if i in supplies and requested * n > supplies[i])
            info.reject(ValueError(f"need {unit.imports[i] * requested}/min of {ITEMS[i]}; "
                                   f"supply is {supplies[i]}/min"))
            continue
        if charge_power is not None:
            # Unit plans include all upstream charging, measured per final
            # product/min. Do not cap the collector rate as if it were cells/min.
            needed = unit.charging_mw
            if not needed:
                info.reject(ValueError('--charge-power requires an active Accumulator charging stage'))
                continue
            if requested is not None and requested * needed > charge_power:
                info.reject(ValueError(f'charging needs {requested * needed} MW of surplus power; '
                                       f'only {charge_power} MW available'))
                continue
            power_cap = charge_power / needed
            cap = power_cap if cap is None else min(cap, power_cap)
        if layouts.intermediates != 'native' and len(unit.stages) > 1:
            if layouts.sector or layouts.startup != 'manual' or any(s.feedback for s in unit.stages):
                if layouts.intermediates != 'auto':
                    info.reject(ValueError('explicit intermediate routing does not support pizza or seeded loops'))
                    continue
            else:
                link_options.append((unit, cap))
                if layouts.intermediates != 'auto':
                    continue  # no station or direct-sorter substitution for a forced route
        try:
            groups = layouts.groups(unit, requested if requested is not None else cap)
            if layouts.sector is not None:
                from .pizza import Cache, solve

                if layouts.pizza_cache is None:
                    layouts.pizza_cache = Cache()
                rate, choice, placements = solve(
                    unit, groups, layouts.materialize, layouts.sector, requested, cap,
                    budget, layouts.max_stations, layouts.objective, cache=layouts.pizza_cache,
                )
            else:
                factory = Factory(unit, groups)
        except ValueError as exc:
            info.reject(exc)
            continue
        if layouts.sector is None:
            placements = ()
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
                # A collection of *unlinked* boxes can exceed the budget
                # even though removing the internal endpoints makes it fit.
                # Keep a fallback only; the emitted bill must still pass.
                if price_links and budget is not None and len(unit.stages) > 1:
                    if requested is None:
                        rate = min(min(family.rates, key=lambda pair: pair[1])[0] / demand
                                   for _, demand, family in groups)
                        if cap is not None:
                            rate = min(rate, cap)
                    trial = factory.choose(rate, layouts.objective, None)
                    key = (-rate, trial)
                    if tentative is None or key < tentative[0]:
                        tentative = key, rate, trial, unit, ()
                continue
        info.feasible += 1
        if rank_hashes:
            spray = unit.stages[0].spray
            bonus = spray.yield_factor if spray else Fraction(1)
            key = (-rate, -(rate * bonus), choice)
        else:
            key = (-rate, choice)
        if best is None or key < best[0]:
            best = key, rate, choice, unit, tuple(placements)
            info.selected_modes = {s.recipe.id: s.spray for s in unit.stages if s.spray}

    if link_options:
        from .station_links import select as select_links

        linked = select_links(link_options, best, requested, layouts)
        if linked:
            if not best or layouts.intermediates == 'auto' or linked[0] < best[0]:
                best = linked
        elif not best and layouts.intermediates != 'auto':
            detail = f' (first rejection: {info.first_failure})' if info.first_failure else ''
            raise ValueError(f'cannot route all intermediates by {layouts.intermediates} within the selected limits'
                             f'{detail}; try --intermediates auto or relax the limits')
    if best is None and tentative is not None:
        best = tentative
        info.feasible += 1
    if best is None:
        reason = info.first_failure or "no feasible factory found"
        if layouts.latitude is not None:
            reason = (f"no fit at latitude {float(layouts.latitude.degrees):g}°: {reason}; "
                      "try a latitude farther from a band boundary or a smaller stamp")
        elif layouts.sector is not None:
            reason = (f"no feasible pizza slice found: {reason}; try fewer slices per hemisphere, "
                      "a lower rate, a PLS, or fewer production stages")
        if info.truncated:
            raise ValueError(f"no solution found within search budget {info.budget}; first rejection: {reason}")
        raise ValueError(reason)
    unused = supplies.keys() - seen_inputs
    if unused and not info.truncated:
        raise ValueError(f"{ITEMS[min(unused)]} is not an external input at this depth")
    info.unobserved_caps = tuple(sorted(unused))
    return best[1:]


def _build(product: int, rate: Fraction, solution: Choice, unit: Plan, layouts: _Layouts,
           placements: tuple[Placement, ...]):
    # All stage and external rates scale linearly with the final product.
    sources = {rid: t.delivery for t, _ in solution.runs for rid in t.recipe_ids}
    top_up = len(unit.stages) == 1 and len(solution.runs) > 1
    if top_up:
        if not layouts.sector or len({t.delivery for t, _ in solution.runs}) != 1:
            raise ValueError("only identical-source, direct pizza plans may mix stamp sizes")
        installed_rate = sum(t.capacity * n for t, n in solution.runs)
    stages = tuple(replace(_delivered(s, sources[s.recipe.id]), cycles=s.cycles * rate) for s in unit.stages)
    actual = replace(unit, stages=stages,
                     imports={i: n * rate for i, n in unit.imports.items()},
                     surplus={i: n * rate for i, n in unit.surplus.items()})
    by_id = {s.recipe.id: s for s in actual.stages}
    order = {rid: i for i, rid in enumerate(by_id)}
    modules = []
    located = {}
    if layouts.sector is not None:
        expected = Counter()
        for tile, repeat in solution.runs:
            expected[id(tile)] += repeat
        if Counter(id(p.tile) for p in placements) != expected:
            raise ValueError("pizza placements differ from selected stamps")
        for p in placements:
            if (p.row.ports or len(p.row.buildings) != p.tile.buildings
                    or p.row.capacity != p.tile.capacity or _stations(p.row.counts) != p.tile.stations):
                raise ValueError("pizza placement changes the stamp's hardware or leaves a belt exposed")
            located.setdefault(id(p.tile), p.row)
    # A group may merge nonconsecutive stages. Only its terminal exports, so
    # ordering by terminal keeps every external supplier ahead of its consumer.
    for tile, repeat in sorted(solution.runs, key=lambda run: order[run[0].recipe_ids[-1]]):
        stages = tuple(by_id[rid] for rid in tile.recipe_ids)
        stage = stages[-1]
        if top_up:
            # Direct residual stamps contribute to a single aggregate stage,
            # rather than each claiming its full production and spray draw.
            share = tile.capacity * repeat / installed_rate
            stage = replace(stage, cycles=stage.cycles * share)
            stages = (stage,)
        raw = None
        segments = 200
        if layouts.sector is not None:
            row = located[id(tile)]  # representative; placements contain all physical copies
            segments = None
        else:
            row = layouts.materialize(tile, stage)
            if layouts.latitude:
                from .lat_layout import fit_centered

                raw = row
                row = fit_centered(raw, layouts.latitude)
                segments = layouts.latitude.segments
        parts = tile.shared.stages if tile.shared is not None else ()
        frac = tile.array.fractionation if stage.recipe.kind == 'fractionator' and tile.array else None
        links = tile.shared.belt_items if tile.shared is not None else None
        design = ("belt" if links else "linked-box" if links is not None else
                  'balanced' if layouts.balance_exchange else 'discharger' if stage.recipe == charging.DISCHARGING else
                  "charger" if stage.recipe.kind == 'exchanger' else "fractionator" if frac
                  else "refinery" if stage.feedback else "shared" if parts
                  else "array" if tile.array is not None else "row" if stage.recipe.kind == "receiver"
                  else "spatial" if tile.variant is not None else "row")
        if (len(row.buildings) != tile.buildings or row.capacity != tile.capacity
                or (not layouts.sector and row.width * row.height != tile.footprint)
                or _stations(row.counts) != tile.stations):
            raise ValueError(f"{design} placement differs from its estimated cost or capacity")
        outputs = stage.outputs
        icon = product if not outputs or product in outputs else next(iter(outputs))
        installed = sum(tile.lab_layers) if tile.lab_layers else tile.count
        lines = tile.array.arms if tile.array is not None else 0
        modules.append(Module(stages, tile.machine, layouts.belt, tile.sorter, installed, repeat, row, icon,
                              tile.power, design, parts, tile.lab_layers, lines, segments, raw,
                              fractionation=frac, belt_items=links or ()))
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
    icarus_delivery: bool = True,
    intermediates: str = 'auto',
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
    spray_mode: str = DEFAULT_SPRAY_MODE,
    spray_delivery: str = "auto",
    spray_recipes: Iterable[int] | int = (),
    self_spray: bool = False,
    search: str = DEFAULT_SEARCH,
    search_budget: int = DEFAULT_SEARCH_BUDGET,
    compact: bool | str = False,
    latitude: Rate | None = None,
    pizza: bool = False,
    slices: int | None = None,
    hemisphere: str | None = None,
    lenses: str = "auto",
    polar: bool = False,
    sail_orbit: int | str | None = None,
    fractionator_loop: str = "auto",
    charge_power: Rate | None = None,
    discharge_power: Rate | None = None,
    exchanger: str | None = None,
    precoated_cells: int = 0,
) -> Result:
    """Generate blueprints for `rate` products/min (default 60).

    `inputs` expands direct ingredients, N production levels or all the way to
    raw resources. `imports` stops expansion at particular items; `supply`
    also stops it and sets maximum rates per minute. `budget` counts every
    building over all placements. `max_stations` counts all ILS and PLS,
    including auxiliary hubs. `warpers` selects auto, ils, belt, box or none
    for all ILS. For optimize='throughput', omit `rate` and provide a supply,
    station, building or pizza constraint. `use` forces equipment
    and `caps` sets maximum speeds by kind, both within current research.
    Pin a positive-return refinery recipe to opt into a feedback loop. Choose
    `startup='manual'`, 'belt' or 'station' for its one-time seed. Requested
    rates count only exported production, not the internal return flow.
    Research defaults to 'all', including Dark Fog equipment and all upgrades.
    Level overrides do not unlock equipment.
    `max_lab_height` may lower its lab cap (1 forces single-layer labs).

    `station` controls external cargo. `intermediates='auto'` prefers local
    transfers and can fall back to the selected logistics. Use 'belt' to
    require belts, 'box' to require bots, or 'native' for legacy layouts.
    All distributors also provide to and collect from Icarus by default.
    Set `icarus_delivery=False` for box-to-box transfers only.
    `proliferator` 1–3 coats selected recipes' inputs and outputs by default.
    `spray_target` also accepts inputs, outputs, none and auto (optional inputs).
    `spray_mode='prefer-extra'` uses extra products wherever supported, speedup
    otherwise. Use 'auto' to compare modes, 'extra' to require extra products,
    or 'speed' to require speedup.
    Painting outputs helps eligible consumers, not the machine producing them.
    Proliferator is supplied externally via `spray_delivery` even in raw plans.
    With a station cap, equal throughput favors automatic sources in this order:
    existing production hub, distributor box, dedicated hub, exposed belt.
    The default `search='joint'` compares ordinary rows, routed layouts and
    alternate recipe graphs. With a station cap or pizza geometry it can
    also place multiple six-input Universe Matrix banks on a station pair.
    `search='rows'` uses only the standard or pinned graph and repeatable rows;
    request explicit links to join these with station or exposed logistics.
    `search_budget` limits graph/mode plans.
    `compact=True` tightens winning arrays and box rows toward a square without reducing output;
    `compact='dense'` prioritizes less unused ground instead. Combining closed box rows also
    tries interlocking placements with either compact setting or `optimize='footprint'`.
    `latitude` centers each stamp at the nearest planet row. Alternatively
    `pizza=True` plans one multi-area wedge (default 20 per northern hemisphere);
    rates and budgets are per wedge. Export it with `combined_blueprint()`.
    For Solar Sail ejectors instead of manufacturing, use `generate_sail`
    or pass `sail_orbit` (1..20 or 'auto') with product='Solar Sail'.
    Joint search compares Deuterium recipes 40 and 115. Setting `fractionator_loop`
    to 'individual', 'shared' or 'opposed' pins 115 and that circulation topology.
    `charge_power` sets MW of surplus grid power available to Energy Exchangers
    for charging Accumulators, including upstream stages of Orbital Collector plans.
    `discharge_power` sizes dischargers by gross MW instead of cells/min and
    implies `exchanger='discharge'`. Choose `exchanger='balanced'` for matched
    recharging on the same grid. Both produce empty Accumulators at full load.
    `precoated_cells` 1–3 promises a uniform imported coating instead of a local coater.
    """
    if type(pizza) is not bool:
        raise ValueError("pizza must be a boolean")
    if type(icarus_delivery) is not bool:
        raise ValueError('icarus_delivery must be a boolean')
    if type(polar) is not bool:
        raise ValueError("polar must be a boolean")
    if sum((latitude is not None, pizza, polar)) > 1:
        raise ValueError("choose at most one of --latitude, --pizza or --polar")
    if not pizza and slices is not None:
        raise ValueError("slices require --pizza")
    if not (pizza or polar) and hemisphere is not None:
        raise ValueError("hemisphere requires --pizza or --polar")
    if pizza and compact:
        raise ValueError("--pizza uses its own packing; omit --compact or --dense")
    if polar and compact:
        raise ValueError("--polar uses its own concentric ring packing; omit --compact or --dense")
    if pizza and (spray_delivery == "belt" or warpers == "belt" or startup == "belt"):
        raise ValueError("pizza slices require station-connected production with no exposed service belts")
    if polar and (spray_delivery == "belt" or warpers == "belt" or startup == "belt"):
        raise ValueError("polar rings require station-connected layouts with no exposed service belts")
    center = planet.latitude(latitude) if latitude is not None else None
    sector = planet.pizza_spec(20 if slices is None else slices,
                               "north" if hemisphere is None else hemisphere) if pizza else None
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

    if intermediates not in INTERMEDIATES:
        raise ValueError('intermediates must be auto, belt, box or native')
    if fractionator_loop not in LOOP_MODES:
        raise ValueError(f"fractionator_loop must be one of {', '.join(LOOP_MODES)}")
    forced = _ids(use)
    equipment = _equipment(research, forced, caps)
    station = _resolve_station(station, research, equipment, spray_delivery=spray_delivery,
                               warpers=warpers, max_stations=max_stations)
    if pizza and station not in STATION_SLOTS:
        raise ValueError("--pizza requires unlocked ILS or PLS production stations")
    if polar and station not in STATION_SLOTS:
        raise ValueError("--polar requires unlocked ILS or PLS stations")
    if (pizza or polar) and research.limit is not None:
        budget = research.limit if budget is None else min(budget, research.limit)
    if max_stations is not None and station == "none":
        raise ValueError("a station limit requires ILS or PLS production, not belt-only output")
    if startup == "station" and station not in STATION_SLOTS:
        raise ValueError("station startup requires an ILS or PLS production station")
    if warpers == "box" and not {86, 122} <= research.recipes:
        raise ValueError("box warper delivery requires Depot Mk.I and Logistics Distributor research")
    belt = max(equipment["belt"], key=lambda m: m.speed)
    product = item_id(product)
    if exchanger is None and discharge_power is not None:
        exchanger = 'discharge'
    if exchanger is not None and exchanger not in charging.MODES:
        raise ValueError('exchanger must be charge, discharge or balanced')
    discharging = exchanger in ('discharge', 'balanced')
    if type(precoated_cells) is not int or precoated_cells not in (0, 1, 2, 3):
        raise ValueError('precoated_cells must be 0, 1, 2 or 3')
    if precoated_cells and (not discharging or proliferator or self_spray or spray_recipes
                            or spray_delivery != 'auto' or spray_target != 'both' or spray_mode != DEFAULT_SPRAY_MODE):
        raise ValueError('--precoated-cells requires discharge or balanced mode without local spray options')
    if exchanger == 'charge' and (product != charging.FULL or discharge_power is not None):
        raise ValueError('Charge mode produces Accumulator (full) and cannot use --discharge-power')
    if discharging:
        if product != charging.EMPTY or sail_orbit is not None:
            raise ValueError('discharge produces empty Accumulators; omit the product or select Accumulator')
        if charge_power is not None:
            raise ValueError('--charge-power is a surplus limit for charging, not a discharge target')
        if inputs != 'direct' or _ids(imports) or recipes or startup != 'manual' or fractionator_loop != 'auto':
            raise ValueError('discharge imports full Accumulators directly; omit crafting and startup options')
        if exchanger == 'balanced' and 87 not in research.recipes:
            raise ValueError('balanced Energy Exchangers require Splitter research (recipe 87)')
        if discharge_power is not None and rate is not None:
            raise ValueError('choose --discharge-power in MW or --rate in cells/min, not both')
    if intermediates not in ('auto', 'native') and (sail_orbit is not None or product == 1208 or discharging):
        raise ValueError('--intermediates requires a manufacturing graph')
    surplus_mw = _rate(charge_power) if charge_power is not None else None
    if surplus_mw is not None and (sail_orbit is not None or product == 1208):
        raise ValueError('--charge-power requires an active Accumulator charging stage')
    if fractionator_loop != 'auto' and (sail_orbit is not None or product == 1208):
        raise ValueError('fractionator_loop requires manufactured Deuterium')
    if sail_orbit is not None:
        sail.orbit_settings(sail_orbit)
        if product != sail.SAIL:
            raise ValueError("sail mode consumes Solar Sails; select Solar Sail or use generate_sail()")
        if inputs != "direct" or _ids(imports) or recipes or spray_recipes or startup != "manual":
            raise ValueError("sail mode imports Solar Sails directly; omit crafting and recipe options")
        if station not in STATION_SLOTS:
            raise ValueError("EM-Rail Ejectors require an unlocked ILS or PLS")
        if compact or pizza:
            raise ValueError("sail arrays support --latitude or --polar, not folding or pizza slices")
        if spray_delivery not in ("auto", station):
            raise ValueError("sail arrays require proliferator from the sail station")
        if warpers not in ("none", "auto") and not (station == "ils" and warpers == "ils"):
            raise ValueError("sail arrays support warpers in regular ILS storage only")
    if product == 1208:
        if station == "box":
            raise ValueError("Ray Receiver layouts do not support --station box")
        result = _generate_photons(
            rate, research=research, lenses=lenses, inputs=inputs, imports=imports,
            supply=supply, recipes=recipes, startup=startup, station=station,
            optimize=optimize, budget=budget, max_stations=max_stations, warpers=warpers,
            equipment=equipment, belt=belt, max_lab_height=max_lab_height,
            proliferator=proliferator, spray_target=spray_target, spray_mode=spray_mode,
            spray_delivery=spray_delivery, spray_recipes=spray_recipes, self_spray=self_spray,
            search=search, search_budget=search_budget, compact=compact,
            center=center, sector=sector, polar=polar, hemisphere=hemisphere,
        )
        return _finish_boxes(result, icarus_delivery)
    if lenses != "auto":
        raise ValueError("--lenses applies only to Critical Photon generation")
    if polar and sail_orbit is None:
        raise ValueError("--polar applies only to Critical Photon generation or --sail")
    supplies = {i: _rate(v) for i, v in _by_id(supply).items()}
    if discharge_power is not None:
        cells = _rate(discharge_power) / charging.MW_PER_CELL_MIN
        if optimize == 'throughput':
            supplies[charging.FULL] = min(cells, supplies.get(charging.FULL, cells))
        else:
            rate = cells
    if optimize == "throughput":
        if rate is not None:
            raise ValueError("omit the target rate when optimizing throughput")
        if budget is None and not supplies and max_stations is None and not pizza and not polar and surplus_mw is None:
            raise ValueError('throughput needs a station limit, building budget or at least one supply rate '
                             '(including --charge-power for Accumulator charging)')
        requested = None
    else:
        requested = _rate(60 if rate is None else rate)

    policy = SprayPolicy.resolve(proliferator, spray_mode, spray_delivery, spray_recipes,
                                 self_spray, station, spray_target)
    info = SearchInfo(search, search_budget)
    if sail_orbit is not None:
        equipment['ejector'] = [sail.EJECTOR]
        layouts = _Layouts(equipment, belt, station, research, optimize, info, max_lab_height,
                           max_stations, warpers, False, False, budget, startup, center, None,
                           sail_orbit=sail_orbit)
        result = _sail_result(layouts, policy, requested, supplies, polar, hemisphere)
        return _finish_boxes(result, icarus_delivery)
    pins = _by_id(recipes)
    # Fractionators have no other production use. A collider, in contrast,
    # may be needed elsewhere (e.g. Strange Matter) in a deeper graph.
    route = 115 if fractionator_loop != 'auto' or FRACTIONATOR.id in forced else None
    if product == DEUTERIUM and 2310 in forced:
        if route:
            raise ValueError('conflicting Deuterium loop or machine selections')
        route = 40
    if route and pins.setdefault(DEUTERIUM, route) != route:
        raise ValueError('conflicting Deuterium recipe, loop or machine selections')
    plans = (charging.discharge_plans(policy, research, info, precoated_cells=precoated_cells) if discharging else
             unit_plans(product, research, inputs, frozenset(_ids(imports)), supplies, pins, policy, info))
    joint = _rank_warpers(station, optimize, warpers, sector)
    auto_sources = (max_stations is not None or pizza or joint) and spray_delivery == "auto"
    layouts = _Layouts(equipment, belt, station, research, optimize, info, max_lab_height,
                       max_stations, warpers, auto_sources, joint, budget, startup, center, sector,
                       fractionator_loop=fractionator_loop, product=product, balanced=compact is True,
                       balance_exchange=exchanger == 'balanced',
                       intermediates=('native' if station == 'box' or (search == 'rows' and intermediates == 'auto')
                                      else intermediates))
    price_links = station == 'box' and intermediates in ('auto', 'belt')
    rate, choice, unit, placements = _select(plans, requested, supplies, budget, layouts,
                                             charge_power=surplus_mw, price_links=price_links)
    actual, modules = _build(product, rate, choice, unit, layouts, placements)
    info.selected_modes = {s.recipe.id: s.spray for s in actual.stages if s.spray}
    if layouts.auto_sources and info.selected_modes:
        sources = {s.spray.delivery for s in actual.stages if s.spray_rate}
        if sources:
            policy = replace(policy, delivery=sources.pop() if len(sources) == 1 else "auto")
    feeds = choice.feeds if choice.feeds.total else None
    if feeds and joint and max_stations is None:
        # Only contested ILS slots affect this tie-break. Report *all* installed
        # spray services, including other stages that always reuse a free slot.
        feeds = sum((t.auto_feeds.repeated(n) for t, n in choice.runs), NO_FEEDS)
    result = Result(product, rate, research, station, optimize, actual, modules, policy, info,
                    max_lab_height, max_stations, warpers, startup=startup, auto_feeds=feeds,
                    latitude=center, pizza=sector, placements=placements, intermediates=intermediates)
    if compact:
        from .compactness import refine

        budget_fit = budget if budget is not None and result.buildings <= budget else None
        result = refine(result, choice, budget_fit, dense=compact == "dense")
    loops = [m for m in result.modules if m.stage.feedback]
    for module in loops:
        lines = module.array_lines
        if not lines or module.count % lines:
            raise ValueError("feedback layout requires equal, nonempty refinery banks")
        inlets = sum(port.startswith("startup belt input ") for port in module.row.ports)
        if inlets != (lines if startup == "belt" else 0):
            raise ValueError("feedback layout is missing a dedicated startup belt")
    if pizza and (not placements or (budget is not None and result.buildings > budget)):
        raise ValueError("pizza placements exceed the per-slice building or research limit")
    if exchanger == 'balanced':
        from .exchange_loop import circuits

        for m in result.modules:
            returns = circuits(m.row.buildings)
            if len(returns) != m.array_lines or 2 * sum(returns.values()) != m.count:
                raise ValueError('balanced exchangers require a complete priority loop per line')
    exchange_hubs = station in STATION_SLOTS and result.exchanger_mode is not None
    routed_hubs = station in STATION_SLOTS and any(m.design in ('belt', 'linked-box') for m in result.modules)
    if max_stations is not None or warpers != "none" or loops or pizza or exchange_hubs or routed_hubs:
        flow = result.station_flow
        if routed_hubs and (flow.returned != rate or flow.stations != choice.stations):
            raise ValueError('routed station connections do not match planned product returns')
        if exchange_hubs and flow.returned != rate:
            raise ValueError('station returns cannot sustain the selected Energy Exchanger output')
        if exchange_hubs and discharging:
            lines = sum(m.array_lines * m.repeat for m in result.modules)
            feeds = sum(h.repeat for h in flow.hubs for p in h.ports
                        if p.role == 'ingredient' and p.item == charging.FULL)
            if feeds != lines or flow.product_ports != lines or flow.stations != choice.stations:
                raise ValueError('each discharge line needs a full-cell feed and an empty-cell return')
        if (max_stations is not None or pizza) and ((max_stations is not None and flow.stations > max_stations)
                                                    or flow.returned != rate or flow.stations != choice.stations):
            raise ValueError("station connections cannot sustain the selected product rate within the cap")
        if loops and station != "none" and flow.returned != rate:
            raise ValueError("station returns cannot sustain net production after priority recycling")
        if loops:
            starters = sum(m.array_lines * m.repeat for m in loops) if startup == "station" else 0
            if flow.startup_ports != starters:
                raise ValueError("each station-seeded loop needs one dedicated supply-slot outlet")
        if joint:
            manual = sum(h.repeat for h in flow.hubs if h.warpers == "belt")
            if manual + choice.feeds.exposed != choice.open_inlets:
                raise ValueError("automatic tank connections differ from the selected service counts")
        if warpers != "none":
            for hub in flow.hubs:
                if hub.kind == "ils" and (hub.warpers == "none" or warpers not in ("auto", hub.warpers)):
                    raise ValueError("a placed ILS is missing the requested warper service")
    if price_links and len(result.modules) > 1:
        from .intermediates import optimize as link_intermediates

        result = link_intermediates(result, intermediates, budget, unit, layouts)
        if budget is not None and result.buildings > budget:
            raise ValueError('no complete routed factory fits the building budget')
    return _finish_boxes(result, icarus_delivery)


def generate_discharge(rate: Rate | None = None, *, discharge_power: Rate | None = None,
                       balanced: bool = False, **options) -> Result:
    """Size discharge or balanced backup by full cells/min or gross MW."""
    if type(balanced) is not bool:
        raise ValueError('balanced must be a boolean')
    return generate(charging.EMPTY, rate, discharge_power=discharge_power,
                    exchanger='balanced' if balanced else 'discharge', **options)


def generate_sail(rate: Rate | None = None, *, orbit: int | str = 1, **options) -> Result:
    """Place operational EM-Rail Ejectors for nominal Solar Sail launches/min.

    Accepts generate()'s station, research, spray, resource and placement
    controls. A fixed orbit must already exist in the destination system.
    """
    sail.orbit_settings(orbit)
    return generate(sail.SAIL, rate, sail_orbit=orbit, **options)


def _sail_result(layouts: _Layouts, policy: SprayPolicy, requested, supplies, polar, hemisphere) -> Result:
    info, research, orbit = layouts.info, layouts.research, layouts.sail_orbit
    plans = sail.plans(policy, research, info)
    spec = None
    if polar:
        from .sail_polar import solve

        sorter = min(layouts.equipment['sorter'], key=lambda m: m.kw)
        spec, actual, placements = solve(
            plans, info, layouts.station, layouts.belt, sorter, layouts.upgrades, orbit,
            layouts.warpers, 'north' if hemisphere is None else hemisphere, requested=requested,
            supplies=supplies, max_stations=layouts.max_stations, budget=layouts.building_budget,
            objective=layouts.objective,
        )
        rate = actual.stages[0].cycles
        capacity = sum(p.row.capacity for p in placements)
        modules = tuple(Module(
            (replace(actual.stages[0], cycles=rate * p.row.capacity / capacity),),
            sail.EJECTOR, layouts.belt, sorter, p.row.counts[2311], 1, p.row, sail.SAIL,
            p.power_kw, 'polar', array_lines=p.arms, segments=None,
        ) for p in placements)
    else:
        rate, choice, unit, placements = _select(plans, requested, supplies, layouts.building_budget, layouts)
        actual, modules = _build(sail.SAIL, rate, choice, unit, layouts, placements)
        capacity = sum(m.row.capacity * m.repeat for m in modules)
        if layouts.latitude is None:
            sail.check_clearance((m.row.buildings, -(m.row.height // 2), planet.EQUATOR_CELLS)
                                 for m in modules)
    spray = actual.stages[0].spray
    info.selected_modes = {0: spray} if spray else {}
    meta = sail.Sail(orbit, sum(m.count * m.repeat for m in modules), sail.rate_per_ejector(spray), capacity)
    result = Result(sail.SAIL, rate, research, layouts.station, layouts.objective, actual, modules,
                    policy, info, layouts.max_lab_height, layouts.max_stations, layouts.warpers,
                    latitude=layouts.latitude, polar=spec, placements=placements, sail=meta)
    flow = result.station_flow
    if flow.product_ports or flow.delivered != rate or flow.stations != result.stations:
        raise ValueError('station feeds cannot sustain the selected Solar Sail launch rate')
    return result


def _science_plans(recipe: Recipe, policy: SprayPolicy, research: Research, info: SearchInfo) -> Iterable[Plan]:
    """Yield the 1 or 2 research-mode unit plans (1 matrix/min of each type)."""
    base = {i: Fraction(n) for i, n in recipe.inputs.items()}
    if not policy.tier:
        info.graphs = info.evaluated = 1
        yield Plan((Stage(recipe, Fraction(1)),), base, {}, (0,))
        return
    # Research mode has no outputs; normalize target='inputs' so Spray.needs_supply
    # and Spray.coats apply cleanly to every matrix feed belt.
    spray = Spray(policy.tier, "extra", policy.delivery, policy.self_spray, target="inputs")
    validate_spray(recipe, spray, research)
    modes = (spray, None) if policy.target == "auto" else (spray,)
    info.graphs = 1
    for mode in modes:
        if info.evaluated >= info.budget:
            info.truncated = True
            return
        info.evaluated += 1
        stage = Stage(recipe, Fraction(1), mode)
        imports = dict(base)
        if mode is not None and (cans := stage.spray_rate):
            imports[mode.item] = imports.get(mode.item, Fraction(0)) + cans
        yield Plan((stage,), imports, {}, (0,))


def generate_science(
    matrices: Iterable[Item] | Item | None = None,
    rate: Rate | None = None,
    *,
    research: str | Research = DEFAULT_RESEARCH,
    research_speed: int | None = None,
    hashes_per_matrix: Rate = 900,
    station: str = "auto",
    icarus_delivery: bool = True,
    optimize: str = "buildings",
    budget: int | None = None,
    max_stations: int | None = None,
    warpers: str = "none",
    supply: Mapping[Item, Rate] | None = None,
    use: Iterable[Item] | Item = (),
    caps: Iterable[Item] | Item = (),
    mass_construction: int | None = None,
    pile_sorter_level: int | None = None,
    station_stacking: int | None = None,
    vertical_construction: int | None = None,
    max_lab_height: int | None = None,
    proliferator: int = 0,
    spray_target: str = "both",
    spray_mode: str = DEFAULT_SPRAY_MODE,
    spray_delivery: str = "auto",
    self_spray: bool = False,
    search: str = DEFAULT_SEARCH,
    search_budget: int = DEFAULT_SEARCH_BUDGET,
    compact: bool | str = False,
    latitude: Rate | None = None,
    pizza: bool = False,
    slices: int | None = None,
    hemisphere: str | None = None,
) -> Result:
    """Generate research-mode Matrix Lab blueprints consuming `matrices` at `rate`/min.

    Defaults to Universe Matrix (6006) at 60/min. Both Matrix Lab and
    Self-evolution Lab run at 1x research speed; proliferation adds extra
    hashes and extra lab power without accelerating matrix consumption.
    Set `icarus_delivery=False` to keep distributor boxes bot-to-bot only.
    """
    from . import science

    if type(icarus_delivery) is not bool:
        raise ValueError('icarus_delivery must be a boolean')
    if spray_mode == "speed":
        raise ValueError("research-mode labs support extra-hash proliferation only, not speedup")
    if spray_target == "outputs":
        raise ValueError("research-mode labs have no outputs to coat")
    if type(pizza) is not bool:
        raise ValueError("pizza must be a boolean")
    if not pizza and (slices is not None or hemisphere is not None):
        raise ValueError("slices and hemisphere require --pizza")
    if pizza and latitude is not None:
        raise ValueError("choose either --latitude or --pizza")
    if pizza and compact:
        raise ValueError("--pizza uses its own packing; omit --compact or --dense")
    if pizza and (spray_delivery == "belt" or warpers == "belt"):
        raise ValueError("pizza slices require station-connected layouts with no exposed service belts")
    center = planet.latitude(latitude) if latitude is not None else None
    sector = planet.pizza_spec(20 if slices is None else slices,
                               "north" if hemisphere is None else hemisphere) if pizza else None
    if type(compact) is not bool and compact != "dense":
        raise ValueError("compact must be a boolean or 'dense'")
    if optimize not in OBJECTIVES or station not in STATIONS:
        raise ValueError(f"invalid objective or station: {optimize!r}, {station!r}")
    if warpers not in WARPERS:
        raise ValueError(f"invalid warper delivery: {warpers!r}")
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
    station = _resolve_station(station, research, equipment, spray_delivery=spray_delivery,
                               warpers=warpers, max_stations=max_stations)
    if pizza and station not in STATION_SLOTS:
        raise ValueError("--pizza requires unlocked ILS or PLS stations")
    if pizza and research.limit is not None:
        budget = research.limit if budget is None else min(budget, research.limit)
    if max_stations is not None and station == "none":
        raise ValueError("a station limit requires ILS or PLS stations, not belt-only input")
    if warpers == "box" and not {86, 122} <= research.recipes:
        raise ValueError("box warper delivery requires Depot Mk.I and Logistics Distributor research")
    belt = max(equipment["belt"], key=lambda m: m.speed)

    selected = science.parse_matrices(matrices)
    level = (science.default_research_speed(research) if research_speed is None
             else science.validate_research_speed(research_speed))
    hpm = science.parse_hashes_per_matrix(hashes_per_matrix)
    recipe = science.research_recipe(selected, level, hpm)
    product = selected[0] if len(selected) == 1 else 2901
    supplies = {i: _rate(v) for i, v in _by_id(supply).items()}
    if optimize == "throughput":
        if rate is not None:
            raise ValueError("omit the target rate when optimizing throughput")
        if budget is None and not supplies and max_stations is None and not pizza:
            raise ValueError("throughput needs a station limit, building budget or at least one supply rate")
        requested = None
    else:
        requested = _rate(60 if rate is None else rate)

    policy = SprayPolicy.resolve(proliferator, spray_mode, spray_delivery, (),
                                 self_spray, station, spray_target)
    info = SearchInfo(search, search_budget)
    plans = _science_plans(recipe, policy, research, info)
    joint = _rank_warpers(station, optimize, warpers, sector)
    auto_sources = (max_stations is not None or pizza or joint) and spray_delivery == "auto"
    layouts = _Layouts(equipment, belt, station, research, optimize, info, max_lab_height,
                       max_stations, warpers, auto_sources, joint, budget, "manual", center, sector)
    rate, choice, unit, placements = _select(plans, requested, supplies, budget, layouts,
                                             rank_hashes=optimize == "throughput")
    actual, modules = _build(product, rate, choice, unit, layouts, placements)
    info.selected_modes = {s.recipe.id: s.spray for s in actual.stages if s.spray}
    if layouts.auto_sources and info.selected_modes:
        sources = {s.spray.delivery for s in actual.stages if s.spray_rate}
        if sources:
            policy = replace(policy, delivery=sources.pop() if len(sources) == 1 else "auto")
    feeds = choice.feeds if choice.feeds.total else None
    if feeds and joint and max_stations is None:
        feeds = sum((t.auto_feeds.repeated(n) for t, n in choice.runs), NO_FEEDS)
    stage = actual.stages[0]
    base_hash = rate * hpm
    effective_hash = base_hash * (stage.spray.yield_factor if stage.spray else Fraction(1))
    meta = science.Science(selected, level, hpm, base_hash, effective_hash)
    result = Result(product, rate, research, station, optimize, actual, modules, policy, info,
                    max_lab_height, max_stations, warpers, startup="manual", auto_feeds=feeds,
                    latitude=center, pizza=sector, placements=placements, science=meta)
    if compact:
        from .compactness import refine

        result = refine(result, choice, budget, dense=compact == "dense")
    if pizza and (not placements or (budget is not None and result.buildings > budget)):
        raise ValueError("pizza placements exceed the per-slice building or research limit")
    if station in STATION_SLOTS or max_stations is not None or warpers != "none" or pizza:
        flow = result.station_flow
        if flow.product_ports:
            raise ValueError("research-mode labs cannot emit product return belts")
        if (max_stations is not None or pizza) and (
            (max_stations is not None and flow.stations > max_stations)
            or flow.delivered != rate or flow.stations != choice.stations
        ):
            raise ValueError("station connections cannot sustain the selected research rate within the cap")
        if station in STATION_SLOTS and flow.delivered != rate:
            raise ValueError("station feeds cannot sustain the selected research rate")
        if joint:
            manual = sum(h.repeat for h in flow.hubs if h.warpers == "belt")
            if manual + choice.feeds.exposed != choice.open_inlets:
                raise ValueError("automatic tank connections differ from the selected service counts")
        if warpers != "none":
            for hub in flow.hubs:
                if hub.kind == "ils" and (hub.warpers == "none" or warpers not in ("auto", hub.warpers)):
                    raise ValueError("a placed ILS is missing the requested warper service")
    return _finish_boxes(result, icarus_delivery)


def _photon_plans(lenses: str, policy: SprayPolicy, research: Research, info: SearchInfo) -> Iterable[Plan]:
    """Yield unit (1 Critical Photon/min) plans for Ray Receiver generation."""
    from . import photons

    if not policy.tier:
        candidates = (None,)
    elif lenses == "none":
        if policy.target == "auto":
            candidates = (None,)
        else:
            candidates = (Spray(policy.tier, "off", policy.delivery, policy.self_spray, target="outputs"),)
    elif policy.target == "outputs":
        candidates = (Spray(policy.tier, "off", policy.delivery, policy.self_spray, target="outputs"),)
    elif policy.target == "auto":
        candidates = (Spray(policy.tier, "speed", policy.delivery, policy.self_spray, target="inputs"), None)
    else:
        candidates = (Spray(policy.tier, "speed", policy.delivery, policy.self_spray, target=policy.target),)

    info.graphs = 1
    for spray in candidates:
        if info.evaluated >= info.budget:
            info.truncated = True
            return
        info.evaluated += 1
        recipe = photons.photon_recipe(lenses, spray)
        if spray is not None:
            validate_spray(recipe, spray, research)
        cycles = Fraction(1, recipe.outputs[1208])
        stage = Stage(recipe, cycles, spray)
        imports = {i: n * cycles for i, n in recipe.inputs.items()}
        if spray is not None and (cans := stage.spray_rate):
            imports[spray.item] = imports.get(spray.item, Fraction(0)) + cans
        yield Plan((stage,), imports, {}, (0,))


def _generate_photons(
    rate: Rate | None, *, research: Research, lenses: str, inputs: str | int,
    imports: Iterable[Item] | Item, supply: Mapping[Item, Rate] | None,
    recipes: Mapping[Item, int] | None, startup: str, station: str, optimize: str,
    budget: int | None, max_stations: int | None, warpers: str,
    equipment: dict[str, list[Machine]], belt: Machine, max_lab_height: int,
    proliferator: int, spray_target: str, spray_mode: str, spray_delivery: str,
    spray_recipes: Iterable[int] | int, self_spray: bool, search: str, search_budget: int,
    compact: bool | str, center: planet.Latitude | None, sector: planet.Pizza | None,
    polar: bool, hemisphere: str | None,
) -> Result:
    """Generate Ray Receiver Critical Photon blueprints (equatorial, latitude, pizza, or polar)."""
    from . import photons

    if inputs != "direct" or tuple(_ids(imports)) or _by_id(recipes) or startup != "manual":
        raise ValueError("Critical Photon generation uses Ray Receivers and imports lenses externally")
    if spray_recipes:
        raise ValueError("Critical Photon generation does not use crafting recipe IDs; omit --spray-recipe")
    lens_mode = photons.resolve_lenses(lenses, research)
    if lens_mode != "none" and spray_mode == "extra":
        raise ValueError("ray receiver lenses use speedup proliferation only, not extra products")
    if lens_mode == "none" and spray_target == "inputs":
        raise ValueError("lens-free ray receivers have no lens input to coat")

    supplies = {i: _rate(v) for i, v in _by_id(supply).items()}
    if optimize == "throughput":
        if rate is not None:
            raise ValueError("omit the target rate when optimizing throughput")
        if budget is None and not supplies and max_stations is None and not sector and not polar:
            raise ValueError("throughput needs a station limit, building budget, supply rate, pizza or polar mode")
        requested = None
    else:
        requested = _rate(60 if rate is None else rate)

    policy = SprayPolicy.resolve(proliferator, spray_mode, spray_delivery, (),
                                 self_spray, station, spray_target)
    info = SearchInfo(search, search_budget)

    if polar:
        from . import polar as polar_mod

        auto_sources = spray_delivery == "auto"
        plan = polar_mod.solve(
            lens_mode, research, belt, equipment["sorter"], station,
            hemisphere="north" if hemisphere is None else hemisphere,
            requested=requested, supplies=supplies, budget=budget,
            max_stations=max_stations, objective=optimize,
            spray_policy=policy, warpers=warpers,
            auto_sources=auto_sources, auto_warpers=False,
        )
        stage = plan.stage
        info.graphs = info.evaluated = info.feasible = 1
        info.selected_modes = {0: stage.spray} if stage.spray else {}
        ext = {i: n * stage.cycles for i, n in stage.inputs.items()}
        if stage.spray is not None and (cans := stage.spray_rate):
            ext[stage.spray.item] = ext.get(stage.spray.item, Fraction(0)) + cans
        actual = Plan((stage,), ext, {}, (0,))
        total_cap = sum(r.row.capacity for r in plan.rings)
        modules = []
        for ring in plan.rings:
            ring_cycles = stage.cycles * (ring.row.capacity / total_cap)
            ring_spray = _delivered(stage, ring.delivery).spray
            ring_stage = Stage(stage.recipe, ring_cycles, ring_spray)
            ring_power = _base_power(ring.row.counts)
            if ring_spray and ring_spray.needs_supply(stage.recipe):
                ring_power += research.upgrades.spray_power_extra(
                    ring.row.counts, station, ring_spray, sorter=ring.sorter,
                    output_coaters=ring.row.output_coaters, output_sorter=MACHINES[2011],
                )
            modules.append(Module(
                (ring_stage,), photons.RAY_RECEIVER, belt, ring.sorter,
                ring.receivers, 1, ring.row, 1208, ring_power, "polar",
                array_lines=ring.arms, segments=None,
            ))
        if auto_sources and stage.spray is not None:
            sources = {m.stage.spray.delivery for m in modules if m.stage.spray_rate}
            if sources:
                policy = replace(policy, delivery=sources.pop() if len(sources) == 1 else "auto")
        feeds = plan.auto_feeds if plan.auto_feeds and plan.auto_feeds.total else None
        receivers = sum(m.count for m in modules)
        rate_per, mw_per = photons.receiver_rate(lens_mode, stage.spray)
        lens_item = photons.LENS_ITEMS.get(lens_mode)
        lens_rate = Fraction(0) if lens_item is None else stage.cycles
        meta = photons.Photons(lens_mode, lens_item, receivers, rate_per, mw_per,
                               mw_per * receivers, lens_rate)
        result = Result(1208, plan.rate, research, station, optimize, actual, tuple(modules),
                        policy, info, max_lab_height, max_stations, warpers, startup="manual",
                        auto_feeds=feeds, placements=plan.rings, photons=meta, polar=plan.spec)
        if budget is not None and result.buildings > budget:
            raise ValueError("polar rings exceed the building or research limit")
        if any(m.row.ports for m in modules):
            raise ValueError("polar rings cannot contain exposed service belts")
        flow = result.station_flow
        if (max_stations is not None and flow.stations > max_stations) or flow.returned != plan.rate:
            raise ValueError("polar station connections cannot sustain the selected photon rate within the cap")
        if warpers != "none":
            for hub in flow.hubs:
                if hub.kind == "ils" and (hub.warpers == "none" or warpers not in ("auto", hub.warpers)):
                    raise ValueError("a placed polar ILS is missing the requested warper service")
        return result

    plans = _photon_plans(lens_mode, policy, research, info)
    joint = _rank_warpers(station, optimize, warpers, sector)
    auto_sources = (max_stations is not None or sector is not None or joint) and spray_delivery == "auto"
    layouts = _Layouts(equipment, belt, station, research, optimize, info, max_lab_height,
                       max_stations, warpers, auto_sources, joint, budget, "manual",
                       center, sector, lenses=lens_mode)
    rate, choice, unit, placements = _select(plans, requested, supplies, budget, layouts)
    actual, modules = _build(1208, rate, choice, unit, layouts, placements)
    info.selected_modes = {s.recipe.id: s.spray for s in actual.stages if s.spray}
    if layouts.auto_sources and info.selected_modes:
        sources = {s.spray.delivery for s in actual.stages if s.spray_rate}
        if sources:
            policy = replace(policy, delivery=sources.pop() if len(sources) == 1 else "auto")
    feeds = choice.feeds if choice.feeds.total else None
    if feeds and joint and max_stations is None:
        feeds = sum((t.auto_feeds.repeated(n) for t, n in choice.runs), NO_FEEDS)
    stage = actual.stages[0]
    receivers = sum(m.count * m.repeat for m in modules)
    rate_per, mw_per = photons.receiver_rate(lens_mode, stage.spray)
    lens_item = photons.LENS_ITEMS.get(lens_mode)
    lens_rate = Fraction(0) if lens_item is None else stage.cycles
    meta = photons.Photons(lens_mode, lens_item, receivers, rate_per, mw_per,
                           mw_per * receivers, lens_rate)
    result = Result(1208, rate, research, station, optimize, actual, modules, policy, info,
                    max_lab_height, max_stations, warpers, startup="manual", auto_feeds=feeds,
                    latitude=center, pizza=sector, placements=placements, photons=meta)
    if compact:
        from .compactness import refine

        result = refine(result, choice, budget, dense=compact == "dense")
    if sector is not None and (not placements or (budget is not None and result.buildings > budget)):
        raise ValueError("pizza placements exceed the per-slice building or research limit")
    if max_stations is not None or warpers != "none" or sector is not None:
        flow = result.station_flow
        if (max_stations is not None or sector is not None) and (
            (max_stations is not None and flow.stations > max_stations)
            or flow.returned != rate or flow.stations != choice.stations
        ):
            raise ValueError("station connections cannot sustain the selected photon rate within the cap")
        if joint:
            manual = sum(h.repeat for h in flow.hubs if h.warpers == "belt")
            if manual + choice.feeds.exposed != choice.open_inlets:
                raise ValueError("automatic tank connections differ from the selected service counts")
        if warpers != "none":
            for hub in flow.hubs:
                if hub.kind == "ils" and (hub.warpers == "none" or warpers not in ("auto", hub.warpers)):
                    raise ValueError("a placed ILS is missing the requested warper service")
    return result
