"""Parallel multi-row Ray Receiver arrays sharing one ILS or PLS hub.

Facing receiver rows share a central unstacked Critical Photon return belt
(T-merging via belt slots 2 and 3). When lensed, one or two shared serpentine
lens trunks feed port-1 stubs via 1-cell belt-to-belt sorters, and Ray
Receivers themselves act as power nodes along every row.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from itertools import count, pairwise
from math import hypot

from . import array_spray, arrays, layout, warpers
from ._fanout import Arm, Cell, Fanout, Lane
from .catalog import MACHINES, STATION_SLOTS, Machine, Recipe
from .codec import Building
from .packing import MAX_HEIGHT, MAX_WIDTH
from .photons import (
    LENS_ITEMS, RAY_RECEIVER, emit_lens_tap, emit_photon_tap, port_pos, receiver_building, receiver_rate,
)
from .planet import CELL_METRES, Latitude, scale_range
from .proliferation import Spray
from .shared_routes import mouth
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import Point, belt_path, coater, emit_belt

_PHOTON = 1208
_HUB = {"ils": 2104, "pls": 2103}
_POLE = MACHINES[2201]
_PAIR_SPACING = 16
_DISH_DIAMETER = 2 * 4.7 / CELL_METRES  # 9.40 m dish cross in equatorial cells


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


def _photon_arm(direction: int, y: int, start: int) -> Arm:
    """One photon return belt lead; outer leads offset past x=±1 to keep ports 1 and 7 clear."""
    routes = {
        (1, -32): (8, ((1, -4), (2, -4), (2, -32))),
        (1, -16): (9, ((4, -1), (4, -16))),
        (1, 0): (10, ((4, 0),)),
        (1, 16): (11, ((4, 1), (4, 16))),
        (1, 32): (0, ((1, 4), (2, 4), (2, 32))),
        (-1, 32): (2, ((-1, 4), (-2, 4), (-2, 32))),
        (-1, 16): (3, ((-4, 1), (-4, 16))),
        (-1, 0): (4, ((-4, 0),)),
        (-1, -16): (5, ((-4, -1), (-4, -16))),
        (-1, -32): (6, ((-1, -4), (-2, -4), (-2, -32))),
    }
    port, pts = routes[direction, y]
    lane = _lead(port, (*pts, (direction * start, y)))
    return Arm(direction * start, y, direction, (lane,), (direction * 7, y + direction))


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


@lru_cache(maxsize=8)
def _fanouts(start: int) -> tuple[Fanout, ...]:
    """Balanced subsets of up to 5 east + 5 west facing-pair return belts."""
    rows = (-32, -16, 0, 16, 32)
    east = {y: _photon_arm(1, y, start) for y in rows}
    west = {y: _photon_arm(-1, y, start) for y in rows}
    results = []
    for lo_e in range(3):
        for hi_e in range(2, 5):
            e = tuple(east[y] for y in rows[lo_e:hi_e + 1])
            fan = _make_fanout(e)
            if fan is not None:
                results.append(fan)
            for lo_w in range(max(0, lo_e - 1), min(3, lo_e + 2)):
                for hi_w in range(max(2, hi_e - 1), min(5, hi_e + 2)):
                    w = tuple(west[y] for y in rows[lo_w:hi_w + 1])
                    fan = _make_fanout(e + w)
                    if fan is not None:
                        results.append(fan)
    return tuple(results)


def _corridor(port: int, top: int) -> set[Cell]:
    x = -2 if port == 2 else 1 - port
    return {(1 - port, 4)} | {(x, y) for y in range(4, top + 1)}


def _warp_port(fan: Fanout, taken_ports: set[int], taken_cells: set[Cell], kind: str):
    for port in ((7, 1, 4) if kind == "box" else (7, 1, 4, 6, 8, 2, 0)):
        if port in taken_ports:
            continue
        dx, dy = ((0, 1), (-1, 0), (0, -1))[port // 3]

        def at(distance, offset):
            return dx * distance + dy * offset, dy * distance - dx * offset

        if any(at(d, 1 - port % 3) in taken_cells for d in range(4, 8)):
            continue
        if kind == "belt":
            return port, None
        if any(at(d, j) in taken_cells for d in range(5, 8) for j in (-1, 1)):
            continue
        for offset in (-3, 3):
            tower = at(6, offset)
            if tower not in taken_cells:
                return port, tower
    return None


def _warpers(fan, taken_ports, taken_cells, station, spray, supply, items, policy, box_fallback, belt, sorter):
    if policy == "none":
        return (), ()
    feeds = []
    stock = []
    if station == "ils":
        fits = len(items | {1210}) <= STATION_SLOTS["ils"]
        if policy in ("auto", "ils") and fits:
            stock.append((0, 0))
        elif policy == "ils":
            return None
        else:
            kind = ("box" if box_fallback else "belt") if policy == "auto" else policy
            service = _warp_port(fan, taken_ports, taken_cells, kind)
            if not service:
                return None
            port, tower = service
            feeds.append(warpers.plan(belt, sorter, port=port, kind=kind, tower=tower))
    if supply and supply.source and spray.delivery == "ils":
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
    dual_lens: bool  # True: port 7 feeds east lenses, port 1 feeds west lenses
    bridge_y: int | None  # non-None: single lens trunk bridges E->W at this Y
    coat_lens: bool
    coat_photon: bool
    counts: dict[int, int]  # fixed station/lead/service hardware, excluding receiver rows & lens trunks
    left: int
    bottom: int
    right: int
    top: int
    start: int
    bus_x: int
    conn_x: int


def _build_head(
    fan: Fanout, station: str, lens_item: int | None, spray: Spray | None,
    coat_lens: bool, coat_photon: bool, belt: Machine, sorter: Machine, upgrades: Upgrades,
    policy: str, box_fallback: bool, start: int, bus_x: int, conn_x: int,
    *, dual_lens: bool, require_reuse: bool | None = None,
    e_rows: tuple[int, ...] | None = None, w_rows: tuple[int, ...] | None = None,
    paired: bool = True,
) -> _Head | None:
    """Reserve lens ports, spray delivery, and warper feeds around a fanout."""
    e_arms = [a for a in fan.arms if a.direction == 1]
    w_arms = [a for a in fan.arms if a.direction == -1]
    e_ys = e_rows if e_rows is not None else tuple(sorted(a.y for a in e_arms))
    w_ys = w_rows if w_rows is not None else tuple(sorted(a.y for a in w_arms))
    lensed = lens_item is not None
    if dual_lens and (not lensed or not w_ys):
        return None
    if lensed and 7 in fan.ports:
        return None
    if dual_lens and 1 in fan.ports:
        return None

    taken_ports = set(fan.ports)
    taken_cells = set(fan.occupied)
    if lensed:
        taken_ports.add(7)
        for y in range(-4, min(e_ys) - 8, -1):
            taken_cells.add((0, y))
        for x in range(1, conn_x):
            taken_cells.add((x, min(e_ys) - 7))
    if dual_lens:
        taken_ports.add(1)
        for y in range(4, max(w_ys) + 8):
            taken_cells.add((0, y))
        for x in range(-1, -conn_x, -1):
            taken_cells.add((x, max(w_ys) + 7))

    max_fan_y = max((y for _, y in fan.occupied), default=3)
    reuse = None
    if spray:
        base_items = {_PHOTON} | ({lens_item} if lensed else set())
        needed = base_items | {spray.item}
        if station == "ils" and policy == "ils":
            needed.add(1210)
        can_reuse = (station == spray.delivery and len(needed) <= STATION_SLOTS[station]
                     and require_reuse is not False)
        if can_reuse:
            ports = (2, 1, 0) if (policy == "box" or box_fallback) and station == "ils" else (1, 2, 0)
            reuse = next((p for p in ports if p not in taken_ports
                          and taken_cells.isdisjoint(_corridor(p, max_fan_y + 3))), None)
        if require_reuse is True and reuse is None:
            return None

    stored_items = {_PHOTON} | ({lens_item} if lensed else set()) | ({spray.item} if reuse is not None else set())
    warp_ports = taken_ports | ({reuse} if reuse is not None else set())
    warp_cells = taken_cells | (_corridor(reuse, max_fan_y + 3) if reuse is not None else set())
    primary = _warpers(fan, warp_ports, warp_cells, station, spray, None, stored_items,
                       policy, box_fallback, belt, sorter)
    if primary is None:
        return None

    bridge_y = None
    if lensed and w_ys and not dual_lens:
        bridge_y = max(max(e_ys) + 7, max(w_ys) + 7, *(feed.top for feed in primary[0]))

    poles = list(a.tower for a in fan.arms)
    if coat_lens:
        poles.append((7, min(e_ys) - 6))
        if dual_lens:
            poles.append((-7, max(w_ys) + 6))
    poles = tuple(dict.fromkeys(poles))

    supply = None
    coaters = 0
    if spray:
        e_coat_ys = [a.y for a in e_arms] if coat_photon else []
        w_coat_ys = [a.y for a in w_arms] if coat_photon else []
        if coat_lens:
            e_coat_ys.append(min(e_ys) - 7)
            if dual_lens:
                w_coat_ys.append(max(w_ys) + 7)
        coaters = len(e_coat_ys) + len(w_coat_ys)
        buses = []
        if e_coat_ys:
            buses.append((bus_x, min(e_coat_ys), max(e_coat_ys)))
        if w_coat_ys:
            buses.append((-bus_x, min(w_coat_ys), max(w_coat_ys)))
        if not buses:
            return None
        # Keep the east spray ramp above east cargo, west bridge, fan leads,
        # and any warper bay; dual_lens west lane stays in x <= 0 so it never
        # meets the east spray box at x = bus_x.
        clear_candidates = [3, max_fan_y, *(feed.top - 1 for feed in primary[0])]
        if e_coat_ys:
            clear_candidates.append(max(e_coat_ys))
        if bridge_y is not None:
            clear_candidates.append(bridge_y)
        if reuse is not None or spray.self_spray or (spray.delivery in _HUB and reuse is None):
            if dual_lens:
                clear_candidates.append(max(w_ys) + 7)
        clear_y = max(clear_candidates)
        if spray.self_spray:
            clear_y += 2
        turn_candidates = [-5, *(lo - 2 for _, lo, _ in buses), *(feed.bottom - 1 for feed in primary[0])]
        if coat_lens:
            turn_candidates.append(min(e_ys) - 8)
        turn_y = min(turn_candidates)
        try:
            supply = array_spray.route(
                spray, belt, sorter, station=station, reuse_port=reuse,
                buses=tuple(buses), towers=poles, upgrades=upgrades,
                clear_y=clear_y, turn_y=turn_y,
            )
        except ValueError:
            return None
        if reuse is not None and not taken_cells.isdisjoint(_corridor(reuse, clear_y + 3)):
            return None

    service = _warpers(fan, warp_ports, warp_cells, station, spray, supply, stored_items,
                       policy, box_fallback, belt, sorter)
    if service is None:
        return None
    feeds, stock = service

    pitch = STATION_PITCH[station]
    left = min(-5, *(x for x, _ in fan.occupied))
    right = pitch - 5
    all_ys = (*e_ys, *w_ys)
    # Dish overhangs reach 3.74 cells past ±4 receiver centers -> ±8 inclusive
    # (or only south dish -8..0 for single-row centered arms).
    bottom = min(min(all_ys) - 8, -5)
    top = max(max(all_ys) + (9 if paired else 1), 5)
    if bridge_y is not None:
        top = max(top, bridge_y + 1)
    if dual_lens:
        top = max(top, max(w_ys) + 8)
    counts = Counter({_HUB[station]: 1, 2201: len(poles),
                      belt.id: sum(len(lane.lead) for a in fan.arms for lane in a.lanes)})
    if coaters:
        counts[2313] = coaters
    for extra in (supply, *feeds):
        if extra:
            counts.update(extra.counts)
            left, bottom = min(left, extra.left), min(bottom, extra.bottom)
            right, top = max(right, extra.right), max(top, extra.top)
    hub_span = supply.source[1] if supply and supply.source else 0
    top = max(top, bottom + hub_span + pitch)
    if top - bottom > MAX_HEIGHT:
        return None
    return _Head(fan, poles, supply, reuse, feeds, stock, dual_lens, bridge_y,
                 coat_lens, coat_photon, dict(counts), left, bottom, right, top, start, bus_x, conn_x)


def _frontier(heads: list[_Head], belt_id: int, centered: bool):
    groups = {}
    for h in heads:
        hardware = frozenset((i, n) for i, n in h.counts.items() if i not in (belt_id, 2201))
        has_west = any(a.x < 0 for a in h.fan.arms)
        key = (len(h.fan.arms), hardware, has_west, h.dual_lens)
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
def _heads(lens_item, station, spray, coat_lens, coat_photon, belt, sorter, upgrades,
           policy, box_fallback, centered: bool) -> tuple[_Head, ...]:
    start = 16 if spray else 11
    conn_x = 14 if spray else 10
    heads = []
    for fan in _fanouts(start):
        # Prefer a single lens port (fewer coaters and eligible for all-east
        # compaction); only add a second lens port when 5-pair sprayed E+W
        # layouts would otherwise exceed the 84-row height bound with a bridge.
        single = _build_head(fan, station, lens_item, spray, coat_lens, coat_photon, belt, sorter,
                             upgrades, policy, box_fallback, start, 11, conn_x, dual_lens=False)
        if single is not None:
            heads.append(single)
        elif lens_item is not None:
            dual = _build_head(fan, station, lens_item, spray, coat_lens, coat_photon, belt, sorter,
                               upgrades, policy, box_fallback, start, 11, conn_x, dual_lens=True)
            if dual is not None:
                heads.append(dual)
    return tuple(_frontier(heads, belt.id, centered))


def _cardinal_path(waypoints: list[Point]) -> list[Point]:
    """Expand consecutive axis-aligned (x, y, z) waypoints into 1-cell belt steps."""
    out = [waypoints[0]]
    for (x, y, z), (u, v, w) in pairwise(waypoints):
        dx, dy = u - x, v - y
        steps = abs(dx) + abs(dy)
        if not (dx == 0 or dy == 0):
            raise ValueError("lens path requires cardinal segments")
        if steps == 0:
            continue
        for k in range(1, steps + 1):
            out.append((x + dx * k // steps, y + dy * k // steps, w if k == steps else z))
    return out


def _bridge_points(x0: int, x1: int, y: int, hop: bool) -> list[Point]:
    """East-to-west horizontal lens connector at y, optionally hopping x in [-3, +2]."""
    if not hop:
        return [(u, y, 0) for u in range(x0, x1 - 1, -1)]
    pts = []
    for u in range(x0, x1 - 1, -1):
        if -3 <= u <= 2:
            z = 1
        elif u in (-4, 3):
            z = 0.5
        else:
            z = 0
        pts.append((u, y, z))
    return pts


def _lens_serpentine(side: int, pairs: list[tuple[int, int, int, int]], conn_x: int, *,
                     up: bool) -> list[Point]:
    """Visit every populated lens trunk on one side without crossing any photon belt.

    Each pair is (cy, south_n, north_n, far_x), ordered south-to-north.
    """
    ordered = pairs if up else list(reversed(pairs))
    pts: list[Point] = []
    for idx, (cy, south_n, north_n, far_x) in enumerate(ordered):
        y1, y2 = (cy - 7, cy + 7) if up else (cy + 7, cy - 7)
        need_second = (north_n > 0 if up else south_n > 0) or idx + 1 < len(ordered)
        start_x = side * conn_x
        end_x = side * far_x
        step_x = side
        row1 = [(u, y1, 0) for u in range(start_x, end_x + step_x, step_x)]
        if pts:
            py = pts[-1][1]
            step_y = 1 if y1 > py else -1
            pts.extend((start_x, v, 0) for v in range(py + step_y, y1, step_y))
        pts.extend(row1)
        if need_second:
            step_y = 1 if y2 > y1 else -1
            pts.extend((end_x, v, 0) for v in range(y1 + step_y, y2 + step_y, step_y))
            pts.extend((u, y2, 0) for u in range(end_x - step_x, start_x - step_x, -step_x))
    return pts


def _lens_paths(head: _Head, e_pairs: list[tuple[int, int, int, int]],
                w_pairs: list[tuple[int, int, int, int]]) -> list[tuple[int, list[Point]]]:
    """Return [(station_port, full_belt_path), ...] for the shared lens trunks."""
    conn_x = head.conn_x
    e_min_y = e_pairs[0][0] - 7
    e_lead = list(mouth((0, 0), 7))
    e_lead.extend((0, v, 0) for v in range(-4, e_min_y - 1, -1))
    e_lead.extend((u, e_min_y, 0) for u in range(1, conn_x))
    e_body = _lens_serpentine(1, e_pairs, conn_x, up=True)
    if not w_pairs:
        return [(7, e_lead + e_body)]
    if head.dual_lens:
        w_max_y = w_pairs[-1][0] + 7
        w_lead = list(mouth((0, 0), 1))
        w_lead.extend((0, v, 0) for v in range(4, w_max_y + 1))
        w_lead.extend((u, w_max_y, 0) for u in range(-1, -conn_x, -1))
        w_body = _lens_serpentine(-1, w_pairs, conn_x, up=False)
        return [(7, e_lead + e_body), (1, w_lead + w_body)]
    # Single lens port bridges east -> west at head.bridge_y.
    full = e_lead + e_body
    # If East's last pair had only south receivers, return to conn_x along the top row.
    if full[-1][0] != conn_x:
        cy = e_pairs[-1][0]
        far_x = full[-1][0]
        full.extend((far_x, v, 0) for v in range(cy - 6, cy + 8))
        full.extend((u, cy + 7, 0) for u in range(far_x - 1, conn_x - 1, -1))
    by = head.bridge_y
    if full[-1][1] < by:
        full.extend((conn_x, v, 0) for v in range(full[-1][1] + 1, by + 1))
    full.extend(_bridge_points(conn_x - 1, -conn_x, by, head.reuse_port is not None))
    w_top = w_pairs[-1][0] + 7
    if by > w_top:
        full.extend((-conn_x, v, 0) for v in range(by - 1, w_top, -1))
    w_body = _lens_serpentine(-1, w_pairs, conn_x, up=False)
    if full[-1] == w_body[0]:
        w_body = w_body[1:]
    full.extend(w_body)
    return [(7, full)]


def _straight_photon_nodes(n: int, start: int, pitch: int, *, paired: bool = True) -> int:
    """Exact belt node count for one straight arm (excluding station lead)."""
    south, north = ((n + 1) // 2, n // 2) if paired else (n, 0)
    rx_0 = start + (pitch + 1) // 2
    rx_last = rx_0 + pitch * (south - 1)
    if north == 0:
        # South last receiver initiates straight to start; earlier south receivers T-merge.
        return 3 + (rx_last - start + 1) + 3 * (south - 1)
    # South last receiver initiates via (rx_last+1, y-1) -> (rx_last+1, y) -> straight to start;
    # every other receiver adds a 3-node tap (port, y±2, y±1).
    return 5 + (rx_last - start + 1) + 3 * (n - 1)


def _emit_straight_arm(
    buildings: list[Building], belt: Machine, sorter: Machine, arm: Arm,
    n: int, pitch: int, start: int, bus_x: int, coat_photon: bool,
    lens_item: int | None, lens_idx: dict[Cell, int], *, paired: bool = True,
) -> None:
    d = arm.direction
    cy = arm.y
    south, north = ((n + 1) // 2, n // 2) if paired else (n, 0)
    rx_0 = start + (pitch + 1) // 2
    rxs = [d * (rx_0 + pitch * col) for col in range(south)]
    rx_last = rxs[-1]

    s_rrs = []
    for rx in rxs:
        s_rrs.append(len(buildings))
        buildings.append(receiver_building(rx, cy - 4, 0))
    n_rrs = []
    for col in range(north):
        n_rrs.append(len(buildings))
        buildings.append(receiver_building(rxs[col], cy + 4, 180))

    if north == 0:
        path = [port_pos(rx_last, cy - 4, 0, 0), (rx_last, cy - 2, 0), (rx_last, cy - 1, 0)]
        path.extend((u, cy, 0) for u in range(rx_last, d * start - d, -d))
        path.extend(reversed(arm.lanes[0].lead))
    else:
        path = [
            port_pos(rx_last, cy - 4, 0, 0), (rx_last, cy - 2, 0), (rx_last, cy - 1, 0),
            (rx_last + d, cy - 1, 0), (rx_last + d, cy, 0),
        ]
        path.extend((u, cy, 0) for u in range(rx_last, d * start - d, -d))
        path.extend(reversed(arm.lanes[0].lead))

    p_first, _ = belt_path(buildings, belt, path, _PHOTON, False, 0, arm.lanes[0].port)
    buildings[p_first].input = s_rrs[-1]
    buildings[p_first].input_from_slot = 0
    if coat_photon:
        buildings.append(coater(d * (bus_x + 1), cy, 90 if d == 1 else 270))

    trunk = {u: idx for idx, (u, v, _) in enumerate(path, p_first) if v == cy}
    for col in range(south - 1):
        emit_photon_tap(buildings, belt, s_rrs[col], trunk[rxs[col]], x=rxs[col], y=cy - 4,
                        yaw=0, steps=2, merge_slot=2)
    for col in range(north):
        slot = 3 if col < south - 1 else 2
        emit_photon_tap(buildings, belt, n_rrs[col], trunk[rxs[col]], x=rxs[col], y=cy + 4,
                        yaw=180, steps=2, merge_slot=slot)

    if lens_item is not None:
        for col, rr in enumerate(s_rrs):
            emit_lens_tap(buildings, belt, sorter, rr, lens_idx[rxs[col], cy - 7], lens_item,
                          x=rxs[col], y=cy - 4, yaw=0)
        for col, rr in enumerate(n_rrs):
            emit_lens_tap(buildings, belt, sorter, rr, lens_idx[rxs[col], cy + 7], lens_item,
                          x=rxs[col], y=cy + 4, yaw=180)


def _fixed_bounds(head: _Head, n: int, pitch: int, lensed: bool, *, paired: bool = True):
    """Exact initial wire bounds and mandatory dish/station hulls for may_fit."""
    south_n, north_n = ((n + 1) // 2, n // 2) if paired else (n, 0)
    rx_0 = head.start + (pitch + 1) // 2
    rx_last = rx_0 + pitch * (south_n - 1)
    tip_x = rx_last + 4  # dish reaches +3.74; lens turn at +4
    west, east = -3, 3
    ys = [0]
    south, north = -3, 3
    ys.extend(y for _, y in head.poles)
    for a in head.fan.arms:
        d = a.direction
        tip = d * tip_x
        west, east = min(west, tip), max(east, tip)
        ys.append(a.y)
        for lane in a.lanes:
            ys.extend(y for _, y, _ in lane.lead[2:])
        # South receiver always present; north receiver present when n >= 2.
        sy = a.y - 4
        ys.append(sy)
        south = min(south, sy - 4)
        north = max(north, sy + 4)
        if lensed:
            ys.append(a.y - 7)
        if north_n:
            ny = a.y + 4
            ys.append(ny)
            south = min(south, ny - 4)
            north = max(north, ny + 4)
            if lensed:
                ys.append(a.y + 7)
    if head.bridge_y is not None:
        ys.append(head.bridge_y)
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
    _head: _Head
    _recipe: Recipe
    _belt: Machine
    _sorter: Machine
    _station: str
    _lenses: str
    _spray: Spray | None
    _upgrades: Upgrades
    _per_arm: int
    _pitch: int
    _left: int
    warpers: str
    box_fallback: bool
    paired: bool = True
    lab_layers: tuple[int, ...] = ()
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
        """Necessary screen from initial wire cursor, hulls and dish compression."""
        from .lat_layout import hubs_clear

        west, east, low, high, south, north = _fixed_bounds(
            self._head, self._per_arm, self._pitch, self._lenses != "none", paired=self.paired,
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
        # Two receivers in the same row collide horizontally once dish diameter exceeds pitch.
        cols = (self._per_arm + 1) // 2 if self.paired else self._per_arm
        if cols >= 2 and narrow < _DISH_DIAMETER / self._pitch:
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

    def _hub(self, head: _Head) -> Building:
        lens_item = LENS_ITEMS.get(self._lenses)
        demand = [lens_item] if lens_item is not None else []
        ports = {a.lanes[0].port: 0 for a in head.fan.arms}
        if lens_item is not None:
            ports[7] = lens_item
            if head.dual_lens:
                ports[1] = lens_item
        if head.reuse_port is not None:
            if self._spray.item not in demand:
                demand.append(self._spray.item)
            ports[head.reuse_port] = self._spray.item
        settings = station_params(self._station, demand, [_PHOTON], ports,
                                  output_stack=self._upgrades.station_stack)
        hub = MACHINES[_HUB[self._station]]
        return Building(hub.id, hub.model, 0, 0, params=settings)

    def row(self) -> layout.Row:
        """Materialize the selected multi-row Ray Receiver array."""
        head = self._head
        lens_item = LENS_ITEMS.get(self._lenses)
        n = self._per_arm
        south, north = ((n + 1) // 2, n // 2) if self.paired else (n, 0)
        rx_0 = head.start + (self._pitch + 1) // 2
        far_x = rx_0 + self._pitch * (south - 1) + 4

        buildings = [self._hub(head)]
        buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in head.poles)

        lens_idx: dict[Cell, int] = {}
        if lens_item is not None:
            e_pairs = [(a.y, south, north, far_x) for a in sorted(
                (a for a in head.fan.arms if a.direction == 1), key=lambda a: a.y)]
            w_pairs = [(a.y, south, north, far_x) for a in sorted(
                (a for a in head.fan.arms if a.direction == -1), key=lambda a: a.y)]
            for port, path in _lens_paths(head, e_pairs, w_pairs):
                first, _ = belt_path(buildings, self._belt, path, lens_item, True, 0, port)
                for idx, (u, v, z) in enumerate(path, first):
                    if z == 0 and isinstance(u, int) and isinstance(v, int):
                        lens_idx[u, v] = idx
            if head.coat_lens:
                buildings.append(coater(head.bus_x + 1, e_pairs[0][0] - 7, 90))
                if head.dual_lens:
                    buildings.append(coater(-(head.bus_x + 1), w_pairs[-1][0] + 7, 270))

        for arm in head.fan.arms:
            _emit_straight_arm(
                buildings, self._belt, self._sorter, arm, n, self._pitch, head.start,
                head.bus_x, head.coat_photon, lens_item, lens_idx, paired=self.paired,
            )

        exposed = arrays.finish(buildings, head.supply, head.warps, head.stock, self._left, head.bottom)
        e = self.estimate
        return layout.Row(e.width, e.height, e.capacity, e.counts.copy(), buildings, exposed,
                          output_coaters=e.output_coaters)

    def compact_rows(self) -> Iterator[layout.Row]:
        """Re-pack into tighter center approaches, all-east strips, or folded pairs."""
        if not self.paired:
            return
        yield from _tight_ew_variants(self)
        yield from _folded_variants(self)


def _tight_ew_variants(cand: Candidate) -> Iterator[layout.Row]:
    """Shrink the east/west coating strip on multi-side sprayed stamps without changing roles."""
    if cand._spray is None or cand._spray.self_spray:
        return
    if not (cand._spray.delivery in ("belt", "box") or cand.reuses_station):
        return
    if not any(a.x < 0 for a in cand._head.fan.arms):
        return
    start, bus_x, conn_x = 12, 7, 10
    rebuilt = tuple(
        _photon_arm(a.direction, a.y, start)._replace(tower=(a.direction * 5, a.y + a.direction))
        for a in cand._head.fan.arms
    )
    fan = _make_fanout(rebuilt)
    if fan is None:
        return
    lens_item = LENS_ITEMS.get(cand._lenses)
    head = _build_head(
        fan, cand._station, lens_item, cand._spray, cand._head.coat_lens, cand._head.coat_photon,
        cand._belt, cand._sorter, cand._upgrades, cand.warpers, cand.box_fallback,
        start, bus_x, conn_x, dual_lens=cand._head.dual_lens, require_reuse=cand.reuses_station,
    )
    if head is None:
        return
    # Shift lens-coater poles inwards to x=±5 so they link cleanly to x=±5 arm poles.
    poles = tuple((5 if x == 7 else -5 if x == -7 else x, y) for x, y in head.poles)
    head = replace(head, poles=tuple(dict.fromkeys(poles)))
    if head.supply and head.supply.max_rate / cand._spray.per_cycle(cand._recipe) < cand.estimate.capacity:
        return
    south, north = (cand._per_arm + 1) // 2, cand._per_arm // 2
    rx_0 = start + (cand._pitch + 1) // 2
    rx_last = rx_0 + cand._pitch * (south - 1)
    bank_r = rx_last + 5
    left = min(head.left, -bank_r)
    right = max(head.right, bank_r)
    width, height = right - left, head.top - head.bottom
    if width > MAX_WIDTH or height > MAX_HEIGHT or width * height > cand.estimate.width * cand.estimate.height:
        return
    far_x = rx_last + 4
    buildings = [cand._hub(head)]
    buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in head.poles)
    lens_idx: dict[Cell, int] = {}
    if lens_item is not None:
        e_pairs = [(a.y, south, north, far_x) for a in sorted(
            (a for a in head.fan.arms if a.direction == 1), key=lambda a: a.y)]
        w_pairs = [(a.y, south, north, far_x) for a in sorted(
            (a for a in head.fan.arms if a.direction == -1), key=lambda a: a.y)]
        for port, path in _lens_paths(head, e_pairs, w_pairs):
            first, _ = belt_path(buildings, cand._belt, path, lens_item, True, 0, port)
            for idx, (u, v, z) in enumerate(path, first):
                if z == 0 and isinstance(u, int) and isinstance(v, int):
                    lens_idx[u, v] = idx
        if head.coat_lens:
            buildings.append(coater(head.bus_x + 1, e_pairs[0][0] - 7, 90))
            if head.dual_lens:
                buildings.append(coater(-(head.bus_x + 1), w_pairs[-1][0] + 7, 270))
    for arm in head.fan.arms:
        _emit_straight_arm(
            buildings, cand._belt, cand._sorter, arm, cand._per_arm, cand._pitch,
            head.start, head.bus_x, head.coat_photon, lens_item, lens_idx,
        )
    exposed = arrays.finish(buildings, head.supply, head.warps, head.stock, left, head.bottom)
    counts = dict(Counter(b.item for b in buildings))
    yield layout.Row(width, height, cand.estimate.capacity, counts, buildings, exposed,
                     output_coaters=cand.estimate.output_coaters)


def _split_even(total: int, parts: int) -> tuple[int, ...]:
    base, extra = divmod(total, parts)
    return tuple(base + int(i < extra) for i in range(parts))


def _east_folded_fan(arms: int, step: int, start: int, above: int, lensed: bool) -> Fanout | None:
    """Route `arms` east-facing return belts spaced by `step` rows around y=0."""
    # East port order: 10 (y=0), north (11, 0, 1, 2, 3, 4), south (9, 8, 7, 6, 5)
    # Skip port 7 when lensed so port 7 stays reserved for the lens trunk.
    north_ports = (11, 0, 1, 2, 3, 4)
    # Ports 6 and 5 lie west of x=0; routing them east south of the hub would
    # cross port 7's southbound lens trunk. Keep lensed south arms in x > 0.
    south_ports = (9, 8) if lensed else (9, 8, 7, 6, 5)
    below = arms - 1 - above
    if above > len(north_ports) or below > len(south_ports):
        return None

    def bend(port: int, y: int) -> tuple[Cell, ...]:
        if port == 11:
            return (4, 1), (4, y)
        if port == 9:
            return (4, -1), (4, y)
        if port < 3:
            x = 2 if port == 0 else 1 - port
            return ((1, 4), (2, 4), (2, y)) if port == 0 else ((x, 4), (x, y))
        if port >= 6:
            x = 2 if port == 8 else port - 7
            return ((1, -4), (2, -4), (2, y)) if port == 8 else ((x, -4), (x, y))
        x = -4 - (port - 3 if y > 0 else 5 - port)
        return ((-4, 4 - port), (-4, y)) if x == -4 else ((-4, 4 - port), (x, 4 - port), (x, y))

    built = [Arm(start, 0, 1, (_lead(10, ((4, 0), (start, 0))),), (7, 1))]
    for side, ports, total in ((1, north_ports, above), (-1, south_ports, below)):
        for i in range(total):
            y = side * (i + 1) * step
            p = ports[i]
            built.append(Arm(start, y, 1, (_lead(p, (*bend(p, y), (start, y))),), (7, y + 1)))
    return _make_fanout(tuple(built))


def _emit_folded_arm(
    buildings: list[Building], belt: Machine, sorter: Machine, arm: Arm,
    sizes: tuple[int, ...], sign: int, pitch: int, start: int, bus_x: int,
    near_turn: int, far_turn: int, coat_photon: bool,
    lens_item: int | None, lens_idx: dict[Cell, int],
) -> None:
    """Emit `len(sizes)` stacked facing pairs feeding one continuous serpentine photon belt."""
    runs = len(sizes)
    rx_0 = start + (pitch + 1) // 2
    lensed = lens_item is not None
    # Build receiver lists for each pair j = 0 .. runs - 1 (pair 0 meets station lead at arm.y).
    pair_info = []
    for j, size in enumerate(sizes):
        cy = arm.y + sign * _PAIR_SPACING * j
        south_n, north_n = (size + 1) // 2, size // 2
        rxs = [rx_0 + pitch * col for col in range(south_n)]
        s_rrs = []
        for rx in rxs:
            s_rrs.append(len(buildings))
            buildings.append(receiver_building(rx, cy - 4, 0))
        n_rrs = []
        for col in range(north_n):
            n_rrs.append(len(buildings))
            buildings.append(receiver_building(rxs[col], cy + 4, 180))
        pair_info.append((cy, rxs, s_rrs, n_rrs))

    # Build ONE continuous photon belt from pair (runs - 1) down to pair 0 -> station lead.
    # Pair j flows WEST when j % 2 == 0, EAST when j % 2 == 1.
    top_j = runs - 1
    top_cy, top_rxs, top_s, top_n = pair_info[top_j]
    top_west = top_j % 2 == 0
    if top_west:
        # Starts at easternmost receiver of top pair, flows west.
        sx = top_rxs[-1]
        if top_n:
            path: list[Point] = [
                port_pos(sx, top_cy - 4, 0, 0), (sx, top_cy - 2, 0), (sx, top_cy - 1, 0),
                (sx + 1, top_cy - 1, 0), (sx + 1, top_cy, 0),
            ]
        else:
            path = [port_pos(sx, top_cy - 4, 0, 0), (sx, top_cy - 2, 0), (sx, top_cy - 1, 0)]
        init_rr = top_s[-1]
        init_col = len(top_s) - 1
        end_x = start if top_j == 0 else near_turn
        path.extend((u, top_cy, 0) for u in range(sx, end_x - 1, -1))
    else:
        # Starts at westernmost receiver of top pair, flows east to far_turn.
        sx = top_rxs[0]
        if top_n:
            path = [
                port_pos(sx, top_cy - 4, 0, 0), (sx, top_cy - 2, 0), (sx, top_cy - 1, 0),
                (sx - 1, top_cy - 1, 0), (sx - 1, top_cy, 0),
            ]
        else:
            path = [port_pos(sx, top_cy - 4, 0, 0), (sx, top_cy - 2, 0), (sx, top_cy - 1, 0)]
        init_rr = top_s[0]
        init_col = 0
        path.extend((u, top_cy, 0) for u in range(sx, far_turn + 1))

    for j in range(top_j - 1, -1, -1):
        prev_cy = pair_info[j + 1][0]
        cy = pair_info[j][0]
        tx = int(path[-1][0])
        mid = (prev_cy + cy) // 2
        step_y = -sign
        for v in range(prev_cy + step_y, cy + step_y, step_y):
            if lensed:
                dist = abs(v - mid)
                z = 1 if dist <= 2 else 0.5 if dist == 3 else 0
            else:
                z = 0
            path.append((tx, v, z))
        if j % 2 == 0:
            # Flows WEST from far_turn to start (if j==0) or near_turn.
            end_x = start if j == 0 else near_turn
            path.extend((u, cy, 0) for u in range(tx - 1, end_x - 1, -1))
        else:
            # Flows EAST from near_turn to far_turn.
            path.extend((u, cy, 0) for u in range(tx + 1, far_turn + 1))

    path.extend(reversed(arm.lanes[0].lead))
    p_first, _ = belt_path(buildings, belt, path, _PHOTON, False, 0, arm.lanes[0].port)
    buildings[p_first].input = init_rr
    buildings[p_first].input_from_slot = 0
    if coat_photon:
        buildings.append(coater(bus_x + 1, arm.y, 90))

    trunk = {(u, v): idx for idx, (u, v, z) in enumerate(path, p_first) if z == 0}
    for j, (cy, rxs, s_rrs, n_rrs) in enumerate(pair_info):
        skip_s = init_col if j == top_j else -1
        for col, rr in enumerate(s_rrs):
            if col != skip_s:
                emit_photon_tap(buildings, belt, rr, trunk[rxs[col], cy], x=rxs[col], y=cy - 4,
                                yaw=0, steps=2, merge_slot=2)
        for col, rr in enumerate(n_rrs):
            slot = 2 if col == skip_s else 3
            emit_photon_tap(buildings, belt, rr, trunk[rxs[col], cy], x=rxs[col], y=cy + 4,
                            yaw=180, steps=2, merge_slot=slot)
        if lens_item is not None:
            for col, rr in enumerate(s_rrs):
                emit_lens_tap(buildings, belt, sorter, rr, lens_idx[rxs[col], cy - 7], lens_item,
                              x=rxs[col], y=cy - 4, yaw=0)
            for col, rr in enumerate(n_rrs):
                emit_lens_tap(buildings, belt, sorter, rr, lens_idx[rxs[col], cy + 7], lens_item,
                              x=rxs[col], y=cy + 4, yaw=180)


def _folded_variants(cand: Candidate) -> Iterator[layout.Row]:
    """Yield valid all-east same-side and serpentine-folded multi-pair alternatives."""
    if cand.arms > 5 or cand._head.dual_lens:
        return  # dual_lens has 2 lens ports; _roles requires identical port count
    lens_item = LENS_ITEMS.get(cand._lenses)
    lensed = lens_item is not None
    # Single-side all-east can host at most 5 facing-pair rows (80 cells tall).
    max_runs = min(5 // cand.arms, cand._per_arm)
    if max_runs < 1:
        return
    short = (cand._spray is not None and not cand._spray.self_spray
             and (cand._spray.delivery in ("belt", "box") or cand.reuses_station))
    # Keep conn_x < near_turn < rx_0 - 3.74 when folded (runs > 1).
    for runs in range(1, max_runs + 1):
        sizes = _split_even(cand._per_arm, runs)
        if min(sizes) < 1:
            continue
        start = (11 if short or not cand._spray else 16) if runs == 1 else (16 if cand._spray else 12)
        bus_x = 6 if (short and runs == 1) else 11
        near_turn = start - 1
        conn_x = near_turn - 1 if runs > 1 else (14 if cand._spray and not short else 9)
        max_cols = max((s + 1) // 2 for s in sizes)
        rx_0 = start + (cand._pitch + 1) // 2
        far_turn = rx_0 + cand._pitch * (max_cols - 1) + 4
        lens_far = far_turn + (1 if runs > 1 else 0)
        step = runs * _PAIR_SPACING
        if step * cand.arms > MAX_HEIGHT:
            continue
        for sign in ((1, -1) if runs > 1 else (1,)):
            for above in range(cand.arms):
                fan = _east_folded_fan(cand.arms, step, start, above, lensed)
                if fan is None:
                    continue
                e_rows = tuple(sorted(a.y + sign * _PAIR_SPACING * j for a in fan.arms for j in range(runs)))
                if max(e_rows) - min(e_rows) + 17 > MAX_HEIGHT:
                    continue
                head = _build_head(
                    fan, cand._station, lens_item, cand._spray, cand._head.coat_lens,
                    cand._head.coat_photon, cand._belt, cand._sorter, cand._upgrades,
                    cand.warpers, cand.box_fallback, start, bus_x, conn_x,
                    dual_lens=False, require_reuse=cand.reuses_station, e_rows=e_rows, w_rows=(),
                )
                if head is None:
                    continue
                # Bridge vertical gaps between approach poles when step > 16.
                poles = list(head.poles)
                ys_p = sorted({y for x, y in poles if x == 7})
                ok = True
                for lo, hi in pairwise(ys_p):
                    while hi - lo > 17:
                        lo += min(14, (hi - lo) // 2)
                        if (7, lo) in fan.occupied:
                            ok = False
                            break
                        poles.append((7, lo))
                if not ok:
                    continue
                head = replace(head, poles=tuple(dict.fromkeys(poles)))
                if (cand._spray and head.supply
                        and head.supply.max_rate / cand._spray.per_cycle(cand._recipe) < cand.estimate.capacity):
                    continue
                left = head.left
                right = max(head.right, lens_far + 2)
                bottom, top = head.bottom, head.top
                width = max(STATION_PITCH[cand._station], right - left)
                height = max(STATION_PITCH[cand._station], top - bottom)
                if (width > MAX_WIDTH or height > MAX_HEIGHT
                        or width * height > cand.estimate.width * cand.estimate.height):
                    continue

                buildings = [cand._hub(head)]
                buildings.extend(Building(_POLE.id, _POLE.model, x, y) for x, y in head.poles)
                lens_idx: dict[Cell, int] = {}
                if lensed:
                    e_pairs = []
                    for a in fan.arms:
                        for j, s in enumerate(sizes):
                            e_pairs.append((a.y + sign * _PAIR_SPACING * j, (s + 1) // 2, s // 2, lens_far))
                    e_pairs.sort(key=lambda t: t[0])
                    for port, path in _lens_paths(head, e_pairs, []):
                        first, _ = belt_path(buildings, cand._belt, path, lens_item, True, 0, port)
                        for idx, (u, v, z) in enumerate(path, first):
                            if z == 0 and isinstance(u, int) and isinstance(v, int):
                                lens_idx[u, v] = idx
                    if head.coat_lens:
                        buildings.append(coater(head.bus_x + 1, e_pairs[0][0] - 7, 90))
                for arm in fan.arms:
                    if runs == 1:
                        _emit_straight_arm(
                            buildings, cand._belt, cand._sorter, arm, cand._per_arm, cand._pitch,
                            head.start, head.bus_x, head.coat_photon, lens_item, lens_idx,
                        )
                    else:
                        _emit_folded_arm(
                            buildings, cand._belt, cand._sorter, arm, sizes, sign, cand._pitch,
                            head.start, head.bus_x, near_turn, far_turn, head.coat_photon,
                            lens_item, lens_idx,
                        )
                ports = arrays.finish(buildings, head.supply, head.warps, head.stock, left, bottom)
                counts = dict(Counter(b.item for b in buildings))
                yield layout.Row(width, height, cand.estimate.capacity, counts, buildings, ports,
                                 output_coaters=cand.estimate.output_coaters)


def candidates(
    recipe: Recipe, belt: Machine, sorter: Machine, station: str, *,
    lenses: str, spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
    warpers: str = "none", box_fallback: bool = False,
    limit: int | None = None, centered: bool = False,
) -> Iterator[Candidate]:
    """Enumerate parallel multi-row Ray Receiver arrays sharing one station."""
    if (not isinstance(recipe, Recipe) or recipe.id != 0 or recipe.kind != "receiver"
            or set(recipe.outputs) != {_PHOTON} or recipe.seconds <= 0
            or belt.kind != "belt" or sorter.kind != "sorter" or station not in _HUB
            or lenses not in ("none", "graviton", "dark-fog")):
        return
    lens_item = LENS_ITEMS.get(lenses)
    expected_in = {} if lens_item is None else {lens_item: 1}
    if recipe.inputs != expected_in:
        return
    photons_per_min, _ = receiver_rate(lenses, spray)
    cycles_per_rec = Fraction(60) / recipe.seconds
    if cycles_per_rec * recipe.outputs[_PHOTON] != photons_per_min:
        return

    coat_lens = lens_item is not None and spray is not None and spray.coats(recipe, lens_item, demand=True)
    coat_photon = spray is not None and spray.coats(recipe, _PHOTON, demand=False)
    if not (coat_lens or coat_photon):
        spray = None

    heads = _heads(lens_item, station, spray, coat_lens, coat_photon, belt, sorter, upgrades,
                   warpers, box_fallback, centered)
    if not heads:
        return
    # Single-row east-only head fits 15-row high-latitude bands (65°..75°)
    # where 17-row facing pairs cross a tropic.
    single_head = None
    if centered:
        start = 16 if spray else 11
        conn_x = 14 if spray else 10
        fan1 = _make_fanout((_photon_arm(1, 0, start),))
        if fan1 is not None:
            single_head = _build_head(fan1, station, lens_item, spray, coat_lens, coat_photon, belt, sorter,
                                      upgrades, warpers, box_fallback, start, 11, conn_x, dual_lens=False,
                                      paired=False)

    # Output belt is unstacked (1-high); lens trunk is station-stacked.
    out_cap = Fraction(60) * belt.speed / recipe.outputs[_PHOTON]
    per_rec = cycles_per_rec
    if lens_item is not None:
        per_rec = min(per_rec, 60 * upgrades.sorter_rate(sorter, 1, station, True))
        lens_cap = Fraction(60) * upgrades.belt_rate(belt, sorter, station, True)
    else:
        lens_cap = None
    spray_cost = spray.per_cycle(recipe) if spray else Fraction(0)
    pitches = (8, 9, 10) if centered else (8,)

    modes = [(True, heads)]
    if single_head is not None:
        modes.append((False, (single_head,)))

    for paired, mode_heads in modes:
        for pitch in pitches:
            for per_arm in count(1):
                if (per_arm - 1) * per_rec >= out_cap:
                    break
                if not paired and per_arm == 1:
                    continue  # n=1 is already identical to a paired 1-receiver arm
                south, north = ((per_arm + 1) // 2, per_arm // 2) if paired else (per_arm, 0)
                any_fit = False
                for head in mode_heads:
                    n_arms = len(head.fan.arms)
                    rx_0 = head.start + (pitch + 1) // 2
                    rx_last = rx_0 + pitch * (south - 1)
                    bank_r = rx_last + 5
                    has_west = any(a.x < 0 for a in head.fan.arms)
                    left = min(head.left, -bank_r) if has_west else head.left
                    right = max(head.right, bank_r)
                    width = right - left
                    if width > MAX_WIDTH:
                        continue
                    any_fit = True

                    total_rec = n_arms * per_arm
                    counts = head.counts.copy()
                    counts[RAY_RECEIVER.id] = total_rec
                    counts[belt.id] += n_arms * _straight_photon_nodes(per_arm, head.start, pitch, paired=paired)
                    if lens_item is not None:
                        counts[sorter.id] = counts.get(sorter.id, 0) + total_rec
                        far_x = rx_last + 4
                        e_pairs = [(a.y, south, north, far_x) for a in sorted(
                            (a for a in head.fan.arms if a.direction == 1), key=lambda a: a.y)]
                        w_pairs = [(a.y, south, north, far_x) for a in sorted(
                            (a for a in head.fan.arms if a.direction == -1), key=lambda a: a.y)]
                        trunk_nodes = sum(len(p) for _, p in _lens_paths(head, e_pairs, w_pairs))
                        counts[belt.id] += 2 * total_rec + trunk_nodes
                    if limit is not None and sum(counts.values()) > limit:
                        continue

                    rate = n_arms * min(per_arm * per_rec, out_cap)
                    if lens_cap is not None:
                        trunks = 2 if head.dual_lens else 1
                        rate = min(rate, trunks * lens_cap)
                    if spray_cost and head.supply:
                        rate = min(rate, head.supply.max_rate / spray_cost)

                    out_coaters = n_arms if head.coat_photon else 0
                    estimate = layout.Estimate(width, head.top - head.bottom, rate, counts,
                                               output_coaters=out_coaters)
                    yield Candidate(
                        estimate, total_rec, head, recipe, belt, sorter, station, lenses,
                        spray, upgrades, per_arm, pitch, left, warpers, box_fallback, paired,
                    )
                if not any_fit:
                    break
