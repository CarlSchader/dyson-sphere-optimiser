"""A bounded channel router for chains with many connections to shared hubs.

Lay complete banks beside one another with their cargo ends facing north.
Give each end its own column. Nested links can stay on the ground; where a
later column must cross a link, lift that link one level on both ends.
"""

from __future__ import annotations

from dataclasses import replace

from . import belt_routes as router, lat_layout
from .box_packing import _piece
from .codec import Building
from .layout import Row
from .packing import MAX_HEIGHT, MAX_WIDTH
from .stations import STATION_PITCH


def _face_north(node, belt):
    """An uncoated open row exports east. Reverse it to join the west apron."""
    bs = node.row.buildings
    docks = list(node.docks)
    manual = []
    for idx, incoming in node.external:
        b = bs[idx]
        if b.yaw % 90:
            raise ValueError('non-cardinal external cargo')
        manual.append(router.Dock(idx, (round(b.yaw / 90) + 2 * incoming) % 4))
    docks.extend(manual)
    docks.extend(router.Dock(idx, 0) for idx in node.inlets)
    if not docks:
        raise ValueError('missing cargo sockets')
    hub = any(node.row.counts.get(i) for i in (2103, 2104))
    if hub or node.requester or docks[0].slot >= 0:
        turns = 0
    elif all(d.direction == 1 for d in docks):
        turns = 3
    else:
        turns = 1
        for k, dock in enumerate(docks):
            if dock.direction != 1:
                continue
            prev = {b.output: j for j, b in enumerate(bs) if b.item == belt.id and b.output >= 0}
            j = dock.index
            path = [j]
            while j in prev:
                j = prev[j]
                if bs[j].y != bs[dock.index].y or j in path:
                    raise ValueError('cannot reverse a bent output')
                path.append(j)
            if len(path) < 2 or bs[j].input >= 0 or bs[dock.index].output >= 0:
                raise ValueError('cannot reverse a machine port')
            if bs is node.row.buildings:
                bs = [replace(b) for b in bs]
            for i, nxt in zip(path, [*path[1:], -1]):
                bs[i].output, bs[i].output_to_slot, bs[i].yaw = nxt, int(nxt >= 0), 270
            bs[j].params, bs[dock.index].params = bs[dock.index].params, ()
            for arm in bs:
                if arm.output_offset and arm.output in path:
                    arm.output_offset *= -1
            docks[k] = router.Dock(j, 3)
    row = replace(node.row, buildings=bs, ports=())
    if turns:
        row = lat_layout.rotate(row, turns)
    return row, tuple(d._replace(direction=(d.direction + turns) % 4) for d in docks)


def _apron(node, belt):
    row, docks = _face_north(node, belt)
    p = _piece(row, .96)
    left, right = p.left, p.left + p.width - 1
    top, bottom = p.bottom + p.height - 1, p.bottom
    hubs = tuple((b.x, b.y, STATION_PITCH['ils' if b.item == 2104 else 'pls'])
                 for b in row.buildings if b.item in (2103, 2104))
    if node.tanks:
        bottom = min(bottom, -7)
    pads = []
    for dock in docks:
        b = row.buildings[dock.index]
        x, y = b.x, b.y
        lead = []
        if dock.slot >= 0:
            # The actual two-node splitter mouths are added by the emitter.
            dx, dy = router._DIRS[dock.slot]
            x, y = x + 2 * dx, y + 2 * dy
            lead.append((x, y))
            if dock.slot == 2:
                lead.extend((x + u, y) for u in range(1, 4))
                x += 3
        elif node.requester:
            # Keep each arm's pickup belt straight before turning north.
            # The south socket goes around the east belt, clear of the pole.
            if dock.direction == 2:
                lead.extend((v, y) for v in range(1, 5))
                x = 4
            elif dock.direction in (1, 3):
                x += 1 if dock.direction == 1 else -1
                lead.append((x, y))
        elif dock.direction in (1, 3):
            # Station side sockets closest to north turn first. An upper
            # coater feed instead turns beyond the outer edge of its bank.
            d = 1 if dock.direction == 1 else -1
            steps = 2 - y if hubs else max(2, right + 1 - x)
            lead.extend((x + d * u, y) for u in range(1, steps + 1))
            x += d * steps
        elif dock.direction == 2 and hubs:
            # South side sockets clear the tower at y=-4. The central
            # socket, when not used by a tank, passes behind both turns.
            if not x:
                y -= 1
                lead.append((x, y))
                bottom = min(bottom, y)
            d = -1 if x < 0 else 1
            turn = d * (8 if x else 9)
            lead.extend((v, y) for v in range(x + d, turn + d, d))
            x = turn
        elif dock.direction != 0:
            raise ValueError('no clear approach to the cargo channel')
        left, right = min(left, x), max(right, x)
        lead.extend((x, v) for v in range(y + 1, top + 2))
        pads.append(tuple(lead))
    if len({path[-1][0] for path in pads}) != len(pads):
        raise ValueError('overlapping dock columns')
    pose = router._Pose(row, docks, (), (), (left, bottom, right, top), hubs)
    return pose, pads


def _link(path, level, raised):
    x, y = path[-1]
    lead = [(u, v, 0) for u, v in path]
    lead.extend((x, v, 0) for v in range(y + 1, level - (2 if raised else 0)))
    if raised:
        lead.extend(((x, level - 2, .5), (x, level - 1, 1)))
    return lead


def _plan(nodes, edges, pieces, order, belt):
    placed, pads, loose = {}, {}, []
    right, bottom, last_hub = -1, 0, None
    for i in order:
        pose, ends = pieces[i]
        left, south, east, top = pose.bounds
        dx, dy = right + 1 - left, -top
        if pose.hubs:
            if last_hub is not None:
                dx = max(dx, last_hub[0] + max(last_hub[1], pose.hubs[0][2]))
            last_hub = dx, pose.hubs[0][2]
        right, bottom = dx + east, min(bottom, dy + south)
        placed[i] = pose, dx, dy
        for j, path in enumerate(ends):
            pads[i, j] = [(x + dx, y + dy) for x, y in path]
            if j >= len(nodes[i].docks):
                loose.append((i, j))
    if right >= MAX_WIDTH:
        return None

    def interval(e):
        return sorted((pads[e.src][-1][0], pads[e.dst][-1][0]))

    intervals, wires = [], {}
    waiting = {p[-1][0] for p in pads.values()}
    for edge in sorted(edges, key=lambda e: abs(pads[e.src][-1][0] - pads[e.dst][-1][0])):
        lo, hi = interval(edge)
        waiting.difference_update((lo, hi))
        raised = any(lo < col < hi for col in waiting)
        previous = max((level for l, r, level in intervals if l < hi and r > lo), default=1)
        level = previous + (4 if raised else 1)
        intervals.append((lo, hi, level))
        start, end = pads[edge.src], pads[edge.dst]
        x, u = start[-1][0], end[-1][0]
        step = 1 if x < u else -1
        bridge = [(v, level, int(raised)) for v in range(x, u + step, step)]
        wires[edge] = [*_link(start, level, raised), *bridge, *reversed(_link(end, level, raised))]
    top = max((v for _, _, v in intervals), default=1)
    # Bring every manual hookup out beyond the crossovers. The label and
    # signal belong to the new end, not a buried point inside the factory.
    members = [node._replace(external=(), inlets=()) for node in nodes]
    for i, j in loose:
        node = nodes[i]
        pos = j - len(node.docks)
        spray = pos >= len(node.external)
        incoming = spray or node.external[pos][1]
        path = pads[i, j]
        x = path[-1][0]
        item = placed[i][0].row.buildings[placed[i][0].docks[j].index].params[0]
        marker = Building(belt.id, belt.model, 0, 0, yaw=180 if incoming else 0,
                          input_to_slot=1, params=(item, 0))
        row = Row(1, 1, 0, {belt.id: 1}, [marker], ())
        dock = router.Dock(0, 2)
        k = len(members)
        members.append(router.Node(row, (dock,), inlets=(0,) if spray else (),
                                   external=() if spray else ((0, incoming),)))
        placed[k] = router._Pose(row, (dock,), (), (), (0, 0, 0, 0), ()), x, top + 2
        lead = [*path, *((x, y) for y in range(2, top + 2))]
        src, dst = ((k, 0), (i, j)) if incoming else ((i, j), (k, 0))
        wires[router.Edge(src, dst, item)] = lead[::-1] if incoming else lead
    top += 2 if loose else 0
    if top - bottom >= MAX_HEIGHT:
        return None
    return members, (placed, wires, (0, bottom, right, top))


def rows(nodes, edges, belt, objective, latitude, *, balanced=False):
    try:
        pieces = [_apron(node, belt) for node in nodes]
    except ValueError:
        return
    hubs = [i for i, (p, _) in enumerate(pieces) if p.hubs]
    banks = [i for i, (p, _) in enumerate(pieces) if not p.hubs]
    # Put the stations at several positions among their cargo banks, and
    # try following graph neighbors rather than recipe ID order.
    orders = []
    for start in (0, len(banks) - 1):
        remaining = list(banks)
        order = [remaining.pop(start)]
        while remaining:
            neighbors = [p[0] for e in edges for p in (e.src, e.dst)
                         if e.src[0] == order[-1] or e.dst[0] == order[-1]]
            pick = next((i for i in remaining if i in neighbors), remaining[0])
            order.append(pick)
            remaining.remove(pick)
        orders.append(order)
    trials = []
    for banks_order in [banks, *orders]:
        for offset in (0, .5, 1):
            order = list(banks_order)
            for k, hub in enumerate(hubs):
                order.insert(round(len(banks) * (k + offset) / len(hubs)) + k, hub)
            trial = _plan(nodes, edges, pieces, order, belt)
            if trial:
                _, (_, paths, (_, bottom, right, top)) = trial
                length = sum(map(len, paths.values()))
                w, h = right + 1, top - bottom + 1
                area = w * h + ((w - h) ** 2 if balanced else 0)
                score = (area, length) if objective == 'footprint' else (length, area)
                trials.append((score, trial))
    for _, (members, plan) in sorted(trials, key=lambda pair: pair[0]):
        raw = router._emit(members, list(plan[1]), plan, belt)
        try:
            if latitude is not None:
                yield lat_layout.fit_centered(raw, latitude), raw
            else:
                lat_layout.check_equatorial(raw)
                yield raw, None
        except ValueError:
            continue
