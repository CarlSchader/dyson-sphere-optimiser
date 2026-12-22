"""Bind independent refinery return loops to cargo ports or loose belts.

The temporary starter is a *fourth* inlet on the head, never a steady
import. Each loop has its own gross and recycle belts and priority splitter;
only the overflow of that splitter is routed back to logistics.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from . import arrays, layout, refinery, refinery_spray, warpers
from ._fanout import Arm, Cell, Fanout, Lane, _trace
from .array_spray import Delivery
from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine
from .chain import Stage
from .codec import Building
from .compact_arrays import _bend
from .packing import MAX_HEIGHT, MAX_WIDTH, startup_port
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

_HUB = {"ils": 2104, "pls": 2103}


@dataclass(frozen=True, slots=True)
class _Request:
    stage: Stage
    machine: Machine
    belt: Machine
    sorter: Machine
    station: str
    upgrades: Upgrades
    startup: str
    warpers: str

    @property
    def spray(self):
        spray = self.stage.spray
        return spray if spray and spray.needs_supply(self.stage.recipe) else None


def _centre(y: int):
    """Nonintersecting bends from three east sockets and optional north socket."""
    if y == -3:
        return 9, ((4, -1), (4, -3))
    if y == -2:
        return 10, ((4, 0), (5, 0), (5, -2))
    return 11, ((4, 1), (4, y))


def _strip(bank: refinery.Bank) -> tuple[int, int]:
    # The single-pass splitter projects farther north than the cargo lanes.
    # Beyond the first pass the outermost cells are just the poles at y=+4
    # and the belts at y=-3. Adjacent folded strips can continue that pitch.
    if bank._folds > 1:
        return -3, 8 * bank._folds - 3
    return bank.bottom, bank.top


def _fanouts(req: _Request, bank: refinery.Bank, size: int) -> Iterator[Fanout]:
    """Try all north/south splits of equal east-facing banks on the hub."""
    hub = req.station != "none"
    start = (16 if hub else 6) if req.spray else (10 if hub else 0)
    bottom, top = _strip(bank)
    pitch = top - bottom
    if not hub:
        lanes = tuple(Lane(-1, tuple((x, y, 0) for x in range(start)), y) for y in bank.ys)
        arm = Arm(start, 0, 1, lanes, (start + 2, 0))
        yield Fanout((arm,), frozenset(), frozenset())
        return
    # The station seed is drawn transiently from the same supply slot. A
    # loose seed instead begins outside the fan on an open approach.
    seeded = req.startup == "station"
    n = 4 if seeded else 3
    north = tuple(range(int(seeded), 6))
    south = tuple(range(8, 2, -1))
    for above in range(size):
        below = size - above - 1
        if above * n > len(north) or below * n > len(south):
            continue
        arms = []
        for row in range(-below, above + 1):
            y = row * pitch
            ports = north if row > 0 else south
            lo = (abs(row) - 1) * n
            group = ports[lo:lo + n]
            sockets = iter(group) if row > 0 else reversed(group)
            lanes = []
            for i, dy in enumerate(bank.ys):
                if i == bank.seed and not seeded:
                    lead = tuple((x, y + dy, 0) for x in range(9, start))
                    lanes.append(Lane(-1, lead, y + dy))
                    continue
                if row:
                    port = next(sockets)
                    turns = _bend(port, y + dy)
                elif seeded and dy == 5:
                    port, turns = 0, _bend(0, dy)
                else:
                    port, turns = _centre(dy)
                lanes.append(_trace(port, 1, (*turns, (start, y + dy))))
            arms.append(Arm(start, y, 1, tuple(lanes), (7, y)))
        spokes = [lane for a in arms for lane in a.lanes if lane.port >= 0]
        used = frozenset(lane.port for lane in spokes)
        cells = [a.tower for a in arms]
        cells.extend((x, y) for lane in spokes for x, y, _ in lane.lead[2:])
        if len(used) == len(spokes) and len(set(cells)) == len(cells):
            yield Fanout(tuple(arms), used, frozenset(cells))


@dataclass(frozen=True, slots=True)
class _Head:
    fan: Fanout
    poles: tuple[Cell, ...]
    paint: tuple[bool, ...]
    reuse: int | None
    source: Delivery | None
    feeds: tuple[warpers.Feed, ...]
    stock: tuple[Cell, ...]
    counts: dict[int, int]
    left: int
    bottom: int
    right: int
    top: int


def _heads(req: _Request, bank: refinery.Bank, size: int) -> Iterator[_Head]:
    """Reserve approaches, warp service and at most one common spray source."""
    stage, spray, station = req.stage, req.spray, req.station
    paint = tuple(bool(spray and i != bank.seed and spray.coats(stage.recipe, item, demand=d))
                  for i, (item, d) in enumerate(zip(bank.items, bank.demand)))
    hub = station != "none"
    pitch = STATION_PITCH.get(station, 0)
    for fan in _fanouts(req, bank, size):
        arms = fan.arms
        bottom, top = _strip(bank)
        low, high = arms[0].y + bottom, arms[-1].y + top
        poles = [a.tower for a in arms] if hub else []
        # Bridge long gaps between parallel folded banks, clear of every
        # horizontal run and the vertical coater supply.
        for a, b in pairwise(arms):
            y = a.y
            while b.y - y > 17:
                y += min(14, (b.y - y) // 2)
                poles.append((7, y))
        if any(p in fan.occupied for p in poles[size:]):
            continue
        reuse = None
        if spray and spray.delivery == station:
            slots = set(bank.items) | {spray.item}
            if req.warpers == "ils" and station == "ils":
                slots.add(1210)
            if len(slots) <= STATION_SLOTS[station]:
                priority = (2, 1, 0) if req.warpers == "box" else (1, 2, 0)
                for p in priority:
                    x = -2 if p == 2 else 1 - p
                    if p not in fan.ports and not any(i == x and j >= 4 for i, j in fan.occupied):
                        reuse = p
                        break
        service = bank.items, req.warpers, req.belt, req.sorter
        first = arrays._warpers(fan, reuse, station, spray, None, *service)
        if first is None:
            continue
        source = None
        if spray:
            buses = []
            ys = [lane.y for a in arms for lane, coated in zip(a.lanes, paint) if coated]
            if ys:
                buses.append((11 if hub else 2, min(ys), max(ys)))
            if bank.recoat:
                buses.append((arms[0].x + 9, arms[0].y + 2, arms[-1].y + 2))
            # The west service strip clears the splitter, not the remote
            # folded production runs. A lone recycle bus starts farther east.
            crest = arms[-1].y + 6 if ys else high - 1
            clear = max([crest] + [feed.top - 1 for feed in first[0]])
            anchors = tuple(poles) + tuple((a.x + 2, a.y) for a in arms)
            try:
                source = refinery_spray.delivery(
                    spray, req.belt, req.sorter, station=station, reuse_port=reuse,
                    buses=tuple(buses), towers=anchors,
                    clear_y=clear, bottom=low, upgrades=req.upgrades,
                )
            except ValueError:
                continue
        fitted = arrays._warpers(fan, reuse, station, spray, source, *service)
        if fitted is None:
            continue
        feeds, stock = fitted
        left = min(-5, min(x for x, y in fan.occupied)) if hub else 0
        right = pitch - 5 if hub else 0
        counts = Counter({req.belt.id: sum(len(l.lead) for a in arms for l in a.lanes)})
        if hub:
            counts[_HUB[station]] = 1
            counts[2201] = len(poles)
        if any(paint):
            counts[2313] = size * sum(paint)
        for extra in (source, *feeds):
            if extra:
                counts.update(extra.counts)
                left, low = min(left, extra.left), min(low, extra.bottom)
                right, high = max(right, extra.right), max(high, extra.top)
        high = max(high, low + pitch)
        if high - low <= MAX_HEIGHT:
            yield _Head(fan, tuple(poles), paint, reuse, source, feeds, stock,
                        dict(counts), left, low, right, high)


@dataclass(frozen=True, slots=True)
class Candidate:
    estimate: layout.Estimate
    _request: _Request
    _bank: refinery.Bank
    _head: _Head
    warpers_fitted = True
    lab_layers = ()

    @property
    def open_warpers(self) -> int:
        return sum(feed.depot is None for feed in self._head.feeds)

    @property
    def arms(self) -> int:
        return len(self._head.fan.arms)

    @property
    def count(self) -> int:
        return self.arms * self._bank.count

    def _station(self):
        head, bank, req = self._head, self._bank, self._request
        # A starter is a one-time *outgoing* belt bound to the existing
        # feedback product's SUPPLY slot, never a demand for steady input.
        requested = list(req.stage.inputs)
        bindings = {lane.port: item if demand else 0 for a in head.fan.arms
                    for item, demand, lane in zip(bank.items, bank.demand, a.lanes)
                    if lane.port != -1}
        if head.reuse is not None:
            bindings[head.reuse] = req.spray.item
            if req.spray.item not in requested:
                requested.append(req.spray.item)
        settings = station_params(req.station, requested, list(req.stage.outputs), bindings,
                                  output_stack=req.upgrades.station_stack)
        station = MACHINES[_HUB[req.station]]
        return Building(station.id, station.model, 0, 0, params=settings)

    def row(self) -> layout.Row:
        head, bank, req = self._head, self._bank, self._request
        buildings = [self._station()] if req.station != "none" else []
        buildings.extend(Building(2201, MACHINES[2201].model, x, y) for x, y in head.poles)
        ports = []
        for arm in head.fan.arms:
            indices = []
            for i, lane in enumerate(arm.lanes):
                item, incoming = bank.items[i], bank.demand[i]
                path = list(lane.lead)
                path.extend((arm.x + x, arm.y + y, z) for x, y, z in bank.paths[i])
                if not incoming:
                    path.reverse()
                first, edge = belt_path(buildings, req.belt, path, item, incoming,
                                        0 if lane.port >= 0 else -1, lane.port)
                if incoming:
                    indices.append(tuple(range(first + len(lane.lead), first + len(path))))
                else:
                    indices.append(tuple(reversed(range(first, first + len(bank.paths[i])))))
                if lane.port < 0:
                    x, y = edge.x - head.left, edge.y - head.bottom
                    if i == bank.seed:
                        ports.append(startup_port(x, y, item, edge.yaw))
                    else:
                        label = "input" if incoming else "output"
                        ports.append(f"west {label} ({x},{y}): {ITEMS[item]} [{item}]")
                if head.paint[i]:
                    buildings.append(coater(12 if req.station != "none" else 3, lane.y))
            bank.append_to(buildings, arm.x, arm.y, 1, tuple(indices))
        ports.extend(arrays.finish(buildings, head.source, head.feeds, head.stock,
                                   head.left, head.bottom))
        e = self.estimate
        return layout.Row(e.width, e.height, e.capacity, e.counts.copy(), buildings, tuple(ports),
                          output_coaters=e.output_coaters)

    def compact_rows(self) -> Iterator[layout.Row]:
        """Keep every loop, machine, service and rate; try shorter bank runs."""
        for folds in (1, 2, 3):
            for c in _options(self._request, (self.arms,), dense=True, folds=folds,
                              length=self._bank.count):
                if c.estimate.capacity >= self.estimate.capacity:
                    yield c.row()


def _options(req, sizes, *, dense, folds=1, length=None):
    stage = req.stage
    banks = refinery.banks(stage, req.machine, req.belt, req.sorter, req.station,
                           upgrades=req.upgrades, startup=req.startup, dense=dense,
                           folds=folds, length=length)
    heads = None
    spray_cost = req.spray.per_cycle(stage.recipe) if req.spray else None
    for bank in banks:
        if heads is None:
            heads = tuple(h for size in sizes for h in _heads(req, bank, size))
        for head in heads:
            size = len(head.fan.arms)
            start = head.fan.arms[0].x
            width = max(head.right, start + bank.width) - head.left
            if width > MAX_WIDTH:
                continue
            counts = head.counts.copy()
            for item, n in bank.counts.items():
                counts[item] = counts.get(item, 0) + n * size
            counts[req.belt.id] += size * sum(map(len, bank.paths))
            capacity = bank.capacity * size
            if head.source:
                capacity = min(capacity, head.source.max_rate / spray_cost)
            outputs = bank.output_coaters + sum(flag and not demand
                                               for flag, demand in zip(head.paint, bank.demand))
            estimate = layout.Estimate(width, head.top - head.bottom, capacity, counts,
                                       output_coaters=size * outputs)
            yield Candidate(estimate, req, bank, head)


def candidates(stage: Stage, machine: Machine, belt: Machine, sorter: Machine, station: str, *,
               upgrades: Upgrades = Upgrades(), startup: str = "manual", warpers: str = "none",
               limit: int | None = None, multi: bool = False) -> Iterator[Candidate]:
    """One exposed/ordinary loop, or parallel loops sharing a capped hub."""
    req = _Request(stage, machine, belt, sorter, station, upgrades, startup, warpers)
    if station != "none" and station not in _HUB:
        raise ValueError("expected a concrete station kind")
    maximum = (3 if startup == "station" else 4) if multi and station != "none" else 1
    for dense in (False, True):
        for candidate in _options(req, range(1, maximum + 1), dense=dense):
            if limit is None or sum(candidate.estimate.counts.values()) <= limit:
                yield candidate
