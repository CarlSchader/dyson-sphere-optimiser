"""Place rigid production rows around the physical belts joining their ports.

A dock is a retained end of a cargo belt, or a socket on a new splitter.
The adjacent grid cell is reserved before routing anything else. A search
state comprises disjoint rotated row footprints and already-used belt cells;
there are no implicit crossings, teleporting edges or item-mixing mergers.
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from heapq import heappop, heappush
from math import atan2, degrees
from typing import NamedTuple

from . import lat_layout, planet, splitters
from ._lat_clearance import _body
from .box_packing import _piece
from .catalog import ITEMS, MACHINES, Machine
from .delivery import spray_port
from .layout import Row
from .packing import MAX_HEIGHT, MAX_WIDTH, _copy
from .stations import STATION_PITCH
from .warpers import warper_port
from .wiring import emit_belt

Cell = tuple[int, int]
Port = tuple[int, int]  # node index, dock index
_DIRS = ((0, 1), (1, 0), (0, -1), (-1, 0))


class Dock(NamedTuple):
    index: int
    direction: int  # clockwise from north, outward
    slot: int = -1  # native splitter port, or -1 for a belt


class Node(NamedTuple):
    row: Row
    docks: tuple[Dock, ...]
    reversible: tuple[int, ...] = ()  # uncoated straight input lanes only
    inlets: tuple[int, ...] = ()  # exposed proliferator inlets face north
    external: tuple[tuple[int, bool], ...] = ()  # cargo belt index, incoming
    tanks: tuple[int, ...] = ()  # exposed warper inlets
    requester: bool = False  # a standalone multi-port cargo depot


class Edge(NamedTuple):
    src: Port
    dst: Port
    item: int


def _junction(nodes, ports, item, edges, merge):
    """Build a splitter tree, using at most three branches per junction."""
    queue = deque(ports)
    while len(queue) > 1:
        trunk = 1 if merge else 3
        slots = (0, 2) if len(queue) == 2 else (0, 2, (trunk + 2) % 4)
        i = len(nodes)
        row = Row(5, 5, 0, {2020: 1}, [splitters.splitter(2, 2)], ())
        nodes.append(Node(row, tuple(Dock(0, s, s) for s in (trunk, *slots))))
        for j in range(1, len(slots) + 1):
            end = queue.popleft()
            edges.append(Edge(end, (i, j), item) if merge else Edge((i, j), end, item))
        queue.append((i, 0))
    return queue[0]


def connect(nodes: list[Node], edges: list[Edge], item: int, sources: list[Port], sinks: list[Port],
            boundary: Port | None = None, *, top_up=False):
    src = _junction(nodes, sources, item, edges, True)
    dst = _junction(nodes, sinks, item, edges, False)
    if boundary is not None:
        # Always use internal co-products before an external top-up, and
        # serve consumers before diverting any surplus to the supply box.
        i = len(nodes)
        split = splitters.splitter(2, 2, priority_input=3 if top_up else None,
                                    priority_output=None if top_up else 1)
        nodes.append(Node(Row(5, 5, 0, {2020: 1}, [split], ()),
                          tuple(Dock(0, s, s) for s in (3, 1, 0))))
        edges.append(Edge(src, (i, 0), item))
        edges.append(Edge(boundary, (i, 2), item) if top_up else Edge((i, 2), boundary, item))
        src = (i, 1)
    edges.append(Edge(src, dst, item))


@dataclass(frozen=True)
class _Pose:
    row: Row
    docks: tuple[Dock, ...]
    gates: tuple[Cell, ...]
    cells: tuple[Cell, ...]
    bounds: tuple[int, int, int, int]
    hubs: tuple[tuple[int, int, int], ...]  # x, y, exclusion pitch


def _approaches(node):
    """An uncoated intake can instead enter at the far end of a machine bank.

    The entire lane reverses, including signed sorter offsets. Never move
    an input past a coater or reverse a through-flow/special port belt.
    """
    yield node
    if node.requester:
        return  # locked port order; rotate the whole depot instead
    if node.docks and node.docks[0].slot >= 0:
        # Try either handedness when closing a dependency cycle. On a
        # priority junction keep the straight-through ports unchanged.
        if any(node.row.buildings[0].params):
            yield Node(node.row, (*node.docks[:2], Dock(0, 2, 2)))
        else:
            yield Node(node.row, (node.docks[0], *node.docks[:0:-1]))
    if not node.reversible:
        return
    source = node.row.buildings
    choices = [node.reversible]
    if len(node.reversible) > 1:
        choices.extend((i,) for i in node.reversible)
    for changes in choices:
        bs, docks = list(source), list(node.docks)
        for j in changes:
            first = docks[j].index
            indices = set()
            prev, i = -1, first
            while i >= 0:
                b = source[i]
                if i in indices or b.item != source[first].item or b.y != source[first].y:
                    raise ValueError('expected a straight intermediate input belt')
                indices.add(i)
                bs[i] = replace(b, output=prev, output_to_slot=int(prev != -1), yaw=270, params=())
                prev, i = i, b.output
            bs[prev].params = source[first].params
            docks[j] = Dock(prev, 1)
            for k, arm in enumerate(source):
                if arm.input in indices and arm.input_offset:
                    bs[k] = replace(arm, input_offset=-arm.input_offset)
        yield node._replace(row=replace(node.row, buildings=bs), docks=tuple(docks), reversible=())


def _pose(node, turns, scale):
    row = lat_layout.rotate(node.row, turns) if turns else node.row
    piece = _piece(row, scale)
    cells = {(x + piece.left, y + piece.bottom) for x, y in piece.cells}
    for i in node.inlets:
        inlet = row.buildings[i]
        cells.update((inlet.x, inlet.y + d) for d in range(1, 4))
    for i, incoming in (*node.external, *((j, True) for j in node.tanks)):
        b = row.buildings[i]
        side = (round(b.yaw / 90) + 2 * incoming) % 4
        dx, dy = _DIRS[side]
        cells.update((b.x + d * dx, b.y + d * dy) for d in range(1, 4))
    hubs = tuple((b.x, b.y, STATION_PITCH[MACHINES[b.item].kind]) for b in row.buildings
                 if b.item in (2103, 2104))
    gates = []
    for dock in node.docks:
        b = row.buildings[dock.index]
        dx, dy = _DIRS[(dock.direction + turns) % 4]
        step = 2 if dock.slot >= 0 else 1
        gate = round(b.x) + step * dx, round(b.y) + step * dy
        if gate in gates:
            return None
        if gate in cells:
            # A belt can clear the edge of its *own* assembler even though
            # rounding the full building out to whole cells covers that lane.
            x, y = gate
            if any(l - .3 <= x <= r + .3 and s - .3 <= y <= n + .3
                   for other in row.buildings for l, s, r, n in _body(other, scale)):
                return None
        gates.append(gate)
    cells.update(gates)
    xs, ys = zip(*cells)
    return _Pose(row, node.docks, tuple(gates), tuple(cells), (min(xs), min(ys), max(xs), max(ys)), hubs)


def _walk(start, used):
    """Nearby endpoints in shortest-path order. Do not cross another dock."""
    q = deque([(start, (start,))])
    seen = {start}
    while q:
        (x, y), path = q.popleft()
        yield x, y, path
        if len(path) >= 36:
            continue
        for dx, dy in _DIRS:
            at = x + dx, y + dy
            if at not in seen and at not in used:
                seen.add(at)
                q.append((at, (*path, at)))


def _between(start, end, used):
    """Close an additional dependency to an already placed row (bounded A*)."""
    q = [(0, 0, start)]
    prev = {start: None}
    distance = {start: 0}
    while q and len(prev) < 5000:
        _, steps, pos = heappop(q)
        if pos == end:
            path = []
            while pos is not None:
                path.append(pos)
                pos = prev[pos]
            return tuple(reversed(path))
        if steps > distance[pos]:
            continue
        for dx, dy in _DIRS:
            x, y = nxt = pos[0] + dx, pos[1] + dy
            if (nxt != end and nxt in used) or distance.get(nxt, steps + 2) <= steps + 1:
                continue
            distance[nxt] = steps + 1
            prev[nxt] = pos
            heappush(q, (steps + 1 + abs(x - end[0]) + abs(y - end[1]), steps + 1, nxt))
    return None


def _translate(pose, dx, dy):
    return tuple((x + dx, y + dy) for x, y in pose.gates)


def _escape(start, used, bounds):
    """Do not wall in a dock which still has an unplaced neighbor."""
    left, bottom, right, top = bounds
    seen = {start}
    pending = deque([start])
    while pending:
        x, y = pending.popleft()
        if x in (left, right) or y in (bottom, top):
            return True
        for dx, dy in _DIRS:
            nxt = x + dx, y + dy
            if nxt not in used and nxt not in seen:
                seen.add(nxt)
                pending.append(nxt)
    return False


def _attempt(variants, adj, root, reverse, objective, balanced, width, height, leaves=False):
    """Grow a connected placement, prioritizing rows with multiple constraints."""
    anchor = variants[root][0]
    placed = {root: (anchor, 0, 0)}
    ports = {root: anchor.gates}
    used = set(anchor.cells)
    paths = {}
    hubs = list(anchor.hubs)
    l, s, r, n = anchor.bounds
    while len(placed) < len(variants):
        frontier = defaultdict(list)
        for parent in placed:
            for local, other, edge in adj[parent]:
                if other[0] not in placed:
                    frontier[other[0]].append((ports[parent][local], other[1], edge))
        if not frontier:
            # Explicit bot transfers can separate the factory into islands.
            # Start another component without inventing a belt between them.
            i = max((j for j in range(len(variants)) if j not in placed), key=lambda j: len(adj[j]))
            p = variants[i][0]
            x0, y0, x1, y1 = p.bounds
            gap = max((pitch for _, _, pitch in hubs), default=0) if p.hubs else 0
            dx, dy = r + 1 + gap - x0, s - y0
            r, n = x1 + dx, max(n, y1 + dy)
            if r - l >= width or n - s >= height:
                return None
            placed[i] = p, dx, dy
            ports[i] = _translate(p, dx, dy)
            used.update((x + dx, y + dy) for x, y in p.cells)
            hubs.extend((x + dx, y + dy, pitch) for x, y, pitch in p.hubs)
            continue
        i = max(frontier, key=lambda k: (len(frontier[k]), -len(adj[k]) if leaves else len(adj[k]),
                                        k if reverse else -k))
        (start, dock, edge), *extra = frontier[i]
        waiting = [gate for k, ends in frontier.items() if k != i for gate, _, _ in ends]
        free_docks = [local for local, other, _ in adj[i] if other[0] not in placed]
        best = None
        stop = 36
        checks = 0
        for gx, gy, path in _walk(start, used):
            if len(path) > stop or checks >= 48:
                break
            for p in variants[i]:
                dx, dy = gx - p.gates[dock][0], gy - p.gates[dock][1]
                a, b, c, d = p.bounds
                x0, y0, x1, y1 = min(l, a + dx), min(s, b + dy), max(r, c + dx), max(n, d + dy)
                if x1 - x0 >= width or y1 - y0 >= height:
                    continue
                if p.hubs and any((x + dx - u) ** 2 + (y + dy - v) ** 2 < max(a, b) ** 2
                                  for x, y, a in p.hubs for u, v, b in hubs):
                    continue
                # The two gates may share a single connecting belt cell.
                if any((x + dx, y + dy) in used and (x + dx, y + dy) != (gx, gy) for x, y in p.cells):
                    continue
                added = {(x + dx, y + dy) for x, y in p.cells}
                if not added.isdisjoint(path[:-1]):
                    continue
                gates = _translate(p, dx, dy)
                wires = {edge: path}
                added.update(path)
                checks += 1
                for first, other, link in extra:
                    branch = _between(first, gates[other], used | added)
                    if not branch:
                        break
                    wires[link] = branch
                    added.update(branch)
                    for x, y in branch:
                        x0, y0, x1, y1 = min(x, x0), min(y, y0), max(x, x1), max(y, y1)
                else:
                    w, h = x1 - x0 + 1, y1 - y0 + 1
                    if w > width or h > height:
                        continue
                    length = sum(map(len, wires.values()))
                    area = w * h + ((w - h) ** 2 if balanced else 0)
                    key = (area, length) if objective == 'footprint' else (length, area)
                    if best is not None and key >= best:
                        continue
                    bounds = (x0, y0, x1, y1)
                    taken = used | added
                    if not all(_escape(gate, taken, bounds) for gate in waiting + [gates[j] for j in free_docks]):
                        continue
                    best = key
                    choice = (p, dx, dy), gates, added, wires, bounds
                    stop = min(stop, len(path) + 4)
        if best is None:
            return None
        placed[i], ports[i], added, wires, (l, s, r, n) = choice
        used.update(added)
        pose, dx, dy = placed[i]
        hubs.extend((x + dx, y + dy, pitch) for x, y, pitch in pose.hubs)
        for link, path in wires.items():
            paths[link] = path if link.dst[0] == i else path[::-1]
    return placed, paths, (l, s, r, n)


def _emit(nodes, edges, plan, belt):
    placed, paths, (left, bottom, right, top) = plan
    bs, offsets, ports = [], [], []
    for i in range(len(nodes)):
        pose, dx, dy = placed[i]
        base = len(bs)
        offsets.append(base)
        bs.extend(_copy(b, dx - left, dy - bottom, base) for b in pose.row.buildings)
        for j in nodes[i].inlets:
            b = bs[base + j]
            ports.append(spray_port(b.x, b.y, b.params[0]))
        for j in nodes[i].tanks:
            b = bs[base + j]
            ports.append(warper_port(b.x, b.y, b.yaw))
        for j, incoming in nodes[i].external:
            b = bs[base + j]
            side = ('north', 'east', 'south', 'west')[(round(b.yaw / 90) + 2 * incoming) % 4]
            role = 'input' if incoming else 'output'
            ports.append(f'{side} {role} ({b.x},{b.y}): {ITEMS[b.params[0]]} [{b.params[0]}]')

    def endpoint(port):
        i, j = port
        dock = placed[i][0].docks[j]
        index = offsets[i] + dock.index
        b = bs[index]
        side = (round(b.yaw / 90) + dock.slot) % 4
        mouth = splitters.mouth((b.x, b.y), side) if dock.slot >= 0 else ()
        return index, dock.slot, mouth

    turns = set()
    for edge in edges:
        src, outlet, first = endpoint(edge.src)
        dst, inlet, last = endpoint(edge.dst)
        path = [(p[0] - left, p[1] - bottom, p[2] if len(p) == 3 else 0) for p in paths[edge]]
        start = emit_belt(bs, belt, [*first, *path, *reversed(last)])
        end = len(bs) - 1
        if first:
            bs[start].input, bs[start].input_from_slot = src, outlet
            if nodes[edge.src[0]].requester:
                bs[start].params = (edge.item, 0)  # signal each port of a shared depot
        else:
            bs[src].output, bs[src].output_to_slot = start, 1
            turns.update((src, start))
        bs[end].output, bs[end].output_to_slot = dst, inlet if last else 1
        if not last:
            turns.update((end, dst))
    # A depot used to terminate these runs. Recompute both tangents where
    # they now turn into a belt, leaving all sorter contact offsets intact.
    prev = {b.output: b for b in bs if b.item == belt.id and b.output in turns}
    for j in turns:
        if j in prev and bs[j].output >= 0:
            a, b = prev[j], bs[bs[j].output]
            bs[j].yaw = degrees(atan2(b.x - a.x, b.y - a.y)) % 360
    # When two different hubs lie near opposite edges, spacing each copy
    # by just one station pitch would collide across the seam.
    hubs = [(x + dx, y + dy, p) for pose, dx, dy in placed.values() for x, y, p in pose.hubs]
    width, height = right - left + 1, top - bottom + 1
    if hubs:
        xs, ys, pitches = zip(*hubs)
        width = max(width, max(xs) - min(xs) + max(pitches))
        height = max(height, max(ys) - min(ys) + max(pitches))
    return Row(width, height, 0,
               dict(Counter(b.item for b in bs)), bs, tuple(ports),
               output_coaters=sum(node.row.output_coaters for node in nodes))


def routes(nodes: list[Node], edges: list[Edge], belt: Machine, objective: str, balanced: bool,
           latitude: planet.Latitude | None, *, attempts_limit: int | None = None):
    """Yield valid placements, starting with the best geometric estimate."""
    center = latitude or planet.latitude(0)
    width = min(MAX_WIDTH, center.cells // 2)
    height = min(MAX_HEIGHT, 2 * min(center.row - center.min_row, center.max_row - center.row) + 1)
    far = min(center.band.last_row, abs(center.row) + height // 2 + 2)
    scale = min(1., planet.scale_x(far, center.segments))
    variants, original, opposite = [], [], []
    for node in nodes:
        choices = [[p for t in range(1 if node.inlets else 4) if (p := _pose(variant, t, scale)) is not None
                    and p.bounds[2] - p.bounds[0] < width and p.bounds[3] - p.bounds[1] < height]
                   for variant in _approaches(node)]
        poses = [p for group in choices for p in group]
        if not poses:
            return
        variants.append(poses)
        original.append(choices[0] or poses)
        opposite.append([p for group in choices[1:] for p in group] or poses)
    adj = defaultdict(list)
    for edge in edges:
        adj[edge.src[0]].append((edge.src[1], edge.dst, edge))
        adj[edge.dst[0]].append((edge.dst[1], edge.src, edge))
    busy = max(range(len(nodes)), key=lambda k: len(adj[k]))
    roots = dict.fromkeys((busy, edges[-1].dst[0], 0, len(nodes) - 1)) if edges else (0,)
    solutions = []
    attempts = [(variants, i, rev, objective) for i in roots for rev in (False, True)]
    if any(len(a) != len(b) for a, b in zip(original, variants)):
        attempts.extend((poses, i, rev, 'footprint') for poses in (original, opposite)
                        for i in roots for rev in (False, True))
    if len(nodes) < 12 and len(edges) >= len(nodes):
        attempts.extend((variants, i, rev, 'leaves') for i in roots for rev in (False, True))
    limit = attempts_limit if attempts_limit is not None else (32 if len(nodes) < 12 else 6)
    for poses, root, reverse, priority in attempts[:limit]:
        plan = _attempt(poses, adj, root, reverse, priority, balanced, width, height, priority == 'leaves')
        if plan is None:
            continue
        _, paths, (l, s, r, n) = plan
        length = sum(map(len, paths.values()))
        w, h = r - l + 1, n - s + 1
        area = w * h + ((w - h) ** 2 if balanced else 0)
        score = (area, length) if objective == 'footprint' else (length, area)
        solutions.append((score, plan))
    for _, plan in sorted(solutions, key=lambda v: v[0]):
        raw = _emit(nodes, edges, plan, belt)
        try:
            if latitude is not None:
                yield lat_layout.fit_centered(raw, latitude), raw
            else:
                lat_layout.check_equatorial(raw)
                yield raw, None
        except ValueError:
            continue
