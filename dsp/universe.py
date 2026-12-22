"""Universe Matrix arrays with two station heads and up to three banks.

The western hub feeds three northern lanes per bank and collects the product.
The eastern hub feeds the other three; its outward face remains available for
services. Only the selected array expands the long runs and vertical stacks.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from itertools import count

from . import arrays, layout, universe_bank, universe_services
from ._fanout import Lane, _trace
from ._row_rates import Limits
from .catalog import MACHINES, Machine, Recipe
from .chain import Stage
from .codec import Building
from .packing import MAX_HEIGHT, MAX_WIDTH
from .planet import Latitude, scale_range
from .proliferation import Spray
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import belt_path

_HUB = {"ils": 2104, "pls": 2103}
_APPROACH = 16  # handoff just beyond the coater on either end


@dataclass(frozen=True, slots=True)
class _Request:
    recipe: Recipe
    machine: Machine
    belt: Machine
    sorter: Machine
    station: str
    spray: Spray | None
    upgrades: Upgrades
    warpers: str
    items: tuple[int, ...]  # three from west, three from east, one return


# Outward ground waypoints after each native two-node station mouth. Each
# approach turns on its own column. Rotate these same local sockets 180° for
# the east station; there is no reflection of sorter or belt directions.
_CENTER = ((9, (4, -1), (6, -1)), (10, (4, 0), (5, 0)), (11, (4, 1)), (0, (1, 4)))
_NORTH = ((1, (0, 4)), (2, (-1, 4)), (3, (-4, 1)), (4, (-4, 0), (-5, 0)))
_SOUTH = ((5, (-4, -1)), (6, (-1, -4)), (7, (0, -4)), (8, (1, -4)))


@lru_cache(maxsize=16)
def _leads(y: int) -> tuple[Lane, ...]:
    """Seven paths in bank order, anchored at their respective station."""
    if y > 0:
        west, east = _NORTH, _SOUTH[1:]
    elif y < 0:
        west, east = _SOUTH, ((0, (1, 4)), *_NORTH[:2])
    else:
        west, east = _CENTER, _CENTER[:3]
    lanes = []
    routes = (*west[:3], *east, west[3])
    for offset, (port, *points) in zip(universe_bank.Bank.ys, routes, strict=True):
        direction = 1 if offset > 0 else -1
        row = direction * (y + offset)
        lanes.append(_trace(port, direction, (*points, (points[-1][0], row), (_APPROACH, row))))
    return tuple(lanes)


@dataclass(frozen=True, slots=True)
class _Head:
    bank: universe_bank.Bank
    centers: tuple[int, ...]
    span: int  # station-to-station distance
    service: universe_services.Service
    left: int
    bottom: int
    width: int
    height: int
    counts: dict[int, int]  # excludes vertical lab layers only

    @property
    def poles(self):
        return _poles(self.centers, self.span)


def _poles(centers, span):
    return tuple(site for y in centers for site in ((7, y + 1), (span - 7, y - 1)))


def _head(req: _Request, bank: universe_bank.Bank, centers: tuple[int, ...]) -> _Head | None:
    span = bank.span + 2 * _APPROACH
    west, east = [], []
    leads = 0
    for y in centers:
        for lane, item in zip(_leads(y), req.items, strict=True):
            incoming = item in req.recipe.inputs
            (west if lane.y > y else east).append((lane.y, item, incoming))
            leads += len(lane.lead)
    north, south = max(centers) + 7, min(centers) - 5
    try:
        service = universe_services.plan(
            req.spray, req.belt, req.sorter, station=req.station, upgrades=req.upgrades,
            west=(0, 0), east=(span, 0), west_bus=11, east_bus=span - 11,
            west_lanes=tuple(west), east_lanes=tuple(east), north=north, south=south,
            towers=_poles(centers, span), warpers=req.warpers, west_free=7 if min(centers) == 0 else None,
        )
    except ValueError:
        return None  # Other fan sizes or conventional rows can still work.
    # Pitch must clear the eastern hub of this stamp and the western hub of
    # its neighbour, not merely the two hubs inside this stamp.
    pitch = STATION_PITCH[req.station]
    left, bottom = min(-5, service.left), min(south, service.bottom)
    width = max(span + pitch, max(span + 5, service.right) - left)
    height = max(pitch, max(north + 1, service.top) - bottom)
    if width > MAX_WIDTH or height > MAX_HEIGHT:
        return None
    n = len(centers)
    counts = Counter({_HUB[req.station]: 2, 2201: n * (2 + len(bank.towers)),
                      req.sorter.id: n * 7 * bank.bases,
                      req.belt.id: leads + n * sum(bank.lengths)})
    counts.update(service.counts)
    return _Head(bank, centers, span, service, left, bottom, width, height, dict(counts))


@lru_cache(maxsize=512)
def _may_fit(latitude, station, span, width, south, north):
    """Necessary bounds from fixed centres, scale limits and repeated hub chords."""
    from .lat_layout import hubs_clear

    # Every invariant record centre lies in [south, north]. Adding more
    # records outside that span can only widen the encoded height around the
    # midpoint, moving both extreme rows farther towards the band edges.
    height = north - south + 1
    first = latitude.row - height // 2
    last = latitude.row + (height - 1) // 2
    half = latitude.cells // 2
    if span + 7 > half or first < latitude.min_row or last > latitude.max_row:
        return False
    narrow, wide = scale_range(first, last, latitude.segments)
    if narrow < 0.845 or wide > 1.14:
        return False
    # Any legal origin keeps [south, north] inside the band; test repeated
    # station chords at the closest possible hub row to the equator.
    y = max(latitude.min_row - south, min(0, latitude.max_row - north))
    hub = _HUB[station], 0, y, latitude.segments
    if width >= half:
        # A legal occupied envelope is at most half a parallel wide, so the
        # fitter cannot increase an already-half-or-wider repeat pitch.
        return all(hubs_clear(hub, (hub[0], dx, y, hub[3])) for dx in (width - span, width, width + span))
    if width + span >= half:
        # Increasing pitch up to half moves width + span closer to a full
        # turn, only shortening the wrapped west-to-east hub chord.
        return hubs_clear(hub, (hub[0], width + span, y, hub[3]))
    return True


@dataclass(frozen=True, slots=True)
class Candidate:
    estimate: layout.Estimate
    lab_layers: tuple[int, ...]
    _req: _Request
    _head: _Head
    warpers_fitted = True

    @property
    def arms(self) -> int:
        return len(self._head.centers)

    @property
    def count(self) -> int:
        return self.estimate.counts[self._req.machine.id]

    @property
    def open_warpers(self) -> int:
        return self._head.service.open_warpers

    @property
    def hub_span(self) -> int:
        return self._head.span

    def may_fit(self, latitude: Latitude) -> bool:
        """Necessary bounds from fixed hulls, lanes and service records."""
        centers = self._head.centers
        low, high = self._head.service.fixed_rows
        return _may_fit(latitude, self._req.station, self.hub_span, self.estimate.width,
                        min(min(centers) - 5, low), max(max(centers) + 7, high))

    def _station(self, east: bool) -> Building:
        req, head = self._req, self._head
        ports = {}
        for y in head.centers:
            for lane, item in zip(_leads(y), req.items, strict=True):
                if (lane.y < y) == east:
                    ports[lane.port] = item if item in req.recipe.inputs else 0
        demand = req.items[3:6] if east else req.items[:3]
        supply = [] if east else [req.items[-1]]
        params = station_params(req.station, list(demand), supply, ports, output_stack=req.upgrades.station_stack)
        station = MACHINES[_HUB[req.station]]
        return Building(station.id, station.model, head.span if east else 0, 0, params=params)

    def row(self) -> layout.Row:
        req, head = self._req, self._head
        bank, estimate = head.bank, self.estimate
        buildings = [self._station(False), self._station(True)]
        buildings.extend(Building(2201, MACHINES[2201].model, x, y) for x, y in head.poles)
        stage = Stage(req.recipe, estimate.capacity / self.arms, req.spray)
        paths = bank.paths
        for i, y in enumerate(head.centers):
            indices = []
            for lane, item, run in zip(_leads(y), req.items, paths, strict=True):
                incoming = item in req.recipe.inputs
                east = lane.y < y
                dx = head.span if east else 0
                lead = [(dx + u, v, z) for u, v, z in lane.lead]
                line = [(_APPROACH + u, y + v, z) for u, v, z in run]
                path = lead + line if incoming else line + lead[::-1]
                first, _ = belt_path(buildings, req.belt, path, item, incoming, int(east), lane.port)
                start = first + len(lead) if incoming else first
                indices.append(range(start, start + len(run)))
            layers = self.lab_layers[i * bank.bases:(i + 1) * bank.bases]
            bank.append_to(buildings, _APPROACH, y, stage, req.machine, req.sorter, layers, indices)
        ports = arrays.finish(buildings, head.service, (), (), head.left, head.bottom)
        return layout.Row(estimate.width, estimate.height, estimate.capacity, estimate.counts.copy(),
                          buildings, ports, output_coaters=estimate.output_coaters)

    def compact_rows(self) -> Iterator[layout.Row]:
        """Tighten paired tower spacing and the gap between complete banks."""
        bank = universe_bank.geometry(self._head.bank.bases, dense=True)
        for pitch in (13, 14, 15):
            centers = tuple(pitch if y > 0 else -pitch if y < 0 else 0 for y in self._head.centers)
            head = _head(self._req, bank, centers)
            if head is not None:
                yield _candidate(self._req, head, self.lab_layers, self.estimate.capacity).row()
            if self.arms == 1:
                break


def _candidate(req, head, layers, capacity):
    counts = head.counts | {req.machine.id: sum(layers)}
    estimate = layout.Estimate(head.width, head.height, capacity, counts,
                               output_coaters=head.service.output_coaters)
    return Candidate(estimate, layers, req, head)


def _limits(req: _Request) -> Limits:
    """One cycle takes one of each matrix and one Antimatter. Every base
    has six individual pickups but shares one product belt with its bank.
    """
    u = req.upgrades
    speed = req.machine.speed * (req.spray.speed_factor if req.spray else 1)
    output = req.spray.yield_factor if req.spray else Fraction(1)
    arms = min(u.sorter_rate(req.sorter, 3, req.station, True),
               u.sorter_rate(req.sorter, 1, req.station, False) / output)
    belts = min(u.belt_rate(req.belt, req.sorter, req.station, True),
                u.belt_rate(req.belt, req.sorter, req.station, False) / output)
    return Limits(60 * speed / req.recipe.seconds, 60 * arms, 60 * belts)


def _variants(req, bank, pitch, limits, height, cost, limit):
    for centers in ((0,), (0, pitch), (0, pitch, -pitch)):
        n = len(centers)
        head = _head(req, bank, centers)
        if head is None:
            continue
        available = limits
        if cost and head.service.max_rate is not None:
            cap = head.service.max_rate / (cost * n)
            available = replace(limits, shared=min(limits.shared, cap))
        fixed = sum(head.counts.values())
        for layers, rate in available.stacks(bank.bases, height):
            profile = layers * n
            if limit is not None and fixed + sum(profile) > limit:
                break
            yield _candidate(req, head, profile, rate * n)


def candidates(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, station: str, *,
               spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
               max_lab_height: int | None = None, warpers: str = "none",
               limit: int | None = None, centered: bool = False) -> Iterator[Candidate]:
    """Price the two heads, complete banks and all serviced layers before selection."""
    if recipe.id != 75 or machine.kind != "lab" or station not in _HUB:
        return
    height = upgrades.lab_cap if max_lab_height is None else max_lab_height
    if type(height) is not int or not 1 <= height <= upgrades.lab_cap:
        raise ValueError(f"maximum lab height must be between 1 and {upgrades.lab_cap}")
    req = _Request(recipe, machine, belt, sorter, station, spray, upgrades, warpers,
                   (*recipe.inputs, *recipe.outputs))
    cost = spray.per_cycle(recipe) if spray else 0
    limits = _limits(req)
    max_span = MAX_WIDTH - 2 * _APPROACH - STATION_PITCH[station]
    for bases in count(1):
        if (bases - 1) * min(limits.machine * height, limits.base) >= limits.shared:
            break
        bank = universe_bank.geometry(bases)
        if bank.span <= max_span:
            yield from _variants(req, bank, 16, limits, height, cost, limit)
            if limit is None and not centered:
                continue
        # Under hard space or facility limits the shorter runs may be the
        # only way to achieve a rate. Compare them before the optional shape
        # pass, so that --dense and --compact never change production.
        tight = universe_bank.geometry(bases, dense=True)
        if tight.span > max_span:
            break
        yield from _variants(req, tight, 13, limits, height, cost, limit)
