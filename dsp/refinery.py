"""Powered positive-return refinery banks, in an outbound local frame.

The two southern belts carry the independent commodities. The northern
belts always carry the *same* product in opposite directions at different
rates. A priority splitter sends gross discharge back to the inputs before
any surplus can leave. A separate, optional priority merger admits seed
only onto that return; there is no path from the seed to the export belt
that bypasses production.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache

from . import folds as serpentine
from . import layout, splitters
from .catalog import MACHINES, Machine
from .chain import Stage
from .codec import Building
from .upgrades import Upgrades
from .wiring import Point, coater, emit_belt

_SPLIT = (5, 5)
_MERGE = (5, 2)
_FIRST = 14  # leaves a straight return-coating corridor before the first arm
_MAX_WIDTH = 456  # leave room for the logistics head inside a 480-cell stamp
_POLE = MACHINES[2201]


@lru_cache(maxsize=384)
def _strips(count: int, pitch: int, folds: int):
    """Lay the four real machine lines in order, then snake them together.

    The first refinery is always at x=14. For three passes the middle
    pass is one machine shorter than the first, leaving clearance for
    the west hairpin past both the splitter and the raised supply line.
    """
    if folds == 1:
        sizes = (count,)
    elif folds == 2:
        sizes = ((count + 1) // 2, count // 2)
    else:
        n = count // 3
        sizes = (n + 1, n, count - 2 * n - 1)
    poses = []
    towers = [(2, 0)]
    legs = []
    x = _FIRST - 4
    for i, size in enumerate(sizes):
        d = -1 if i % 2 else 1
        y = 8 * i
        span = (size - 1) * pitch + 8
        legs.append(serpentine._Pass(x, y, d, span, (span - 4,) * 4))
        for j in range(size):
            u = x + d * (4 + j * pitch)
            poses.append((u, y, d))
            # Dense strips have no room for a pole between refineries.
            towers.append((u, y + 4) if pitch == 6 else (u - d * 4, y))
        x += d * span
    ys = (-3, -2, 2, 3)
    tracks = tuple(tuple((u, v, 0) for u, v in serpentine._path(tuple(legs), j, ys, 1))
                   for j in range(4))
    width = max(max(u for u, _, _ in poses) + 4,
                max(u for path in tracks for u, _, _ in path) + 1)
    return tuple(poses), tuple(towers), tracks, width


@lru_cache(maxsize=512)
def _tracks(count: int, pitch: int, folds: int, seeded: bool):
    """External paths (outward), gross (west), return (east), merger bridge."""
    def west(center):
        return (*((x, center[1], 0) for x in range(4)), *reversed(splitters.mouth(center, 3)))

    _, _, strips, _ = _strips(count, pitch, folds)
    outside = list(strips[:2])
    if seeded:
        outside.append(west(_MERGE))
    outside.append(west(_SPLIT))
    gross = (*reversed(strips[3][9:]), (9, 4, 0), (9, 5, 0), (8, 5, 0),
             (7, 5, 0), *reversed(splitters.mouth(_SPLIT, 1)))
    if seeded:
        bridge = (*splitters.mouth(_SPLIT, 2), *reversed(splitters.mouth(_MERGE, 0)))
        lead = splitters.mouth(_MERGE, 1)
    else:
        bridge = ()
        lead = (*splitters.mouth(_SPLIT, 2), (5, 3, 0), (5, 2, 0), (6, 2, 0))
    recycle = (*lead, *strips[2][7:])
    return tuple(outside), gross, recycle, bridge


@dataclass(frozen=True, slots=True)
class Bank:
    count: int
    capacity: Fraction  # cycles/min; host also caps the aggregate spray stream
    counts: dict[int, int]  # host counts the external paths and their coaters
    width: int
    towers: tuple[tuple[int, int], ...]
    items: tuple[int, ...]
    demand: tuple[bool, ...]
    ys: tuple[int, ...]
    paths: tuple[tuple[Point, ...], ...]
    seed: int | None  # index of transient inlet in paths
    recoat: bool
    _stage: Stage
    _machine: Machine
    _belt: Machine
    _sorter: Machine
    _pitch: int
    _folds: int
    bottom = -4

    @property
    def top(self) -> int:
        return 7 + 8 * (self._folds - 1)

    @property
    def output_coaters(self) -> int:
        # A return coater sees the pile made by the discharge sorter, not a
        # station output. Account for its peak kW just like a product coater.
        return int(self.recoat)

    def append_to(self, buildings: list[Building], x: int, y: int, direction: int,
                  belt_indices: tuple[tuple[int, ...], ...]) -> None:
        """Connect the external path indices in local outward order to the loop."""
        if direction not in (-1, 1) or len(belt_indices) != len(self.paths):
            raise ValueError("invalid refinery arm orientation or path count")
        d = direction

        def port(i):
            # The splitter stays at yaw zero even in a west-facing bank.
            return i if d == 1 else (i + 2) % 4

        def emit(path):
            points = [(x + d * u, y + d * v, z) for u, v, z in path]
            return emit_belt(buildings, self._belt, points)

        def source(belt, splitter, side):
            buildings[belt].input = splitter
            buildings[belt].input_from_slot = port(side)

        def sink(belt, splitter, side):
            buildings[belt].output = splitter
            buildings[belt].output_to_slot = port(side)

        poses, _, _, _ = _strips(self.count, self._pitch, self._folds)
        _, gross, recycle, bridge = _tracks(self.count, self._pitch, self._folds, self.seed is not None)
        split = len(buildings)
        buildings.append(splitters.splitter(x + d * _SPLIT[0], y + d * _SPLIT[1],
                                            priority_output=port(2)))
        source(belt_indices[-1][-1], split, 3)  # net overflow only
        discharge = emit(gross)
        sink(discharge + len(gross) - 1, split, 1)
        buildings[discharge].params = (self.items[-1], 0)
        if self.seed is not None:
            merge = len(buildings)
            buildings.append(splitters.splitter(x + d * _MERGE[0], y + d * _MERGE[1],
                                                priority_input=port(0)))
            link = emit(bridge)
            source(link, split, 2)
            sink(link + len(bridge) - 1, merge, 0)
            sink(belt_indices[self.seed][-1], merge, 3)
            returning = emit(recycle)
            source(returning, merge, 1)
        else:
            returning = emit(recycle)
            source(returning, split, 2)
        buildings[returning].params = (self.items[-1], 0)
        if self.recoat:
            buildings.append(coater(x + 10 * d, y + 2 * d, 90 if d == 1 else 270))
        for u, v in self.towers:
            buildings.append(Building(_POLE.id, _POLE.model, x + d * u, y + d * v))

        # Both long sides have two sockets in use. The inner lane uses the
        # middle socket; the outer lane uses the socket one metre west.
        routes = (*self.paths[:2], recycle, gross)
        links = (*belt_indices[:2], range(returning, returning + len(recycle)),
                 range(discharge, discharge + len(gross)))
        targets = [dict(zip(path, ids, strict=True)) for path, ids in zip(routes, links)]
        items = (*self.items[:2], self.items[-1], self.items[-1])
        demand = (*self.demand[:2], True, False)
        for u, v, heading in poses:
            machine = len(buildings)
            mx, my = x + d * u, y + d * v
            buildings.append(layout.facility(self._stage.recipe, self._machine, mx, my,
                                             90 if d == heading else 270, self._stage.spray))
            for lane, path, item, inward in zip((-3, -2, 2, 3), targets, items, demand):
                dx = 2 - abs(lane)
                belt = path[u + heading * dx, v + heading * lane, 0]
                buildings.append(_arm(self._sorter, machine, belt, item, inward,
                                      mx, my, d * heading, lane))


def _arm(sorter, machine, belt, item, inward, x, y, d, lane):
    reach = abs(lane) - 1
    side = 1 if lane > 0 else -1
    dx = 1 - reach
    slot = (4 if side > 0 else 1) - side * dx
    sx = x + d * dx / layout._GRID
    socket = (sx, y + side * d * 1.1 / layout._GRID, 0)
    contact = (sx, y + d * lane, 0)
    a, b = (contact, socket) if inward else (socket, contact)
    yaw = 0 if b[1] > a[1] else 180
    offset = round((dx / layout._GRID - dx) * (20 if inward else -20))
    return Building(sorter.id, sorter.model, *a, yaw, *b, yaw,
                    input=belt if inward else machine, output=machine if inward else belt,
                    input_from_slot=-1 if inward else slot, input_to_slot=1,
                    output_to_slot=slot if inward else -1, input_offset=offset if inward else 0,
                    output_offset=0 if inward else offset, filter_id=0 if inward else item,
                    params=(reach,))


def _limits(stage, machine, belt, sorter, station, upgrades, external):
    """Independent arm, gross-line, return, net and external belt constraints."""
    loop = stage.feedback
    rate = 60 * machine.speed / stage.recipe.seconds
    if stage.spray:
        rate *= stage.spray.speed_factor
    # The priority splitter passes whole piles. Without a station creating
    # those piles only the refinery's unloading sorter can stack this lane.
    pile = upgrades.lane_stack(sorter, station, False)
    pickup = min(Fraction(120), upgrades.sorter_rate(sorter, 1, "none", True) * pile)
    gross = stage.gross_outputs[loop.item]
    rate = min(rate, 60 * pickup / loop.returned,
               60 * upgrades.sorter_rate(sorter, 2, station, False) / gross)
    flow = 60 * upgrades.belt_rate(belt, sorter, station, False)
    shared = min(flow / gross, flow / loop.returned, flow / stage.outputs[loop.item])
    for (item, inward), reach in zip(external, (2, 1)):
        amount = stage.inputs[item] if inward else stage.outputs[item]
        rate = min(rate, 60 * upgrades.sorter_rate(sorter, reach, station, inward) / amount)
        shared = min(shared, 60 * upgrades.belt_rate(belt, sorter, station, inward) / amount)
    return rate, shared


def banks(
    stage: Stage, machine: Machine, belt: Machine, sorter: Machine, station: str, *,
    upgrades: Upgrades = Upgrades(), startup: str = "manual", dense: bool = False, folds: int = 1,
    length: int | None = None,
) -> Iterator[Bank]:
    """Generate one bank per length or refold just the requested machine count."""
    loop = stage.feedback
    if loop is None or machine.kind != "refinery" or belt.kind != "belt" or sorter.kind != "sorter":
        return
    if type(folds) is not int or not 1 <= folds <= 3:
        raise ValueError("feedback rows support one to three passes")
    if startup not in ("manual", "belt", "station"):
        raise ValueError("expected manual, belt or station startup")
    if startup == "station" and station == "none":
        raise ValueError("station startup requires an ILS or PLS")
    external = [(i, True) for i in stage.inputs]
    external.extend((i, False) for i in stage.outputs if i != loop.item)
    if len(external) != 2:
        return
    external.reverse()  # nearest arm to the first fresh ingredient
    unit, limit = _limits(stage, machine, belt, sorter, station, upgrades, external)
    recoat = bool(stage.spray and stage.spray.coats(stage.recipe, loop.item, demand=True))
    seed = None if startup == "manual" else 2
    lanes = external + ([(loop.item, True)] if seed is not None else []) + [(loop.item, False)]
    items, demand = zip(*lanes)
    pitch = 6 if dense else 8
    first = (1, 2, 4)[folds - 1]
    maximum = (_MAX_WIDTH - _FIRST - 4) // pitch + 1
    if length is not None:
        if type(length) is not int or length < 1:
            raise ValueError("expected a positive refinery count")
        if length < first or length > maximum or (length - 1) * unit >= limit:
            return
        first = maximum = length
    for count in range(first, maximum + 1):
        _, towers, _, width = _strips(count, pitch, folds)
        outside, gross, recycle, bridge = _tracks(count, pitch, folds, seed is not None)
        counts = {2020: 1 + int(seed is not None), machine.id: count, sorter.id: 4 * count,
                  belt.id: len(gross) + len(recycle) + len(bridge), _POLE.id: len(towers)}
        if recoat:
            counts[2313] = 1
        yield Bank(count, min(count * unit, limit), counts, width, towers, items, demand,
                   tuple(path[0][1] for path in outside), outside, seed, recoat,
                   stage, machine, belt, sorter, pitch, folds)
        if count * unit >= limit:
            break


def candidates(stage, machine, belt, sorter, station, *, upgrades=Upgrades(), startup="manual",
               warpers="none", limit=None, multi=False):
    """Public entry point for station and exposed feedback rows and arrays."""
    from .refinery_arrays import candidates as attach_heads

    return attach_heads(stage, machine, belt, sorter, station, upgrades=upgrades, startup=startup,
                        warpers=warpers, limit=limit, multi=multi)
