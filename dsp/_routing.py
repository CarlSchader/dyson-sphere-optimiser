"""Small integer-grid production-line placer. Coordinates start at the belt feeds.

A machine is a set of occupied cells and one target per commodity. A search
node also owns the actual vertex-disjoint paths to all existing targets. For
speed, expand in nondecreasing x, never rip up a committed path, and bound
the number of distinct partial layouts. See docs/spatial.md for the bounds.
"""

from collections import deque
from functools import lru_cache
from itertools import permutations, product
from typing import NamedTuple

Cell = tuple[int, int]
Path = tuple[Cell, ...]
MAX_COUNT = 20
_BEAM = 10


class Arm(NamedTuple):
    target: Cell
    slot: int
    reach: int


class Pose(NamedTuple):
    x: int
    y: int
    yaw: int
    arms: tuple[Arm, ...]  # south-to-north belt order at the inlet
    body: frozenset[Cell]
    occupied: frozenset[Cell]  # includes ground projection of sorter arms


class Sketch(NamedTuple):
    machines: tuple[Pose, ...]
    paths: tuple[Path, ...]
    spans: tuple[int, ...]  # maximum sorter reach on each belt
    occupied: frozenset[Cell]
    tracks: frozenset[Cell]


def shortest(start: Cell, end: Cell, blocked: set[Cell]) -> Path:
    """Unit-cost shortest path, including both ends, in the local search box."""
    if start in blocked or end in blocked:
        return ()
    left, right = start[0], end[0]
    if start[1] == end[1]:
        straight = tuple((x, start[1]) for x in range(left, right + 1))
        if blocked.isdisjoint(straight):
            return straight
    queue = deque([start])
    parent = {start: None}
    while queue:
        x, y = queue.popleft()
        if (x, y) == end:
            path = []
            cell = end
            while cell is not None:
                path.append(cell)
                cell = parent[cell]
            return tuple(reversed(path))
        for nxt in ((x + 1, y), (x, y - 1), (x, y + 1), (x - 1, y)):
            if (left <= nxt[0] <= right and -5 <= nxt[1] <= 5
                    and nxt not in blocked and nxt not in parent):
                parent[nxt] = (x, y)
                queue.append(nxt)
    return ()


def _poses(n: int, x: int, y: int):
    """Vary the active faces, socket assignment and machine orientation."""
    body = frozenset((i, j) for i in range(x - 1, x + 2) for j in range(y - 1, y + 2))
    # A west-facing machine can terminate all the lines with short arms.
    # Rotation by 270 degrees maps local slot order 0,1,2 to south..north.
    for low in range(-1, 3 - n):
        arms = tuple(Arm((x - 2, y + i), i + 1, 1) for i in range(low, low + n))
        yield Pose(x, y, 270, arms, body, body.union(a.target for a in arms))
    # Other poses may be anywhere along the routes. Facing follows the
    # connected bank, or the majority bank for four-lane machines.
    for north in range(max(0, n - 3), min(3, n) + 1):
        south = n - north
        depths = (*range(-south, 0), *range(1, north + 1))
        front = -1 if not north or (n == 4 and south > north) else 1
        yaw = 0 if front == 1 else 180
        sockets = (-1, 0, 1)
        if n == 4:
            banks = product(permutations(sockets, south), permutations(sockets, north))
            choices = (a + b for a, b in banks)
        else:
            # Up to three lanes: search distinct columns to bound the beam.
            choices = permutations(sockets, n)
        for offsets in choices:
            arms = []
            occupied = set(body)
            for dx, depth in zip(offsets, depths):
                side = 1 if depth > 0 else -1
                slot = (1 if side == front else 7) + side * dx
                target = x + dx, y + side + depth
                arms.append(Arm(target, slot, abs(depth)))
                occupied.update((x + dx, y + side * d) for d in range(2, abs(depth) + 2))
            yield Pose(x, y, yaw, tuple(arms), body, frozenset(occupied))


@lru_cache(maxsize=32)
def _sites(n: int, x: int) -> tuple[Pose, ...]:
    return tuple(p for y in range(-4, 5) for p in _poses(n, x, y)
                 if all(i >= 1 and abs(j) <= 5 for (i, j), _, _ in p.arms))


def _route(base: Sketch, pose: Pose) -> Sketch | None:
    """Route one contact at a time. Try alternate lane orders on obstruction.

    Keep belt nodes at sorter pivots straight. An interior pivot needs both
    approach and departure horizontal; an end pivot needs only the former.
    """
    direct = {}
    bends = {}
    reserved = set(base.tracks | pose.body)
    for old in base.machines:
        reserved.update(old.body)
    for lane, arm in enumerate(pose.arms):
        x, y = base.paths[lane][-1]
        u, v = arm.target
        if u <= x or (u == x + 1 and y != v):
            return None
        required = {arm.target, (x + 1, y)}
        if u > x + 1:
            required.add((u - 1, v))
        if not reserved.isdisjoint(required):
            return None
        reserved.update(required)
        if u == x + 1:
            direct[lane] = (arm.target,)
        else:
            bends[lane] = (x + 1, y), (u - 1, v)
    for order in permutations(bends):
        blocked = reserved.copy()
        additions = direct.copy()
        for lane in order:
            start, end = bends[lane]
            blocked.difference_update((start, end))
            path = shortest(start, end, blocked)
            if not path:
                break
            additions[lane] = path + (pose.arms[lane].target,)
            blocked.update(path)
        else:
            paths = tuple(path + additions[i] for i, path in enumerate(base.paths))
            spans = tuple(max(old, arm.reach) for old, arm in zip(base.spans, pose.arms))
            return Sketch(base.machines + (pose,), paths, spans, base.occupied | pose.occupied,
                          base.tracks.union(*additions.values()))
    return None


def _extensions(base: Sketch, pitch: int):
    n = len(base.paths)
    last = base.machines[-1].x if base.machines else 1
    for x in range(last, last + pitch + 3):
        for pose in _sites(n, x):
            # Only the last three could be within one pitch in x: centres
            # are ordered and the nine candidate y coordinates fit at most
            # three mutually separated machines in any such slice.
            if (not base.occupied.isdisjoint(pose.occupied) or not base.tracks.isdisjoint(pose.body)
                    or any(x - p.x < pitch and abs(pose.y - p.y) < pitch for p in base.machines[-3:])):
                continue
            distance = 0
            for path, arm in zip(base.paths, pose.arms):
                px, py = path[-1]
                u, v = arm.target
                if u <= px or (u == px + 1 and py != v):
                    break
                distance += u - px + abs(v - py)
            else:
                yield len(base.tracks) + distance, base, pose


@lru_cache(maxsize=128)
def search(n: int, pitch: int, count: int) -> tuple[Sketch, ...]:
    """Beam by belt length, retaining diverse reach profiles and orientations."""
    if not count:
        ys = (-4, -1, 0, 1) if n == 4 else range(-1, n - 1)
        starts = tuple((0, y) for y in ys)
        return (Sketch((), tuple((p,) for p in starts), (0,) * n, frozenset(), frozenset(starts)),)
    previous = search(n, pitch, count - 1)
    trials = (t for base in previous if not base.machines or base.machines[-1].yaw != 270
              for t in _extensions(base, pitch))
    kept = {}
    terminal = None
    for bound, base, pose in sorted(trials, key=lambda t: t[0]):
        if len(kept) >= _BEAM and terminal and bound >= len(terminal.tracks):
            break
        if pose.yaw == 270:
            if terminal and bound >= len(terminal.tracks):
                continue
        else:
            spans = tuple(max(old, arm.reach) for old, arm in zip(base.spans, pose.arms))
            key = pose.yaw, spans
            if len(kept) >= _BEAM or (key in kept and bound >= len(kept[key].tracks)):
                continue
        candidate = _route(base, pose)
        if candidate is None:
            continue
        if pose.yaw == 270:
            if terminal is None or len(candidate.tracks) < len(terminal.tracks):
                terminal = candidate
        elif key not in kept or len(candidate.tracks) < len(kept[key].tracks):
            kept[key] = candidate
    return tuple(kept.values()) + ((terminal,) if terminal else ())
