"""Ground-level, nonintersecting approaches from a single twelve-port hub.

Routes are specified only up to the last bend. Each arm continues east or
west through a straight coating strip (if needed) and a separate machine
bank. West arms are half turns, not reflections, including the port numbers.
"""

from functools import lru_cache
from itertools import combinations, pairwise
from typing import NamedTuple

from .shared_routes import mouth
from .wiring import Point

Cell = tuple[int, int]


class Lane(NamedTuple):
    port: int
    lead: tuple[Point, ...]  # hub mouth through the cell before the machine zone
    y: int


class Arm(NamedTuple):
    x: int  # first machine-zone belt x
    y: int  # centreline
    direction: int
    lanes: tuple[Lane, ...]
    tower: Cell


class Fanout(NamedTuple):
    arms: tuple[Arm, ...]
    ports: frozenset[int]
    occupied: frozenset[Cell]


def _trace(port: int, direction: int, points: tuple[Cell, ...]) -> Lane:
    port = (port if direction == 1 else (port + 6) % 12)
    cells = list(mouth((0, 0), port))
    for (x, y), (u, v) in pairwise(points):
        dx, dy = u - x, v - y
        distance = abs(dx) + abs(dy)
        assert dx == 0 or dy == 0
        for step in range(distance):
            cells.append((direction * (x + step * dx // distance),
                          direction * (y + step * dy // distance), 0))
    # The final waypoint itself belongs to the machine zone.
    return Lane(port, tuple(cells), direction * points[-1][1])


def _arms(ys: tuple[int, ...], start: int):
    """Generate port-contiguous bundles. Outward direction is local +x."""
    n = len(ys)

    def arm(direction, y, routes):
        lanes = tuple(_trace(port, direction, (*p, (start, y + dy)))
                      for (port, *p), dy in zip(routes, ys, strict=True))
        # Bridge every line's first tower to the hub and cover all its
        # ingredient coaters. Four-lane lines leave the centre free.
        pole = direction * 7, direction * (y + (0 if n == 4 else 2))
        return Arm(direction * start, direction * y, direction, lanes, pole)

    if n <= 3:
        centre = tuple((10 + dy, (4, dy)) for dy in ys)
        if n == 2:
            # One east socket turns north, leaving two north sockets for
            # the corresponding west-facing pair, and vice versa south.
            # Offset port 0 after the mouth to clear a possible depot at
            # the centre port. This is still a Manhattan shortest path.
            upper = ((11, (4, 1), (4, 11)), (0, (1, 4), (2, 4), (2, 12)))
            lower = ((7, (0, -4), (0, -13)), (8, (1, -4), (1, -12)))
        else:
            upper = tuple((i, (1 - i, 4), (1 - i, 11 + i)) for i in range(3))
            lower = tuple((6 + i, (i - 1, -4), (i - 1, -13 + i)) for i in range(3))
        for direction in (1, -1):
            yield arm(direction, 0, centre)
            yield arm(direction, 12, upper)
            yield arm(direction, -12, lower)
    else:
        lo, lower, upper, hi = ys
        centre = ((8, (1, -4), (5, -4), (5, lo)), (9, (4, -1), (4, lower)),
                  (10, (4, 0), (5, 0), (5, upper)), (11, (4, 1), (4, hi)))
        yield arm(1, 0, centre)
        yield arm(-1, 0, centre)
        # Keep the outer return at y=15 within the transverse spray bus,
        # including the wider four-lane particle-collider strip.
        y = 15 - hi
        yield arm(1, y, ((0, (1, 4), (1, y + lo)), (1, (0, 4), (0, y + lower)),
                         (2, (-1, 4), (-1, y + upper)), (3, (-4, 1), (-4, y + hi))))
        # Offset the west bends by one cell to pass outside the upper
        # bundle's fourth approach, which uses the top west socket.
        yield arm(-1, 0, ((10, (4, 0), (5, 0), (5, lo)), (11, (4, 1), (6, 1), (6, lower)),
                          (0, (1, 4), (5, 4), (5, upper)), (1, (0, 4), (0, 5), (7, 5), (7, hi))))


@lru_cache(maxsize=8)
def fanouts(ys: tuple[int, ...], coated: bool) -> tuple[Fanout, ...]:
    """Enumerate compatible subsets, anchored by a central east arm."""
    anchor, *others = _arms(ys, 16 if coated else 10)
    results = []
    for size in range(1, 12 // len(ys) + 1):
        for extra in combinations(others, size - 1):
            arms = (anchor, *extra)
            if any(a.x < 0 for a in arms) and not any(a.x < 0 and a.y == 0 for a in arms):
                continue  # each side must have its central power bridge
            lanes = [lane for a in arms for lane in a.lanes]
            ports = frozenset(lane.port for lane in lanes)
            if len(ports) != len(lanes):
                continue
            cells = [a.tower for a in arms]
            cells.extend((x, y) for lane in lanes for x, y, _ in lane.lead[2:])
            occupied = frozenset(cells)
            if len(occupied) == len(cells):
                results.append(Fanout(arms, ports, occupied))
    return tuple(results)
