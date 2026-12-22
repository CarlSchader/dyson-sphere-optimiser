"""Parallel research-mode Matrix Lab arrays sharing one ILS or PLS hub.

Both Matrix Lab (2901) and Self-evolution Lab (2902) consume matrices at the
same 1x research speed; proliferation adds bonus hashes without speeding up
consumption or creating output belts. All arms carry ingredients only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, count, pairwise
from math import ceil, floor, hypot

from . import array_spray, arrays, layout, warpers
from ._fanout import Arm, Cell, Fanout, Lane, _trace
from ._row_rates import Limits
from .catalog import MACHINES, STATION_SLOTS, Machine, Recipe
from .codec import Building
from .packing import MAX_HEIGHT, MAX_WIDTH
from .planet import Latitude, scale_range
from .proliferation import Spray
from .science import MATRICES, lab_facility
from .shared_routes import mouth
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

_HUB = {"ils": 2104, "pls": 2103}
_POLE = MACHINES[2201]
_FRAME = layout._FRAMES["lab"]
_FACE = _FRAME.north_m / layout._GRID


@dataclass(frozen=True, slots=True)
class _Spec:
    ys: tuple[int, ...]
    banks: tuple[tuple[int, tuple[int, ...]], ...]  # (center y, socket x_m per lane)
    spacing: int  # strip pitch at normal 6-cell horizontal pitch
    close_spacing: int  # strip pitch at 5-cell horizontal pitch (exterior pole rows)
    pole_y: int  # local inter-lab pole row at pitch 6
    close_poles: tuple[int, ...]  # exterior pole rows at pitch 5
    close_step: int  # max pole step along X at pitch 5
    below: int  # bank body + pole clearance below arm center
    above: int  # bank body + pole clearance above arm center
    max_reach: int


# Distinct belt nodes per lane across opposing banks keep every arm pickup
# on its own straight cell without staggering columns or losing reach.
# below is inclusive cells south of y=0; above is half-open cells north of y=0.
_SPECS = {
    1: _Spec((0,), ((3, (0,)), (-3, (-1,))), 11, 12, 1, (-6, 6), 8, 5, 6, 1),
    2: _Spec((-1, 0), ((3, (-1, 0)), (-4, (0, 1))), 12, 13, 1, (-7, 6), 5, 6, 6, 2),
    3: _Spec((-1, 0, 1), ((4, (-1, 0, 1)), (-4, (-1, 0, 1))), 13, 14, 2, (-7, 7), 5, 6, 7, 3),
    4: _Spec((-4, -3, 3, 4), ((0, (-1, 0, 0, -1)),), 9, 10, 0, (-5, 5), 10, 4, 5, 2),
    5: _Spec((-4, -3, 3, 4, 5), ((0, (-1, 0, 0, -1, 1)),), 10, 11, 0, (-5, 6), 8, 4, 6, 3),
}


def _lead(port: int, points: tuple[Cell, ...]) -> Lane:
    """Trace an explicit world-coordinate lead from a station mouth to its handoff."""
    cells = list(mouth((0, 0), port))
    for (x, y), (u, v) in pairwise(points):
        dx, dy = u - x, v - y
        distance = abs(dx) + abs(dy)
        if not (dx == 0 or dy == 0) or distance == 0:
            raise ValueError("station lead requires non-empty cardinal segments")
        for step in range(distance):
            cells.append((x + step * dx // distance, y + step * dy // distance, 0))
    return Lane(port, tuple(cells), points[-1][1])


def _arm_m1(direction: int, y: int, start: int) -> Arm:
    routes = {
        (1, -22): (8, ((1, -4), (1, -22))),
        (1, -11): (9, ((4, -1), (4, -11))),
        (1, 0): (10, ((4, 0),)),
        (1, 11): (11, ((4, 1), (4, 11))),
        (1, 22): (0, ((1, 4), (1, 22))),
        (1, 33): (1, ((0, 4), (0, 33))),
        (-1, 33): (2, ((-1, 4), (-1, 33))),
        (-1, 22): (3, ((-4, 1), (-4, 22))),
        (-1, 11): (4, ((-4, 0), (-5, 0), (-5, 11))),
        (-1, 0): (5, ((-4, -1), (-6, -1), (-6, 0))),
        (-1, -11): (6, ((-1, -4), (-1, -11))),
        (-1, -22): (7, ((0, -4), (0, -22))),
    }
    port, pts = routes[direction, y]
    lane = _lead(port, (*pts, (direction * start, y)))
    return Arm(direction * start, y, direction, (lane,), (direction * 7, y + direction))


def _arm_m5(direction: int, y: int, start: int) -> Arm:
    # Port 0 bends east at y=4 before climbing to y=5 so north port 1 (and
    # rotated south port 7) retain a full clear bay for a warper requester.
    if y == 0:
        specs = (
            (8, ((1, -4),)),
            (9, ((4, -1), (4, -3))),
            (10, ((4, 0), (5, 0), (5, 3))),
            (11, ((4, 1), (4, 4))),
            (0, ((1, 4), (2, 4), (2, 5))),
        )
        lanes = tuple(_trace(port, direction, (*pts, (start, dy)))
                      for (port, pts), dy in zip(specs, _SPECS[5].ys, strict=True))
        return Arm(direction * start, 0, direction, lanes, (direction * 7, 0))
    # Second east-only arm at y=+11 leaves south port 7 clear for warpers.
    specs = (
        (1, ((0, 4), (0, y - 4))),
        (2, ((-1, 4), (-1, y - 3))),
        (3, ((-4, 1), (-4, y + 3))),
        (4, ((-4, 0), (-5, 0), (-5, y + 4))),
        (5, ((-4, -1), (-6, -1), (-6, y + 5))),
    )
    lanes = tuple(_lead(port, (*pts, (start, y + dy)))
                  for (port, pts), dy in zip(specs, _SPECS[5].ys, strict=True))
    return Arm(start, y, 1, lanes, (7, y))


def _make_fanout(arms: tuple[Arm, ...]) -> Fanout | None:
    lanes = [lane for a in arms for lane in a.lanes]
    ports = frozenset(lane.port for lane in lanes)
    if len(ports) != len(lanes):
        return None
    cells = [a.tower for a in arms]
    cells.extend((x, y) for lane in lanes for x, y, _ in lane.lead[2:])
    occupied = frozenset(cells)
    if len(occupied) != len(cells):
        return None
    return Fanout(arms, ports, occupied)


@lru_cache(maxsize=16)
def _fanouts(m: int, start: int) -> tuple[Fanout, ...]:
    """Generate connected, non-crossing port fanouts for 1..5 input matrices."""
    if m == 1:
        rows = (-22, -11, 0, 11, 22, 33)
        east_arms = {y: _arm_m1(1, y, start) for y in rows}
        west_arms = {y: _arm_m1(-1, y, start) for y in rows}
        results = []
        for lo_e in range(3):
            for hi_e in range(2, 6):
                e = tuple(east_arms[y] for y in rows[lo_e:hi_e + 1])
                fan = _make_fanout(e)
                if fan is not None:
                    results.append(fan)
                for lo_w in range(max(0, lo_e - 1), min(3, lo_e + 2)):
                    for hi_w in range(max(2, hi_e - 1), min(6, hi_e + 2)):
                        w = tuple(west_arms[y] for y in rows[lo_w:hi_w + 1])
                        fan = _make_fanout(e + w)
                        if fan is not None:
                            results.append(fan)
        return tuple(results)

    spec = _SPECS[m]
    ys = spec.ys
    if m == 2:
        centre = ((9, (4, -1)), (10, (4, 0)))
        upper = ((11, (4, 1), (4, 11)), (0, (1, 4), (2, 4), (2, 12)))
        lower = ((7, (0, -4), (0, -13)), (8, (1, -4), (1, -12)))
        pool = []
        for d in (1, -1):
            for y, routes in ((0, centre), (12, upper), (-12, lower)):
                lanes = tuple(_trace(p, d, (*pts, (start, y + dy)))
                              for (p, *pts), dy in zip(routes, ys, strict=True))
                pool.append(Arm(d * start, d * y, d, lanes, (d * 7, d * (y + spec.pole_y))))
    elif m == 3:
        centre = ((9, (4, -1)), (10, (4, 0)), (11, (4, 1)))
        upper = tuple((i, (1 - i, 4), (1 - i, 12 + i)) for i in range(3))
        lower = tuple((6 + i, (i - 1, -4), (i - 1, -14 + i)) for i in range(3))
        pool = []
        for d in (1, -1):
            for y, routes in ((0, centre), (13, upper), (-13, lower)):
                lanes = tuple(_trace(p, d, (*pts, (start, y + dy)))
                              for (p, *pts), dy in zip(routes, ys, strict=True))
                pool.append(Arm(d * start, d * y, d, lanes, (d * 7, d * (y + spec.pole_y))))
    elif m == 4:
        lo, lower, upper, hi = ys
        centre = ((8, (1, -4), (5, -4), (5, lo)), (9, (4, -1), (4, lower)),
                  (10, (4, 0), (5, 0), (5, upper)), (11, (4, 1), (4, hi)))
        e0 = Arm(start, 0, 1, tuple(_trace(p, 1, (*pts, (start, dy)))
                 for (p, *pts), dy in zip(centre, ys, strict=True)), (7, 0))
        w0 = Arm(-start, 0, -1, tuple(_trace(p, -1, (*pts, (start, dy)))
                 for (p, *pts), dy in zip(centre, ys, strict=True)), (-7, 0))
        y = 11
        e1 = Arm(start, y, 1, tuple(_trace(p, 1, (*pts, (start, y + dy))) for (p, *pts), dy in zip((
            (0, (1, 4), (1, y + lo)), (1, (0, 4), (0, y + lower)),
            (2, (-1, 4), (-1, y + upper)), (3, (-4, 1), (-4, y + hi)),
        ), ys, strict=True)), (7, y))
        w0_alt = Arm(-start, 0, -1, tuple(_trace(p, -1, (*pts, (start, dy))) for (p, *pts), dy in zip((
            (10, (4, 0), (5, 0), (5, lo)), (11, (4, 1), (6, 1), (6, lower)),
            (0, (1, 4), (5, 4), (5, upper)), (1, (0, 4), (0, 5), (7, 5), (7, hi)),
        ), ys, strict=True)), (-7, 0))
        pool = [e0, w0, e1, w0_alt]
    else:  # m == 5
        pool = [_arm_m5(1, 0, start), _arm_m5(-1, 0, start), _arm_m5(1, 11, start)]

    anchor, *others = pool
    results = []
    for size in range(1, 12 // m + 1):
        for extra in combinations(others, size - 1):
            arms = (anchor, *extra)
            if any(a.x < 0 for a in arms) and not any(a.x < 0 and a.y == 0 for a in arms):
                continue
            fan = _make_fanout(arms)
            if fan is not None:
                results.append(fan)
    return tuple(results)


def _corridor(port: int, top: int) -> set[Cell]:
    x = -2 if port == 2 else 1 - port
    return {(1 - port, 4)} | {(x, y) for y in range(4, top + 1)}


def _warp_port(fan: Fanout, reuse: int | None, kind: str, reuse_top: int):
    taken = set(fan.occupied)
    if reuse is not None:
        taken.update(_corridor(reuse, reuse_top))
    for port in ((7, 1, 4) if kind == "box" else (7, 1, 4, 6, 8, 2, 0)):
        if port in fan.ports or port == reuse:
            continue
        dx, dy = ((0, 1), (-1, 0), (0, -1))[port // 3]

        def at(distance, offset):
            return dx * distance + dy * offset, dy * distance - dx * offset

        if any(at(d, 1 - port % 3) in taken for d in range(4, 8)):
            continue
        if kind == "belt":
            return port, None
        if any(at(d, j) in taken for d in range(5, 8) for j in (-1, 1)):
            continue
        for offset in (-3, 3):
            tower = at(6, offset)
            if tower not in taken:
                return port, tower
    return None


def _warpers(fan, reuse, reuse_top, station, spray, supply, items, policy, box_fallback, belt, sorter):
    """Apply automatic regular storage on free ILSs and fallback only on full ones."""
    if policy == "none":
        return (), ()
    feeds = []
    stock = []
    if station == "ils":
        stored = set(items)
        if reuse is not None:
            stored.add(spray.item)
        fits = len(stored | {1210}) <= STATION_SLOTS["ils"]
        if policy in ("auto", "ils") and fits:
            stock.append((0, 0))
        elif policy == "ils":
            return None
        else:
            kind = ("box" if box_fallback else "belt") if policy == "auto" else policy
            service = _warp_port(fan, reuse, kind, reuse_top)
            if not service:
                return None
            port, tower = service
            feeds.append(warpers.plan(belt, sorter, port=port, kind=kind, tower=tower))
    if supply and supply.source and spray.delivery == "ils":
        # Dedicated spray hub carries only the proliferator item (4 free slots),
        # so automatic warpers always use its regular storage slot.
        if policy in ("auto", "ils"):
            stock.append(supply.source)
        else:
            x, y = supply.source
            tower = (x + 3, y + 6) if policy == "box" else None
            feeds.append(warpers.plan(belt, sorter, hub=supply.source, port=1, kind=policy, tower=tower))
    return tuple(feeds), tuple(stock)


@dataclass(frozen=True, slots=True)
class _Head:
    fan: Fanout
    poles: tuple[Cell, ...]
    supply: array_spray.Delivery | None
    reuse_port: int | None
    warps: tuple[warpers.Feed, ...]
    stock: tuple[Cell, ...]
    counts: dict[int, int]
    left: int
    bottom: int
    right: int
    top: int
    bus_x: int  # east coater bus X (west is -bus_x when present)


def _service_head(fan, poles, station, items, spray, belt, sorter, upgrades, policy, box_fallback,
                  below, above, bus_x, *, require_reuse: bool | None = None):
    """Assemble spray and warper services around a validated fanout."""
    reuse = None
    max_y = max((y for _, y in fan.occupied), default=3)
    if spray:
        needed = set(items) | {spray.item}
        if station == "ils" and policy == "ils":
            needed.add(1210)
        can_reuse = (station == spray.delivery and len(needed) <= STATION_SLOTS[station]
                     and require_reuse is not False)
        if can_reuse:
            ports = (2, 1, 0) if (policy == "box" or box_fallback) and station == "ils" else (1, 2, 0)
            reuse = next((p for p in ports if p not in fan.ports
                          and fan.occupied.isdisjoint(_corridor(p, max_y + 3))), None)
        if require_reuse is True and reuse is None:
            return None

    primary = _warpers(fan, reuse, max_y + 3, station, spray, None, items, policy, box_fallback, belt, sorter)
    if primary is None:
        return None
    supply = None
    if spray:
        buses = []
        for d in (1, -1):
            ys = [lane.y for a in fan.arms if a.direction == d for lane in a.lanes]
            if ys:
                buses.append((d * bus_x, min(ys), max(ys)))
        clear_y = max(3, max_y, *(y for _, _, hi in buses for y in (hi,)),
                      *(feed.top - 1 for feed in primary[0]))
        if spray.self_spray:
            clear_y += 1  # keep the self-coater pole >3 cells from top approach poles
        turn_y = min(-5, *(lo - 2 for _, lo, _ in buses), *(feed.bottom - 1 for feed in primary[0]))
        try:
            supply = array_spray.route(
                spray, belt, sorter, station=station, reuse_port=reuse,
                buses=tuple(buses), towers=poles, upgrades=upgrades,
                clear_y=clear_y, turn_y=turn_y,
            )
        except ValueError:
            return None
        if reuse is not None and not fan.occupied.isdisjoint(_corridor(reuse, clear_y + 3)):
            return None
    service = _warpers(fan, reuse, max_y + 3, station, spray, supply, items, policy, box_fallback, belt, sorter)
    if service is None:
        return None
    feeds, stock = service
    arms = fan.arms
    pitch = STATION_PITCH[station]
    left, right = min(-5, *(x for x, _ in fan.occupied)), pitch - 5
    bottom = min(a.y - (below if a.direction == 1 else above - 1) for a in arms)
    top = max(a.y + (above if a.direction == 1 else below + 1) for a in arms)
    counts = Counter({_HUB[station]: 1, 2201: len(poles),
                      belt.id: sum(len(lane.lead) for a in arms for lane in a.lanes)})
    if spray:
        counts[2313] = sum(len(a.lanes) for a in arms)
    for extra in (supply, *feeds):
        if extra:
            counts.update(extra.counts)
            left, bottom = min(left, extra.left), min(bottom, extra.bottom)
            right, top = max(right, extra.right), max(top, extra.top)
    # Preserve vertical station clearance between repeated copies, including
    # any dedicated spray station standing north of the host hub.
    hub_span = supply.source[1] if supply and supply.source else 0
    top = max(top, bottom + hub_span + pitch)
    if top - bottom > MAX_HEIGHT:
        return None
    return _Head(fan, poles, supply, reuse, feeds, stock, dict(counts), left, bottom, right, top, bus_x)


def _frontier(heads, belt_id, centered: bool):
    """Drop approaches dominated for every bank length, retaining centered diversity."""
    groups = {}
    for h in heads:
        hardware = frozenset((i, n) for i, n in h.counts.items() if i not in (belt_id, 2201))
        has_west = any(a.x < 0 for a in h.fan.arms)
        key = (len(h.fan.arms), hardware, has_west)
        if centered:
            ys = [a.y for a in h.fan.arms]
            key += (min(ys), max(ys))
        metric = (sum(h.counts.values()), h.top - h.bottom, -h.left, h.right)
        options = groups.setdefault(key, {})
        if any(all(a <= b for a, b in zip(old, metric)) for old in options):
            continue
        for old in list(options):
            if all(a <= b for a, b in zip(metric, old)):
                del options[old]
        options[metric] = h
    for options in groups.values():
        yield from options.values()


@lru_cache(maxsize=512)
def _heads(m, items, station, spray, belt, sorter, upgrades, policy, box_fallback,
           centered: bool) -> tuple[_Head, ...]:
    spec = _SPECS[m]
    start = 16 if spray else 11
    heads = []
    for fan in _fanouts(m, start):
        poles = tuple(a.tower for a in fan.arms)
        head = _service_head(fan, poles, station, items, spray, belt, sorter, upgrades,
                             policy, box_fallback, spec.below, spec.above, 11)
        if head is not None:
            heads.append(head)
    return tuple(_frontier(heads, belt.id, centered))


def _bank_center(i: int, m: int, pitch: int):
    banks = _SPECS[m].banks
    column, bank = divmod(i, len(banks))
    y, sockets = banks[bank]
    # Three-belt double-sided banks stagger the south row so opposing
    # reach-3 arms never cross in the same X column.
    stagger = (pitch // 2) if m == 3 and bank else 0
    return (pitch + 1) // 2 + pitch * column + stagger, y, sockets


def _bank_ends(m: int, bases: int, pitch: int) -> tuple[int, ...]:
    banks = _SPECS[m].banks
    ends = [0] * m
    for i in range(max(0, bases - len(banks)), bases):
        x, _, sockets = _bank_center(i, m, pitch)
        for j, dx in enumerate(sockets):
            ends[j] = max(ends[j], x + max(dx, 0))
    return tuple(ends)


def _bank_poles(m: int, bases: int, pitch: int) -> tuple[Cell, ...]:
    spec = _SPECS[m]
    if pitch == 6:
        if m == 3:
            n_cols = (bases + 1) // 2
            s_cols = bases // 2
            poles = [(x, 2) for x in range(0, 6 * n_cols + 6, 12)]
            if s_cols:
                poles.extend((x, -2) for x in range(3, 6 * s_cols + 9, 12))
            return tuple(poles)
        cols = (bases + len(spec.banks) - 1) // len(spec.banks)
        return tuple((x, spec.pole_y) for x in range(0, 6 * cols + 6, 12))
    # Pitch 5 puts poles along exterior rows above and/or below the labs.
    cols = (bases + len(spec.banks) - 1) // len(spec.banks)
    first_x = 4 if m == 3 else 3
    last = max(_bank_center(i, m, pitch)[0] for i in range(max(0, bases - len(spec.banks)), bases))
    xs = [first_x]
    while last - xs[-1] > spec.close_step // 2:
        xs.append(min(last if m != 3 else xs[-1] + spec.close_step, xs[-1] + spec.close_step))
    rows = spec.close_poles
    if len(spec.banks) == 2 and bases == 1:
        rows = (rows[-1],)  # only north bank populated
    return tuple((x, y) for y in rows for x in xs)


def _bank_width(m: int, bases: int, pitch: int) -> int:
    banks = _SPECS[m].banks
    last = max(_bank_center(i, m, pitch)[0] for i in range(max(0, bases - len(banks)), bases))
    poles = _bank_poles(m, bases, pitch)
    return max(last + 3, max(x for x, _ in poles) + 2, max(_bank_ends(m, bases, pitch)) + 1)


def _append_bank(buildings: list[Building], m: int, x: int, y: int, direction: int,
                 belt_indices: tuple[dict[int, int], ...], machine: Machine, sorter: Machine,
                 layers: tuple[int, ...], pitch: int) -> None:
    """Emit research-mode lab towers and demand sorters along one straight run."""
    spec = _SPECS[m]
    yaw = 0 if direction == 1 else 180
    for i, height in enumerate(layers):
        u, v, sockets = _bank_center(i, m, pitch)
        mx, my = x + direction * u, y + direction * v
        base = len(buildings)
        buildings.append(lab_facility(machine, mx, my, yaw))
        for level in range(1, height):
            buildings.append(replace(buildings[base], z=3 * level, input=len(buildings) - 1))
        for lane_y, dx, indices in zip(spec.ys, sockets, belt_indices, strict=True):
            face = _FACE if lane_y > v else -_FACE
            slots = _FRAME.north if lane_y > v else _FRAME.south
            slot = slots[_FRAME.x_m.index(dx)]
            reach = round(abs(lane_y - v - face))
            belt_dx = round(dx / layout._GRID)
            belt = indices[u + belt_dx]
            sx = mx + direction * dx / layout._GRID
            socket = (sx, my + direction * face, 0)
            contact = (sx, y + direction * lane_y, 0)
            arm_yaw = 0 if socket[1] > contact[1] else 180
            offset = round((dx / layout._GRID - belt_dx) * 20)
            buildings.append(Building(
                sorter.id, sorter.model, *contact, arm_yaw, *socket, arm_yaw,
                input=belt, output=base, input_from_slot=-1, input_to_slot=1,
                output_to_slot=slot, input_offset=offset, params=(reach,),
            ))


def _fixed_bounds(head: _Head, m: int, bases: int, ends: tuple[int, ...], poles: tuple[Cell, ...]):
    """Exact initial wire bounds and mandatory hulls for latitude pre-screening."""
    spec = _SPECS[m]
    west, east = -3, 3
    ys = [0]
    south, north = -3, 3
    end = max(ends)
    nbanks = len(spec.banks)
    last_lab = max(_bank_center(i, m, 6)[0] for i in range(max(0, bases - nbanks), bases)) + 2
    tip_offset = max(end, last_lab)
    ys.extend(y for _, y in head.poles)
    for a in head.fan.arms:
        d = a.direction
        tip = a.x + d * tip_offset
        west, east = min(west, tip), max(east, tip)
        ys.extend(lane.y for lane in a.lanes)
        for lane in a.lanes:
            ys.extend(y for _, y, _ in lane.lead[2:])
        ys.extend(a.y + d * v for _, v in poles)
        for cy, _ in spec.banks[:bases]:
            y = a.y + d * cy
            ys.append(y)
            south = min(south, y - 2)
            north = max(north, y + 2)
    supply = head.supply
    if supply:
        start = 2 if supply._port is not None else 0
        ys.extend(y for _, y, _ in supply._path[start:])
        ys.extend(y for _, y, _ in supply._loop)
        ys.extend(y for _, y in supply.towers)
        if supply._box:
            by = supply._box[1]
            ys.append(by)
            south, north = min(south, by - 1), max(north, by + 1)
        if supply.source:
            sy = supply.source[1]
            ys.append(sy)
            south, north = min(south, sy - 3), max(north, sy + 3)
    for feed in head.warps:
        ys.append(warpers._cell(feed.hub, feed.port, 4)[1])
        if feed.depot:
            dy = feed.depot[1]
            ys.append(dy)
            south, north = min(south, dy - 1), max(north, dy + 1)
        if feed.tower:
            ys.append(feed.tower[1])
    low, high = min(ys), max(ys)
    return west, east, low, high, min(south, low), max(north, high)


@dataclass(frozen=True, slots=True)
class Candidate:
    estimate: layout.Estimate
    count: int
    lab_layers: tuple[int, ...]
    _head: _Head
    _recipe: Recipe
    _machine: Machine
    _belt: Machine
    _sorter: Machine
    _station: str
    _spray: Spray | None
    _upgrades: Upgrades
    _items: tuple[int, ...]
    _arm_layers: tuple[int, ...]
    _ends: tuple[int, ...]
    _poles: tuple[Cell, ...]
    _left: int
    warpers: str
    box_fallback: bool
    warpers_fitted = True

    @property
    def arms(self) -> int:
        return len(self._head.fan.arms)

    @property
    def open_warpers(self) -> int:
        return sum(feed.depot is None for feed in self._head.warps)

    @property
    def reuses_station(self) -> bool:
        return self._head.reuse_port is not None

    def may_fit(self, latitude: Latitude) -> bool:
        """Necessary screen from initial wire cursor and hulls; never skips valid fits."""
        from .lat_layout import hubs_clear

        m = len(self._items)
        west, east, low, high, south, north = _fixed_bounds(
            self._head, m, len(self._arm_layers), self._ends, self._poles,
        )
        half = latitude.cells // 2
        if east - west + 1 > half:
            return False
        origin = latitude.row - (low + high + 1) // 2
        first, last = origin + south, origin + north
        if first < latitude.min_row or last > latitude.max_row:
            return False
        narrow, wide = scale_range(first, last, latitude.segments)
        if narrow < 0.845 or wide > 1.14:
            return False
        host = _HUB[self._station], 0, origin, latitude.segments
        if self._head.supply and self._head.supply.source:
            sx, sy = self._head.supply.source
            depot = _HUB[self._spray.delivery], sx, origin + sy, latitude.segments
            if not hubs_clear(host, depot):
                return False
        if self.estimate.width >= half and not hubs_clear(host, (host[0], self.estimate.width, origin, host[3])):
            return False
        return True

    def _hub(self, fan: Fanout, reuse_port: int | None) -> Building:
        requested = list(self._items)
        ports = {lane.port: item for a in fan.arms for item, lane in zip(self._items, a.lanes, strict=True)}
        if reuse_port is not None:
            if self._spray.item not in requested:
                requested.append(self._spray.item)
            ports[reuse_port] = self._spray.item
        settings = station_params(self._station, requested, [], ports,
                                  output_stack=self._upgrades.station_stack)
        hub = MACHINES[_HUB[self._station]]
        return Building(hub.id, hub.model, 0, 0, params=settings)

    def row(self) -> layout.Row:
        """Materialize the selected straight research-mode array."""
        head = self._head
        m = len(self._items)
        buildings = [self._hub(head.fan, head.reuse_port)]
        buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in head.poles)
        for arm in head.fan.arms:
            d = arm.direction
            indices = []
            for item, lane, end in zip(self._items, arm.lanes, self._ends, strict=True):
                path = list(lane.lead)
                path.extend((arm.x + d * x, lane.y, 0) for x in range(end + 1))
                first, _ = belt_path(buildings, self._belt, path, item, True, 0, lane.port)
                indices.append({x: first + len(lane.lead) + x for x in range(end + 1)})
                if self._spray:
                    buildings.append(coater(d * (head.bus_x + 1), lane.y, 90 if d == 1 else 270))
            buildings.extend(Building(_POLE.id, _POLE.model, arm.x + d * u, arm.y + d * v)
                             for u, v in self._poles)
            _append_bank(buildings, m, arm.x, arm.y, d, tuple(indices), self._machine, self._sorter,
                         self._arm_layers, 6)
        exposed = arrays.finish(buildings, head.supply, head.warps, head.stock, self._left, head.bottom)
        e = self.estimate
        return layout.Row(e.width, e.height, e.capacity, e.counts.copy(), buildings, exposed, output_coaters=0)

    def compact_rows(self) -> Iterator[layout.Row]:
        """Try pitch-5 tightening, same-side relayout, and serpentine folds."""
        yield from _close_variants(self)
        yield from _folded_variants(self)


def _network_ok(towers: tuple[Cell, ...]) -> bool:
    if not towers:
        return False
    links = {pole: [] for pole in towers}
    for a, b in combinations(towers, 2):
        d2 = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
        if d2 < 9:
            return False
        if d2 <= 289:
            links[a].append(b)
            links[b].append(a)
    queue = [towers[0]]
    while queue:
        cur = queue.pop()
        queue.extend(links.pop(cur, ()))
    return not links


def _close_variants(cand: Candidate) -> Iterator[layout.Row]:
    """Tighten horizontal lab spacing to 5 cells using shared exterior pole rows."""
    m = len(cand._items)
    spec = _SPECS[m]
    bases = len(cand._arm_layers)
    if bases < 2:
        return
    pitch = 5
    ends = _bank_ends(m, bases, pitch)
    bank_poles = _bank_poles(m, bases, pitch)
    bank_w = _bank_width(m, bases, pitch)
    start = 16 if cand._spray else 11
    old_arms = cand._head.fan.arms
    # Re-space parallel arms to the pitch-5 strip spacing so adjacent strips
    # share one exterior pole row rather than colliding.
    step = spec.close_spacing
    rebuilt = []
    for a in old_arms:
        idx = round(a.y / spec.spacing) if a.y else 0
        ny = idx * step
        d = a.direction
        if m == 1:
            routes = {
                (1, -2): (8, ((1, -4), (1, ny))), (1, -1): (9, ((4, -1), (4, ny))),
                (1, 0): (10, ((4, 0),)), (1, 1): (11, ((4, 1), (4, ny))),
                (1, 2): (0, ((1, 4), (1, ny))), (1, 3): (1, ((0, 4), (0, ny))),
                (-1, 3): (2, ((-1, 4), (-1, ny))), (-1, 2): (3, ((-4, 1), (-4, ny))),
                (-1, 1): (4, ((-4, 0), (-5, 0), (-5, ny))), (-1, 0): (5, ((-4, -1), (-6, -1), (-6, 0))),
                (-1, -1): (6, ((-1, -4), (-1, ny))), (-1, -2): (7, ((0, -4), (0, ny))),
            }
            if (d, idx) not in routes:
                return
            port, pts = routes[d, idx]
            lanes = (_lead(port, (*pts, (d * start, ny))),)
        elif m == 2:
            if idx == 0:
                routes = ((9, (4, -1)), (10, (4, 0)))
            elif d * idx > 0:
                routes = ((11, (4, 1), (4, d * ny - 1)), (0, (1, 4), (2, 4), (2, d * ny)))
            else:
                routes = ((7, (0, -4), (0, d * ny - 1)), (8, (1, -4), (1, d * ny)))
            lanes = tuple(_trace(p, d, (*pts, (start, d * ny + dy)))
                          for (p, *pts), dy in zip(routes, spec.ys, strict=True))
        elif m == 3:
            if idx == 0:
                routes = ((9, (4, -1)), (10, (4, 0)), (11, (4, 1)))
            elif d * idx > 0:
                routes = tuple((i, (1 - i, 4), (1 - i, d * ny - 1 + i)) for i in range(3))
            else:
                routes = tuple((6 + i, (i - 1, -4), (i - 1, d * ny - 1 + i)) for i in range(3))
            lanes = tuple(_trace(p, d, (*pts, (start, d * ny + dy)))
                          for (p, *pts), dy in zip(routes, spec.ys, strict=True))
        elif m == 4:
            lanes = a.lanes
            ny = a.y
        else:
            lanes = a.lanes
            ny = a.y
        rebuilt.append(Arm(d * start, ny, d, lanes, (d * 7, ny + d * spec.pole_y)))
    fan = _make_fanout(tuple(rebuilt))
    if fan is None:
        return
    # Deduplicate shared exterior poles across adjacent strips on each side.
    arm_poles = tuple(dict.fromkeys((a.x + a.direction * u, a.y + a.direction * v)
                                    for a in fan.arms for u, v in bank_poles))
    head_poles = tuple(a.tower for a in fan.arms)
    if not _network_ok(head_poles + arm_poles):
        return
    below = abs(min(spec.close_poles)) + 1
    above = max(spec.close_poles) + 2
    head = _service_head(fan, head_poles, cand._station, cand._items, cand._spray,
                         cand._belt, cand._sorter, cand._upgrades, cand.warpers, cand.box_fallback,
                         below, above, 11, require_reuse=cand.reuses_station)
    if head is None:
        return
    left = head.left
    if any(a.x < 0 for a in fan.arms):
        left = min(left, -start - bank_w)
    right = max(head.right, start + bank_w)
    # Keep opposing exterior pole rows at least 3 cells apart across vertical repeats.
    min_py = min(y for _, y in arm_poles)
    max_py = max(y for _, y in arm_poles)
    bottom = min(head.bottom, min_py - 1)
    top = max(head.top, max_py + 2, bottom + (max_py - min_py + 3))
    width, height = right - left, top - bottom
    if width > MAX_WIDTH or height > MAX_HEIGHT or width * height > cand.estimate.width * cand.estimate.height:
        return
    buildings = [cand._hub(fan, head.reuse_port)]
    buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in head_poles)
    buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in arm_poles)
    for arm in fan.arms:
        d = arm.direction
        indices = []
        for item, lane, end in zip(cand._items, arm.lanes, ends, strict=True):
            path = list(lane.lead)
            path.extend((arm.x + d * x, lane.y, 0) for x in range(end + 1))
            first, _ = belt_path(buildings, cand._belt, path, item, True, 0, lane.port)
            indices.append({x: first + len(lane.lead) + x for x in range(end + 1)})
            if cand._spray:
                buildings.append(coater(d * (head.bus_x + 1), lane.y, 90 if d == 1 else 270))
        _append_bank(buildings, m, arm.x, arm.y, d, tuple(indices), cand._machine, cand._sorter,
                     cand._arm_layers, pitch)
    ports = arrays.finish(buildings, head.supply, head.warps, head.stock, left, bottom)
    counts = dict(Counter(b.item for b in buildings))
    if cand._spray and head.supply and head.supply.max_rate / cand._spray.per_cycle(cand._recipe) < cand.estimate.capacity:
        return
    yield layout.Row(width, height, cand.estimate.capacity, counts, buildings, ports, output_coaters=0)


def _bend(port: int, y: int) -> tuple[Cell, ...]:
    if port == 11:
        return (4, 1), (4, y)
    if port == 9:
        return (4, -1), (4, y)
    if port < 3:
        x = 1 - port
        return (x, 4), (x, y)
    if port >= 6:
        x = port - 7
        return (x, -4), (x, y)
    x = -4 - (port - 3 if y > 0 else 5 - port)
    return (-4, 4 - port), (x, 4 - port), (x, y)


def _fold_parts(bases: int, nbanks: int, runs: int) -> tuple[int, ...]:
    pairs, tail = divmod(bases, nbanks)
    each, extra = divmod(pairs, runs)
    return tuple(nbanks * (each + int(i < extra)) + (tail if i == runs - 1 else 0) for i in range(runs))


def _fold_arm(m: int, bases: int, runs: int, sign: int, pitch: int):
    """Build serpentine passes for one science arm in local east-facing coordinates."""
    spec = _SPECS[m]
    nbanks = len(spec.banks)
    if runs > max(1, bases // nbanks):
        return None
    sizes = _fold_parts(bases, nbanks, runs)
    xs, ys, spans = [0], [0], []
    for j, size in enumerate(sizes):
        d = 1 if j % 2 == 0 else -1
        last = max(_bank_center(i, m, pitch)[0] for i in range(max(0, size - nbanks), size))
        # Clear the last lab body (+3) and any trailing pitch-6 gap pole (+3).
        span = last + (4 if pitch == 6 else 3)
        spans.append(span)
        xs.append(xs[-1] + d * span)
        if m == 2:
            step = (11 if d == sign else 13) if pitch == 6 else (12 if d == sign else 14)
        elif m == 5:
            step = (11 if d == sign else 9) if pitch == 6 else (12 if d == sign else 10)
        else:
            step = spec.spacing if pitch == 6 else spec.close_spacing
        ys.append(ys[-1] + sign * step)
    overhang = m
    shift = -min(0, xs[-1], *(u - overhang for u in xs[2:-1:2]))
    xs = [u + shift for u in xs]
    passes = []
    for i, size in enumerate(sizes):
        d = 1 if i % 2 == 0 else -1
        passes.append((xs[i], ys[i], d, spans[i], _bank_ends(m, size, pitch), size))
    paths = []
    for i, lane_y in enumerate(spec.ys):
        path = [(0, lane_y)]
        for j, (px0, py0, d, span, ends, _) in enumerate(passes):
            if j + 1 == len(passes):
                end = px0 + d * ends[i]
            else:
                rank = m - 1 - i if d == sign else i
                end = px0 + d * (span + rank + 1)
            cx, cy = path[-1]
            path.extend((u, cy) for u in range(cx + d, end + d, d))
            if j + 1 < len(passes):
                ny = passes[j + 1][1] - d * lane_y
                path.extend((end, v) for v in range(cy + sign, ny + sign, sign))
        paths.append(tuple(path))
    towers = []
    for px0, py0, d, _, _, size in passes:
        for u, v in _bank_poles(m, size, pitch):
            towers.append((px0 + d * u, py0 + d * v))
    towers = tuple(dict.fromkeys(towers))
    right = max([xs[-1], *(u + overhang + 1 for u in xs[1:-1:2]),
                 *(x + 2 for x, _ in towers)])
    below = spec.below if pitch == 6 else abs(min(spec.close_poles)) + 1
    above = spec.above if pitch == 6 else max(spec.close_poles) + 2
    bottom = min(py0 - (below if d == 1 else above - 1) for _, py0, d, _, _, _ in passes)
    top = max(py0 + (above if d == 1 else below + 1) for _, py0, d, _, _, _ in passes)
    if pitch == 5:
        min_py, max_py = min(y for _, y in towers), max(y for _, y in towers)
        bottom = min(bottom, min_py - 1)
        top = max(top, max_py + 2)
    return tuple(paths), tuple(passes), towers, right, bottom, top


def _east_fanouts(cand: Candidate, pitch_y: int, start: int) -> Iterator[Fanout]:
    """Place all arms east of the station, splitting outer ports north and south."""
    m = len(cand._items)
    spec = _SPECS[m]
    ys = spec.ys
    if m == 1:
        e0 = _arm_m1(1, 0, start)
        north, south = (11, 0, 1, 2, 3, 4, 5), (9, 8, 7, 6, 5, 4, 3)
    elif m == 2:
        e0 = Arm(start, 0, 1, tuple(_trace(p, 1, (*pts, (start, dy)))
                 for (p, *pts), dy in zip(((9, (4, -1)), (10, (4, 0))), ys, strict=True)), (7, spec.pole_y))
        north, south = (11, 0, 1, 2, 3, 4, 5), (8, 7, 6, 5, 4, 3)
    elif m == 3:
        e0 = Arm(start, 0, 1, tuple(_trace(p, 1, (*pts, (start, dy)))
                 for (p, *pts), dy in zip(((9, (4, -1)), (10, (4, 0)), (11, (4, 1))), ys, strict=True)), (7, spec.pole_y))
        north, south = (0, 1, 2, 3, 4, 5), (8, 7, 6, 5, 4, 3)
    elif m == 4:
        lo, lower, upper, hi = ys
        e0 = Arm(start, 0, 1, tuple(_trace(p, 1, (*pts, (start, dy))) for (p, *pts), dy in zip((
            (8, (1, -4), (5, -4), (5, lo)), (9, (4, -1), (4, lower)),
            (10, (4, 0), (5, 0), (5, upper)), (11, (4, 1), (4, hi)),
        ), ys, strict=True)), (7, 0))
        north, south = (0, 1, 2, 3, 4, 5), (7, 6, 5, 4, 3)
    else:
        e0 = _arm_m5(1, 0, start)
        north, south = (1, 2, 3, 4, 5), (7, 6, 5, 4, 3)

    for above in range(cand.arms):
        below = cand.arms - 1 - above
        if above * m > len(north) or below * m > len(south):
            continue
        arms = [e0]
        for side, ports, total in ((1, north, above), (-1, south, below)):
            for i in range(total):
                y = side * (i + 1) * pitch_y
                group = ports[i * m:(i + 1) * m][::side]
                lanes = tuple(_trace(p, 1, (*_bend(p, y + dy), (start, y + dy)))
                              for p, dy in zip(group, ys, strict=True))
                arms.append(Arm(start, y, 1, lanes, (7, y + spec.pole_y)))
        fan = _make_fanout(tuple(arms))
        if fan is not None:
            yield fan


def _bridge_poles(fan: Fanout, fold_towers: tuple[Cell, ...]) -> tuple[Cell, ...] | None:
    posts = tuple(a.tower for a in fan.arms)
    banks = tuple(dict.fromkeys((a.x + x, a.y + y) for a in fan.arms for x, y in fold_towers))
    if _network_ok(posts + banks):
        return posts
    for lo, hi in pairwise(sorted(y for _, y in posts)):
        while hi - lo > 17:
            lo += min(14, (hi - lo) // 2)
            if (7, lo) in fan.occupied:
                return None
            posts += ((7, lo),)
    return posts if _network_ok(posts + banks) else None


def _folded_variants(cand: Candidate) -> Iterator[layout.Row]:
    """All-east same-side relayout and serpentine passes under the 84-row bound."""
    m = len(cand._items)
    if cand.arms * m > 12 or cand.arms > (6 if m <= 2 else 4 if m == 3 else 3 if m == 4 else 2):
        return
    bases = len(cand._arm_layers)
    short = (cand._spray is not None and not cand._spray.self_spray
             and (cand._spray.delivery in ("belt", "box") or cand.reuses_station))
    start = 11 if (not cand._spray or short) else 16
    bus_x = 6 if short else 11
    nbanks = len(_SPECS[m].banks)
    max_runs = min(8, max(1, bases // nbanks))
    for pitch in (6, 5):
        if pitch == 5 and bases < 2:
            continue
        for sign in (1, -1):
            for runs in range(1, (2 if pitch == 5 else max_runs + 1)):
                folded = _fold_arm(m, bases, runs, sign, pitch)
                if folded is None:
                    continue
                paths, passes, f_towers, f_right, f_bottom, f_top = folded
                strip_h = f_top - f_bottom
                if strip_h * cand.arms > MAX_HEIGHT:
                    break
                for fan in _east_fanouts(cand, strip_h, start):
                    poles = _bridge_poles(fan, f_towers)
                    if poles is None:
                        continue
                    head = _service_head(
                        fan, poles, cand._station, cand._items, cand._spray, cand._belt, cand._sorter,
                        cand._upgrades, cand.warpers, cand.box_fallback, -f_bottom, f_top, bus_x,
                        require_reuse=cand.reuses_station,
                    )
                    if head is None:
                        continue
                    if (cand._spray and head.supply
                            and head.supply.max_rate / cand._spray.per_cycle(cand._recipe) < cand.estimate.capacity):
                        continue
                    left = head.left
                    right = max(head.right, start + f_right)
                    bottom = min(head.bottom, min(a.y + f_bottom for a in fan.arms))
                    top = max(head.top, max(a.y + f_top for a in fan.arms))
                    if pitch == 5:
                        ys_p = [a.y + y for a in fan.arms for _, y in f_towers]
                        top = max(top, bottom + (max(ys_p) - min(ys_p) + 3))
                    width = max(STATION_PITCH[cand._station], right - left)
                    height = max(STATION_PITCH[cand._station], top - bottom)
                    if (width > MAX_WIDTH or height > MAX_HEIGHT
                            or width * height > cand.estimate.width * cand.estimate.height):
                        continue
                    buildings = [cand._hub(fan, head.reuse_port)]
                    buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in poles)
                    arm_poles = tuple(dict.fromkeys((a.x + u, a.y + v) for a in fan.arms for u, v in f_towers))
                    buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in arm_poles)
                    for arm in fan.arms:
                        indices = []
                        for item, lane, local in zip(cand._items, arm.lanes, paths, strict=True):
                            path = list(lane.lead)
                            path.extend((arm.x + u, arm.y + v, 0) for u, v in local)
                            first, _ = belt_path(buildings, cand._belt, path, item, True, 0, lane.port)
                            indices.append(dict(zip(local, range(first + len(lane.lead), first + len(path)),
                                                    strict=True)))
                            if cand._spray:
                                buildings.append(coater(bus_x + 1, lane.y, 90))
                        first_base = 0
                        for px0, py0, d, _, ends, size in passes:
                            sub = tuple({u: lookup[px0 + d * u, py0 + d * dy] for u in range(end + 1)}
                                        for lookup, dy, end in zip(indices, _SPECS[m].ys, ends, strict=True))
                            _append_bank(buildings, m, arm.x + px0, arm.y + py0, d, sub, cand._machine,
                                         cand._sorter, cand._arm_layers[first_base:first_base + size], pitch)
                            first_base += size
                    ports = arrays.finish(buildings, head.supply, head.warps, head.stock, left, bottom)
                    counts = dict(Counter(b.item for b in buildings))
                    yield layout.Row(width, height, cand.estimate.capacity, counts, buildings, ports,
                                     output_coaters=0)


def candidates(
    recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, station: str, *,
    spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
    max_lab_height: int | None = None, warpers: str = "none",
    box_fallback: bool = False, limit: int | None = None, centered: bool = False,
) -> Iterator[Candidate]:
    """Enumerate parallel research-mode lab arrays for 1 to 5 input matrices."""
    if (not isinstance(recipe, Recipe) or recipe.id != 0 or recipe.kind != "lab" or recipe.outputs
            or not 1 <= len(recipe.inputs) <= 5 or recipe.seconds <= 0
            or machine.kind != "lab" or belt.kind != "belt" or sorter.kind != "sorter"
            or station not in _HUB or len(recipe.inputs) > STATION_SLOTS[station]):
        return
    if any(i not in MATRICES or q <= 0 for i, q in recipe.inputs.items()):
        return
    if spray is not None:
        if spray.mode == "speed":
            raise ValueError("research-mode labs support extra-hash proliferation only, not speedup")
        if spray.target == "outputs":
            raise ValueError("research-mode labs have no outputs to coat")
        if not (spray.target in ("inputs", "both")
                and any(spray.coats(recipe, i, demand=True) for i in recipe.inputs)):
            spray = None
    height = upgrades.lab_cap if max_lab_height is None else max_lab_height
    if type(height) is not int or not 1 <= height <= upgrades.lab_cap:
        raise ValueError(f"maximum lab height must be between 1 and {upgrades.lab_cap}")

    m = len(recipe.inputs)
    spec = _SPECS[m]
    items = tuple(sorted(recipe.inputs, key=recipe.inputs.get, reverse=True))
    heads = _heads(m, items, station, spray, belt, sorter, upgrades, warpers, box_fallback, centered)
    if not heads:
        return

    # Both lab tiers consume matrices at the same 1x research speed, and spray
    # adds bonus hashes without accelerating matrix consumption per lab.
    machine_rate = Fraction(60) / recipe.seconds
    base_rate = min(60 * upgrades.sorter_rate(sorter, spec.max_reach, station, True) / recipe.inputs[i]
                    for i in items)
    shared_rate = min(60 * upgrades.belt_rate(belt, sorter, station, True) / recipe.inputs[i] for i in items)
    limits = Limits(machine_rate, base_rate, shared_rate)
    spray_cost = spray.per_cycle(recipe) if spray else Fraction(0)
    start = 16 if spray else 11

    for bases in count(1):
        if (bases - 1) * min(machine_rate * height, base_rate) >= shared_rate:
            break
        bank_w = _bank_width(m, bases, 6)
        if start + bank_w + 5 > MAX_WIDTH:
            break
        ends = _bank_ends(m, bases, 6)
        bank_poles = _bank_poles(m, bases, 6)
        belt_nodes = sum(e + 1 for e in ends)
        base_sorters = bases * m
        base_poles = len(bank_poles)
        any_fit = False
        for head in heads:
            arms = head.fan.arms
            n = len(arms)
            left = head.left
            if any(a.x < 0 for a in arms):
                left = min(left, -start - bank_w)
            right = max(head.right, start + bank_w)
            width = right - left
            if width > MAX_WIDTH:
                continue
            any_fit = True
            fixed = head.counts.copy()
            fixed[sorter.id] = fixed.get(sorter.id, 0) + n * base_sorters
            fixed[2201] = fixed.get(2201, 0) + n * base_poles
            fixed[belt.id] = fixed.get(belt.id, 0) + n * belt_nodes
            fixed_total = sum(fixed.values())
            if limit is not None and fixed_total >= limit:
                continue
            available = limits
            if spray_cost and head.supply:
                cap = head.supply.max_rate / (spray_cost * n)
                available = replace(limits, shared=min(limits.shared, cap))
            for layers, rate in available.stacks(bases, height):
                installed = n * sum(layers)
                if limit is not None and fixed_total + installed > limit:
                    break
                counts = fixed | {machine.id: installed}
                estimate = layout.Estimate(width, head.top - head.bottom, rate * n, counts, output_coaters=0)
                yield Candidate(
                    estimate, installed, layers * n, head, recipe, machine, belt, sorter, station,
                    spray, upgrades, items, layers, ends, bank_poles, left, warpers, box_fallback,
                )
        if not any_fit:
            break
