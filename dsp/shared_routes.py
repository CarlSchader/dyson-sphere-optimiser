"""Small connected machine graphs: cardinal placement, path finding and power.

Only the topology matters here. All the supported machine tiers have the same
socket ordering; four cells between centres works for every pair of them.
"""

from collections import deque
from functools import lru_cache
from itertools import product
from typing import NamedTuple

from .stations import STATION_PITCH

Cell = tuple[int, int]
_STEPS = ((0, 1), (1, 0), (0, -1), (-1, 0))  # yaw / 90
MAX_HUBS = 8


class Route(NamedTuple):
    port: int  # -1: exposed at the tile edge
    cells: tuple[Cell, ...]  # external end -> machine contact, excluding hub mouth


class Shape(NamedTuple):
    machines: tuple[Cell, ...]
    hub: Cell | None
    routes: tuple[Route, ...]
    towers: tuple[Cell, ...]
    bounds: tuple[int, int, int, int]  # half-open left, bottom, right, top
    bus: int | None = None  # optional spray feed X; delivery expands bounds


def heading(a: Cell, b: Cell) -> int:
    """Clockwise quarter turns from north for a cardinal connection."""
    if a[0] == b[0]:
        return 0 if b[1] > a[1] else 2
    return 1 if b[0] > a[0] else 3


def _step(origin, direction, n):
    return origin[0] + direction[0] * n, origin[1] + direction[1] * n


def _embeddings(n, links, oriented):
    """Extend a connected partial embedding, checking every required adjacency."""
    neighbours = [set() for _ in range(n)]
    for a, b in links:
        neighbours[a].add(b)
        neighbours[b].add(a)
    placed = {0: (0, 0)}

    def visit():
        if len(placed) == n:
            yield tuple(placed[i] for i in range(n))
            return
        for i, adjacent in enumerate(neighbours):
            fixed = [placed[j] for j in sorted(adjacent) if j in placed]
            if i in placed or not fixed:
                continue
            # Remove equivalent rotations and mirrors unless the spray source
            # imposes a west-facing interface on the search.
            for d in _STEPS if oriented or len(placed) > 1 else _STEPS[:1]:
                p = _step(fixed[0], d, 4)
                if not oriented and p[0] < 0 and not any(x for x, _ in placed.values()):
                    continue
                if p not in placed.values() and all(
                    (abs(p[0] - x), abs(p[1] - y)) in ((4, 0), (0, 4)) for x, y in fixed[1:]
                ):
                    placed[i] = p
                    yield from visit()
                    del placed[i]
            return

    yield from visit()


def _box(points, pad=0):
    xs, ys = zip(*points)
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


def _cells(box):
    x0, y0, x1, y1 = box
    return product(range(x0, x1 + 1), range(y0, y1 + 1))


def _obstacles(machines, links):
    blocked = {p for m in machines for p in _cells(_box([m], 1))}
    for a, b in links:
        (x, y), (u, v) = machines[a], machines[b]
        blocked.add(((x + u) // 2, (y + v) // 2))  # direct arm
    return blocked


def _tower(box, blocked, loads, other=None):
    # Radius 8 (actual 8.34); cover both sorter ends, not only the machines.
    for x, y in _cells(box):
        if (x, y) in blocked:
            continue
        if other and not 9 <= (x - other[0]) ** 2 + (y - other[1]) ** 2 <= 17 ** 2:
            continue
        if all((x - u) ** 2 + (y - v) ** 2 <= 64 for u, v in loads):
            return x, y
    return None


def _stubs(machines, docks):
    """Straight two-segment hookups pointing out of the machine envelope."""
    choices = []
    for i in docks:
        m = machines[i]
        faces = [d for d in _STEPS if all((x - m[0]) * d[0] + (y - m[1]) * d[1] <= 0
                                            for x, y in machines)]
        choices.append([Route(-1, (_step(m, d, 3), _step(m, d, 2))) for d in faces])
    for routes in product(*choices):
        if len({r.cells[-1] for r in routes}) == len(docks):
            yield routes


def _hubs(machines, docks):
    """Search the tight Chebyshev ring, trying the closest hubs first."""
    def score(hub):
        return sum(abs(hub[0] - machines[i][0]) + abs(hub[1] - machines[i][1]) for i in docks)

    ring = [p for p in _cells(_box(machines, 6))
            if min(max(abs(x - p[0]), abs(y - p[1])) for x, y in machines) == 6]
    return sorted(ring, key=score)[:MAX_HUBS]


def _port(hub, port, radius, offset):
    # Counterclockwise station port groups, three sockets per face.
    dx, dy = _STEPS[-(port // 3)]
    lateral = (1 - port % 3) * offset
    return hub[0] + dx * radius + dy * lateral, hub[1] + dy * radius - dx * lateral


def mouth(hub, port):
    off_axis = port % 3 != 1
    return ((*_port(hub, port, 2.1464, .9985), .0091 if off_axis else .0062),
            (*_port(hub, port, 3.0207, .9985), .0225 if off_axis else .0196))


def _paths(machines, docks, free, starts):
    """Try distinct routing orders. Each extension is a shortest free path
    from any unused port to any free cardinal socket of the next machine.
    """
    sockets = [{_step(m, d, 2) for d in _STEPS} & free for m in machines]
    paths = [None] * len(docks)

    def extend(todo, available):
        if not todo:
            yield tuple(paths)
            return
        # One multi-source BFS supplies the next choice for EACH machine.
        goals = {docks[j]: j for j in todo}
        targets = {k: sockets[k] & available for k in goals}
        if not all(targets.values()):
            return
        queue = deque(p for p in starts if p in available)
        parents = dict.fromkeys(queue)
        while goals and queue:
            p = x, y = queue.popleft()
            for k in tuple(goals):
                if p not in targets[k]:
                    continue
                j = goals.pop(k)
                cells = [p]
                while parents[cells[-1]] is not None:
                    cells.append(parents[cells[-1]])
                lead = starts[cells[-1]]
                paths[j] = Route(lead.port, lead.cells + tuple(reversed(cells)))
                yield from extend([i for i in todo if i != j], available.difference(cells))
            for q in ((x + 1, y), (x, y + 1), (x - 1, y), (x, y - 1)):
                if q in available and q not in parents:
                    parents[q] = p
                    queue.append(q)

    yield from extend(list(range(len(docks))), free)


def _cluster(machines, links, docks, station):
    blocked = _obstacles(machines, links)
    for hub in _hubs(machines, docks) if station != "none" else [None]:
        taken = blocked.copy()
        if hub:
            taken.update(_cells(_box([hub], 3)))
            starts = {_port(hub, i, 4, 1): Route(i, ()) for i in range(12)}
            free = set(_cells(_box(taken, 2))) - taken
            routes = _paths(machines, docks, free, starts)
        else:
            routes = _stubs(machines, docks)
        for paths in routes:
            belts = {p for r in paths for p in r.cells}
            loads = [*machines, *(r.cells[-1] for r in paths)]
            if hub:
                loads.append(hub)
            occupied = taken | belts
            box = _box(occupied)
            pole = _tower(box, occupied, loads)
            if pole:
                x0, y0, x1, y1 = box
                pitch = STATION_PITCH.get(station, 0)
                w, h = max(x1 - x0 + 2, pitch), max(y1 - y0 + 2, pitch)
                if hub:
                    # Put spare pitch on the west and south as needed to align
                    # the hub with the other module types in combined pastes.
                    x0 = max(x1 + 2 - w, min(x0, hub[0] - 5))
                    y0 = max(y1 + 2 - h, min(y0, hub[1] - pitch // 2))
                yield Shape(machines, hub, paths, (pole,), (x0, y0, x0 + w, y0 + h))


def _corridor(machines, links, docks, station):
    """Reserve a western straight crossing for coaters and the elevated bus."""
    hub = None if station == "none" else (5, 0)
    bus = 14 if hub else 2
    x0, y0, _, y1 = _box(machines)
    if y1 - y0 > 8:
        return
    machines = tuple((x - x0 + bus + 6, y - (y0 + y1) // 2) for x, y in machines)
    end = max(x for x, _ in machines) + 2
    box = bus + 4, -6, end, 6
    starts = {(bus + 4, y): Route(10 + y if hub else -1,
                                  tuple((x, y) for x in range(9 if hub else 0, bus + 4)))
              for y in (-1, 0, 1)}
    blocked = _obstacles(machines, links)
    free = set(_cells(box)) - blocked
    first = (bus - 2 if hub else bus + 2, 2)  # powers station and coaters
    for paths in _paths(machines, docks, free, starts):
        loads = [*machines, *(r.cells[-1] for r in paths)]
        taken = {p for r in paths for p in r.cells}
        pole = _tower((box[0], -4, end, 4), taken | blocked, loads, first)
        if pole:
            yield Shape(machines, hub, paths, (first, pole), (0, -6, end + 2, 7), bus)


@lru_cache(maxsize=128)
def shapes(n: int, links: tuple[tuple[int, int], ...], docks: tuple[int, ...],
           station: str, coated: tuple[int, ...]) -> tuple[Shape, ...]:
    """Keep non-dominated belt and pitch costs for this exact topology."""
    search = _corridor if coated else _cluster
    best = {}
    for machines in _embeddings(n, links, coated):
        for shape in search(machines, links, docks, station):
            x, y, right, top = shape.bounds
            area = (right - x) * (top - y)
            belts = sum(len(route.cells) for route in shape.routes)
            crest = 0
            if coated:
                # The southernmost coater sets the tail. Keep lower approaches
                # too: even an uncoated lane can push the box ramp north.
                belts -= min(shape.routes[i].cells[0][1] for i in coated)
                crest = max(route.cells[0][1] for route in shape.routes)
            if not any(b <= belts and a <= area and c <= crest for b, a, c in best):
                best = {(b, a, c): v for (b, a, c), v in best.items() if b < belts or a < area or c < crest}
                best[belts, area, crest] = shape
    return tuple(best.values())
