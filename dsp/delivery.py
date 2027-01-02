"""Proliferator sources, self-feed and elevated supply runs for coated layouts.

The host reserves the six cells either side of y=0 for its row. Coaters sit
on horizontal cargo belts; each supply bus crosses one cell behind them at
z=1. Waypoints keep estimates cheap even for long two-station rows.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise
from math import atan2, ceil, degrees, hypot

from . import splitters
from .catalog import AUX_MACHINES, ITEMS, MACHINES, Machine
from .codec import Building
from .proliferation import Spray
from .stations import STATION_PITCH, max_charge_per_tick, station_params
from .upgrades import Upgrades
from .wiring import Point, coater, emit_belt

_HUB = {"ils": 2104, "pls": 2103}
_Path = tuple[Point, ...]
_Y = 10  # standard station and exposed-belt feed height


def spray_port(x: int, y: int, item: int) -> str:
    return f"spray belt input ({x},{y}): {ITEMS[item]} [{item}]"


def _steps(a: Point, b: Point) -> int:
    # Long legs are grid-aligned. Fractional station mouths and the two
    # half-level ramp steps are already given node by node.
    return max(1, round(max(abs(b[0] - a[0]), abs(b[1] - a[1]))))


def _length(path: _Path) -> int:
    return 1 + sum(_steps(a, b) for a, b in pairwise(path))


def _emit_waypoints(buildings: list[Building], belt: Machine, path: _Path) -> int:
    """Expand straight supply runs; turns, ramps and mouths are explicit nodes."""
    points = [path[0]]
    for a, b in pairwise(path):
        n = _steps(a, b)
        if n > 1:
            if a[2] != b[2] or (a[0] != b[0] and a[1] != b[1]):
                raise ValueError("only interpolate straight, level belt runs")
            dx, dy = (b[0] - a[0]) / n, (b[1] - a[1]) / n
            points.extend((a[0] + i * dx, a[1] + i * dy, a[2]) for i in range(1, n))
        points.append(b)
    return emit_belt(buildings, belt, points)


def depot_distributor(buildings: list[Building], x: int, y: int, item: int, *, demand: bool = True,
                      on_splitter: bool = False) -> None:
    """Mount a filtered distributor with two-way Icarus delivery by default."""
    support, height = -1, 0
    if on_splitter:
        support, height = len(buildings), 2  # Layout A splitter's vertical joint
        buildings.append(splitters.splitter(x, y))
    base = len(buildings)
    # DSP stores the number of blocked slots, not the usable capacity.
    # Keep all 30 item filters intact if the player later widens the limit.
    usable = 4 if demand else 10
    params = (30 - usable, 9) + (0,) * 8 + (item,) * 30 + (0,) * 70
    buildings.append(Building(2101, AUX_MACHINES[2101].model, x, y, z=height, input=support, params=params,
                              output_to_slot=14, input_from_slot=15,
                              output_from_slot=15, input_to_slot=14))
    # Player mode Both (2) is independent of bot demand (2) or supply (1).
    # Keep the item filter, maximum charging rate and bot auto-replenishment.
    settings = (2, 2 if demand else 1, max_charge_per_tick(2107), 1) + (0,) * 124
    buildings.append(Building(2107, AUX_MACHINES[2107].model, x, y, z=height + 1.875,
                              input=base, input_from_slot=13, filter_id=item, params=settings))


def transfer(buildings: list[Building], sorter: Machine, src: int, dst: int,
             item: int, slot: int = -1, *, reach: int = 1) -> None:
    """Transfer between belts or to/from a cardinal Mk.I depot socket."""
    a, b = buildings[src], buildings[dst]
    x, y, u, v = a.x, a.y, b.x, b.y
    start_slot = end_slot = -1
    if slot != -1:
        if slot not in (1, 4, 7, 10) or (a.item == 2101) == (b.item == 2101):
            raise ValueError("expected a central depot socket")
        dx, dy = ((0, 1), (1, 0), (0, -1), (-1, 0))[slot // 3]
        # Sockets sit one metre from the depot centre.
        if a.item == 2101:
            x, y = x + dx / 1.257894, y + dy / 1.257894
            start_slot = slot
        else:
            u, v = u + dx / 1.257894, v + dy / 1.257894
            end_slot = slot
    yaw = degrees(atan2(u - x, v - y)) % 360
    buildings.append(Building(sorter.id, sorter.model, x, y, a.z, yaw, u, v, b.z, yaw,
                              input=src, output=dst, input_from_slot=start_slot, output_to_slot=end_slot,
                              input_to_slot=1, filter_id=item, params=(reach,)))


def cargo_box(buildings: list[Building], sorter: Machine, belt: int, item: int,
              site: tuple[int, int, int], *, demand: bool) -> None:
    """Bind a belt end to its own requester (ingredient) or supplier (output)."""
    x, y, slot = site
    depot = len(buildings)
    depot_distributor(buildings, x, y, item, demand=demand)
    src, dst = (depot, belt) if demand else (belt, depot)
    transfer(buildings, sorter, src, dst, item, slot)


@lru_cache(maxsize=1024)
def box_approach(x: int, direction: int, cargo_top: int, towers: tuple[tuple[int, int], ...],
                 self_spray: bool, *, minimum: int = 0) -> tuple[int, tuple[int, int], bool]:
    """Nearest clear north approach in the host's reserved spray corridor.

    Start the ramp above *all* cargo, not just painted lanes. Two ramp steps
    leave one full-height node before the first crossing. A self-feed instead
    runs horizontally and needs room for its own return loop.
    """
    y = max(cargo_top + 3, minimum)
    bx = x - 12 * direction if self_spray else x
    while True:
        by = y if self_spray else y + 3
        # The host reserves the upper bus, but a pole can still occupy the
        # depot footprint, extractor belt or self-coating loop beside it.
        if not any((abs(u - bx) <= 2 and abs(v - by) <= 2)
                   or (self_spray and 0 <= (x - u) * direction <= 10 and y <= v <= y + 2)
                   or (not self_spray and u == x and y - 2 <= v <= y + 1)
                   for u, v in towers):
            break
        y += 1
    # Reuse power only if it covers the distributor and both ends of each
    # sorter, including the self-feed return when present.
    targets = [(bx, by), (x, y + 1)]
    if self_spray:
        targets = [(bx, by), (x - 10 * direction, y), (x - 7 * direction, y),
                   (x - 4 * direction, y), (x - 4 * direction, y + 1)]
    powered = any(all((u - a) ** 2 + (v - b) ** 2 <= 64 for a, b in targets) for u, v in towers)
    return y, (bx, by), powered


@dataclass(frozen=True)
class Delivery:
    """Half-open final tile bounds, incremental bill and external units/min limit."""

    left: int
    right: int
    bottom: int
    top: int
    counts: dict[int, int]
    max_rate: Fraction
    _spray: Spray
    _belt: Machine
    _sorter: Machine
    _source_stack: int
    _source: tuple[int, int] | None
    _main: _Path
    _loop: _Path
    _towers: tuple[tuple[int, int], ...]
    _box_slot: int = 7  # central depot socket; splitter uses the corresponding face

    @property
    def ports(self) -> tuple[str, ...]:
        return self.ports_at(self.left, self.bottom)

    def ports_at(self, left: int, bottom: int) -> tuple[str, ...]:
        """The box bank can move the tile origin beyond the spray inlet's bounds."""
        if self._spray.delivery != 'belt':
            return ()
        x, y, _ = self._main[0]
        return (spray_port(x - left, y - bottom, self._spray.item),)

    def append_to(self, buildings: list[Building]) -> None:
        """Emit fresh records in host coordinates. The host then shifts the whole tile."""
        spray = self._spray
        for x, y in self._towers:
            buildings.append(Building(2201, MACHINES[2201].model, x, y))
        source_idx = len(buildings)
        if self._source is not None:
            if spray.delivery == "box":
                depot_distributor(buildings, *self._source, spray.item, on_splitter=2020 in self.counts)
            else:
                hub = MACHINES[_HUB[spray.delivery]]
                settings = station_params(spray.delivery, [spray.item], [], {10: spray.item},
                                          output_stack=self._source_stack)
                buildings.append(Building(hub.id, hub.model, *self._source, params=settings))
        first = _emit_waypoints(buildings, self._belt, self._main)
        entry = buildings[first]
        entry.params = (spray.item, 0)
        if spray.delivery in _HUB:
            # A reused primary station has already been configured by the host.
            entry.input, entry.input_from_slot = (source_idx, 10) if self._source else (0, 2)
        elif 2020 in self.counts:
            entry.input, entry.input_from_slot = source_idx, self._box_slot // 3
        elif spray.delivery == "box":
            transfer(buildings, self._sorter, source_idx, first, spray.item, self._box_slot)
        if self._loop:
            # Divert downstream, sprayed canisters onto a return ramp to the
            # coater's upper input. Once this short buffer fills, the remaining
            # canisters continue to the cargo coaters.
            pickup_x, branch_y, _ = self._loop[0]
            pickup = next(i for i in range(first, len(buildings))
                          if buildings[i].x == pickup_x and buildings[i].y == branch_y - 1)
            buildings.append(coater(pickup_x - 3, branch_y - 1, 90))
            branch = _emit_waypoints(buildings, self._belt, self._loop)
            transfer(buildings, self._sorter, pickup, branch, spray.item)


def delivery(spray: Spray, belt: Machine, sorter: Machine, *, station: str,
             stations: tuple[int, ...], reuse: bool, buses: tuple[tuple[int, int, int], ...],
             towers: tuple[tuple[int, int], ...], width: int, upgrades: Upgrades = Upgrades(),
             cargo_top: int = 0, splitter_boxes: bool = False, east_box: bool = False,
             inset_box: bool = False) -> Delivery:
    """Route the feed to one or two (bus x, southern cargo y, northern cargo y) strips.

    When reusing, the first host station is building 0 with port 2 assigned
    to the spray item. Otherwise the source is entirely part of this bill.
    """
    # A single strip may span the two outer belts of a balanced exchanger.
    # A two-strip feed needs the y=-7 crossover clear of all coaters.
    reach = 7 if len(buses) == 1 else 6
    if len(buses) not in (1, 2) or any(not -reach <= lo <= hi <= reach for _, lo, hi in buses):
        raise ValueError("spray needs one or two unobstructed transverse buses")
    x, low, high = buses[0]
    kind = spray.delivery
    y, powered = _Y, False
    box_slot = 4 if spray.self_spray else 7
    if (east_box or inset_box) and (station != 'box' or kind != 'box' or spray.self_spray):
        raise ValueError('side approach requires a simple box-fed spray strip')
    pitch = max(STATION_PITCH.get(station, 0), STATION_PITCH.get(kind, 0))
    counts = {}
    # A spray line has its own source. The host production station's stack
    # setting never multiplies a separate exposed belt or depot supply.
    stack = upgrades.spray_stack(sorter, kind)
    capacity = belt.speed * stack
    source = None
    loop = ()
    extra_towers = []
    if reuse:
        if not stations or station != kind or stations[0] != x - 9:
            raise ValueError("invalid primary station for spray reuse")
        h = stations[0]
        path = [(h - .9985, 2.1464, .0091), (h - .9985, 3.0207, .0225),
                (h - 1, 4, 0), (h - 1, _Y, 0)]
    elif kind in _HUB:
        # A separate hub to the west leaves all production ports unobstructed.
        h = min(stations) - pitch if stations else x - (13 if spray.self_spray else 9)
        source = (h, _Y)
        counts[_HUB[kind]] = 1
        path = [(h + 2.1464, _Y, .0062), (h + 3.0207, _Y, .0196), (h + 4, _Y, 0)]
        # Link the remote station into the host network with gaps <=14 cells.
        if stations:
            span = (x - 6) - (h + 4)
            n = ceil(span / 14)
            extra_towers.extend((h + 4 + span * i // n, 8) for i in range(n))
    else:
        if kind == "box":
            if station == 'box' and spray.self_spray:
                cargo_top += 2  # the horizontal loop crosses above the outer cargo depots
            if inset_box:
                # The host reserves the unused approach of a returning lane.
                # Rise eastward before turning south over the painted lanes.
                if len(buses) != 1 or high > 0 or east_box:
                    raise ValueError('inset spray box needs a free northern approach')
                y, box_slot = 4, 4
                source = (x - 4, y)
                powered = any(max((u - a) ** 2 + (v - y) ** 2 for a in (x - 4, x - 2)) <= 64
                              for u, v in towers)
                if not powered:
                    raise ValueError('no power for inset spray box')
            elif east_box:
                # Turn the ramp along a powered strip above the cargo instead
                # of extending north. Use the same 8.30-cell limit as the fitter.
                y = max(high, cargo_top) + 3
                source, box_slot = (x + 6, y), 10
                powered = any(max((u - a) ** 2 + (v - y) ** 2 for a in (x + 4, x + 6)) <= 8.30 ** 2
                              for u, v in towers)
                if not powered:
                    raise ValueError('no power for horizontal spray feed')
            else:
                y, source, powered = box_approach(x, 1, max(high, cargo_top), towers, spray.self_spray,
                                                  minimum=6 if stations and spray.self_spray else 3)
            counts.update({2101: 1, 2107: 1})
            if splitter_boxes:
                counts[2020] = 1
                capacity = belt.speed  # storage on a splitter releases unstacked items
            else:
                counts[sorter.id] = 1
                capacity = min(capacity, upgrades.sorter_rate(sorter, 1, 'none', False))
        if spray.self_spray:
            path = [(x - 10, y, 0)]
            if kind == "belt":
                path.insert(0, (x - 10, y + 3, 0))
        elif inset_box:
            path = [(x - 2, y, 0), (x - 1, y, .5), (x, y, 1)]
        elif east_box:
            path = [(x + 4, y, 0), (x + 3, y, 0), (x + 2, y, .5), (x + 1, y, 1), (x, y, 1)]
        else:
            path = [(x, y + 1, 0), (x, y, 0), (x, y - 1, .5), (x, y - 2, 1)]

    if kind in _HUB or spray.self_spray:
        path.extend([(x - 3, y, 0), (x - 2, y, .5), (x - 1, y, 1), (x, y, 1)])
    if spray.self_spray:
        loop = ((x - 4, y + 1, 0), (x - 4, y + 2, 0), (x - 5, y + 2, 0),
                (x - 6, y + 2, .5), (x - 7, y + 2, 1), (x - 8, y + 2, 1),
                (x - 8, y, 1))
        counts[2313] = 1
        counts[sorter.id] = counts.get(sorter.id, 0) + 1
        # One returned canister supplies gross_uses traversals of this coater.
        capacity = min(capacity, upgrades.return_rate(sorter, 1, stack) * spray.gross_uses)
    if len(buses) == 1:
        path.append((x, low - 1, 1))
    else:
        x2, _, high = buses[1]
        if x2 <= x:
            raise ValueError("second spray bus must be east of first")
        path.extend([(x, -7, 1), (x2, -7, 1), (x2, high + 1, 1)])
    if kind == 'box' and splitter_boxes:
        path[:0] = splitters.mouth(source, box_slot // 3)
    main = tuple(path)
    counts[belt.id] = _length(main) + (_length(loop) if loop else 0)

    if (source or loop) and not powered:
        # The self-feed pole must move with the loop, outside its return ramp.
        if kind == "box":
            end = (x - 6, y + 3) if loop else (x + 3, 8)
        elif kind in _HUB and not stations and not loop:
            end = x - 4, 8
        else:
            end = x - 6, 8
        extra_towers.append(end)
        if not any(hypot(tx - end[0], ty - end[1]) <= 17 for tx, ty in towers):
            extra_towers.append((x + 2, 8))
        counts[2201] = len(extra_towers)

    # Reserve x=5 to the first station center just like unsprayed rows; allow
    # the largest station kind's exclusion pitch across both repeat seams.
    hubs = [(sx, 0) for sx in stations]
    if kind in _HUB and source:
        hubs.append(source)
    left = min(0, int(main[0][0]), source[0] - 2 if source else 0,
               *(sx - 5 for sx, _ in hubs))
    right = max(width, x + 5, *(sx + pitch - 5 for sx, _ in hubs))
    if east_box:
        right = max(right, source[0] + 3)
    bottom = min([-8] + [sy - pitch // 2 for _, sy in hubs])
    top = 15
    if kind == "box":
        top = max(8, source[1] + 3, *(ty + 2 for _, ty in extra_towers))
    top = max([top] + [sy + pitch - pitch // 2 for _, sy in hubs])
    return Delivery(left, right, bottom, top, counts, capacity * 60,
                    spray, belt, sorter, stack, source, main, loop, tuple(extra_towers), box_slot)
