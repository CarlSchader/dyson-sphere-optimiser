"""Re-route a winning station array into adjacent folded production strips.

The hub is at (0, 0) during routing. Keep each arm's original machine
counts, commodity order and flow limits, but turn western station sockets
around the hub, so all production can use the same side of a single spray
bus. Nothing here changes the primary production search.
"""

from collections import Counter
from collections.abc import Iterator
from itertools import combinations, pairwise

from . import array_spray, arrays, folds, layout
from ._fanout import Arm, Cell, Fanout, _arms, _trace
from .catalog import MACHINES
from .codec import Building
from .packing import MAX_HEIGHT, MAX_WIDTH
from .stations import STATION_PITCH
from .upgrades import Upgrades
from .wiring import belt_path, coater

# Only the centered second pass may use this larger search envelope. The
# caller projects and validates every taller stamp before it can be selected.
COLLIDER_MAX_HEIGHT = 120


def _bend(port: int, y: int) -> tuple[Cell, ...]:
    """Outside corners on the way from a socket to an eastern strip."""
    if port == 11:
        return (4, 1), (4, y)
    if port < 3:
        x = 1 - port
        return (x, 4), (x, y)
    if port >= 6:
        x = port - 7
        return (x, -4), (x, y)
    # The outside routes must turn later, beyond all earlier west sockets.
    x = -4 - (port - 3 if y > 0 else 5 - port)
    return (-4, 4 - port), (x, 4 - port), (x, y)


def _fanouts(base: arrays.Candidate, pitch: int) -> Iterator[Fanout]:
    """Try splits north and south of the unchanged central east approach."""
    ys = base._line.ys
    n = len(ys)
    # The narrow one-sided fan leaves five straight cargo cells at x=5..9
    # after the final elbow. Self-spray and separate stations still need the
    # full approach for their return ramp or auxiliary hub.
    spray = base._spray
    short = (base._recipe.kind in ("chemical", "refinery", "collider", "lab") and n <= 3
             and spray and not spray.self_spray
             and (spray.delivery in ("belt", "box") or base._head.reuse_port is not None))
    east = next(_arms(ys, 15 if spray and not short else 10))
    # Continue in socket order on each side. Two-lane bundles can start at
    # east socket 11; four-lane bundles already used south socket 8.
    north = ((11,) if n == 2 else ()) + (0, 1, 2, 3, 4, 5)
    south = (8, 7, 6, 5, 4, 3)[int(n == 4):]
    for above in range(base.arms):
        below = base.arms - 1 - above
        if above * n > len(north) or below * n > len(south):
            continue
        arms = [east]
        for side, ports, total in ((1, north, above), (-1, south, below)):
            for i in range(total):
                y = side * (i + 1) * pitch
                group = ports[i * n:(i + 1) * n][::side]
                lanes = tuple(_trace(p, 1, (*_bend(p, y + dy), (east.x, y + dy)))
                              for p, dy in zip(group, ys, strict=True))
                arms.append(Arm(east.x, y, 1, lanes, (7, y + east.tower[1])))
        lanes = tuple(lane for arm in arms for lane in arm.lanes)
        used = frozenset(lane.port for lane in lanes)
        occupied = [arm.tower for arm in arms]
        occupied.extend((x, y) for lane in lanes for x, y, _ in lane.lead[2:])
        if len(used) == len(lanes) and len(set(occupied)) == len(occupied):
            yield Fanout(tuple(arms), used, frozenset(occupied))


def _network(towers: tuple[Cell, ...]) -> bool:
    """Check conservative Tesla link distance and reject duplicate poles."""
    links = {pole: [] for pole in towers}
    for a, b in combinations(towers, 2):
        distance = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
        if distance < 9:
            return False
        if distance <= 289:
            links[a].append(b)
            links[b].append(a)
    queue = [towers[0]]
    while queue:
        current = queue.pop()
        queue.extend(links.pop(current, ()))
    return not links


def _power(fan: Fanout, fold: folds.Fold) -> tuple[Cell, ...] | None:
    # Often the poles between consecutive passes already connect adjacent
    # arms. Only bridge long gaps in the station approach if that fails.
    posts = tuple(a.tower for a in fan.arms)
    banks = tuple((a.x + x, a.y + y) for a in fan.arms for x, y in fold.towers)
    if _network(posts + banks):
        return posts
    for lo, hi in pairwise(sorted(y for _, y in posts)):
        while hi - lo > 17:
            step = min(14, (hi - lo) // 2)
            lo += step
            if (7, lo) in fan.occupied:
                return None
            posts += ((7, lo),)
    return posts if _network(posts + banks) else None


def _services(base, fan, poles, warpers, upgrades):
    """Rebuild the existing services without replacing an extra station,
    changing delivery type or stealing a production port.
    """
    spray, line = base._spray, base._line
    reused = base._head.reuse_port is not None
    for reuse in ((1, 2, 0) if reused else (None,)):
        if reuse is not None:
            x = -2 if reuse == 2 else 1 - reuse
            if reuse in fan.ports or any(u == x and v >= 4 for u, v in fan.occupied):
                continue
        args = fan, reuse, base._station, spray
        service = line.items, warpers, base._belt, line._sorter
        primary = arrays._warpers(*args, None, *service)
        if primary is None:
            continue
        supply = None
        if spray:
            ys = [lane.y for a in fan.arms for item, lane in zip(line.items, a.lanes)
                  if spray.coats(base._recipe, item)]
            clear_y = max(y for _, y in fan.occupied)
            for feed in primary[0]:
                clear_y = max(clear_y, feed.top - 1)
            try:
                supply = array_spray.delivery(
                    spray, base._belt, line._sorter, station=base._station, reuse_port=reuse,
                    buses=((fan.arms[0].x - 4, min(ys), max(ys)),), towers=poles, upgrades=upgrades,
                    compact=True, clear_y=clear_y,
                )
            except ValueError:
                continue
            if supply.max_rate < base.estimate.capacity * spray.per_cycle(base._recipe):
                continue
        fitted = arrays._warpers(*args, supply, *service)
        if fitted is not None:
            return reuse, supply, *fitted
    return None


def _stamp(base, fan, fold, poles, services, max_height):
    reuse, supply, feeds, stock = services
    line = base._line
    left = min(-5, min(x for x, _ in fan.occupied))
    right = fan.arms[0].x + fold.right
    # Include both the station's ±3-cell base and every approach bend.
    # A one-sided chemical strip can start just one cell below the hub.
    bottom = min(-3, min(y for _, y in fan.occupied), min(a.y + fold.bottom for a in fan.arms))
    top = max(4, 1 + max(y for _, y in fan.occupied), max(a.y + fold.top for a in fan.arms))
    for extra in (supply, *feeds):
        if extra:
            left, bottom = min(left, extra.left), min(bottom, extra.bottom)
            right, top = max(right, extra.right), max(top, extra.top)
    width = max(STATION_PITCH[base._station], right - left)
    height = max(STATION_PITCH[base._station], top - bottom)
    if (width > MAX_WIDTH or height > max_height
            or width * height > base.estimate.width * base.estimate.height):
        return None
    buildings = [base.hub(fan, reuse)]
    buildings.extend(Building(2201, MACHINES[2201].model, x, y) for x, y in poles)
    for arm in fan.arms:
        indices = []
        for item, lane, local in zip(line.items, arm.lanes, fold.paths, strict=True):
            demand = item in base._recipe.inputs
            path = list(lane.lead)
            path.extend((arm.x + x, arm.y + y, 0) for x, y in local)
            if not demand:
                path.reverse()
            first, _ = belt_path(buildings, base._belt, path, item, demand, 0, lane.port)
            if demand:
                indices.append(tuple(range(first + len(lane.lead), first + len(path))))
            else:
                indices.append(tuple(reversed(range(first, first + len(local)))))
            if base._spray and base._spray.coats(base._recipe, item):
                buildings.append(coater(arm.x - 3, lane.y))
        fold.append_to(buildings, arm.x, arm.y, 1, tuple(indices))
    ports = arrays.finish(buildings, supply, feeds, stock, left, bottom)
    counts = dict(Counter(b.item for b in buildings))
    return layout.Row(width, height, base.estimate.capacity, counts, buildings, ports,
                      output_coaters=base.estimate.output_coaters)


def candidates(base: arrays.Candidate, *, warpers: str, upgrades: Upgrades,
               allow_tall: bool = False) -> Iterator[layout.Row]:
    """Yield alternatives; tall collider proposals require subsequent centered validation."""
    max_height = COLLIDER_MAX_HEIGHT if allow_tall and base._recipe.kind == "collider" else MAX_HEIGHT
    for sign in (1, -1):
        for fold in folds.options(base._line, sign=sign):
            pitch = fold.top - fold.bottom
            if pitch * base.arms > max_height:
                continue
            for fan in _fanouts(base, pitch):
                poles = _power(fan, fold)
                if not poles:
                    continue
                services = _services(base, fan, poles, warpers, upgrades)
                if services is not None:
                    row = _stamp(base, fan, fold, poles, services, max_height)
                    if row:
                        yield row
