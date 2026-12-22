"""Necessary (never sufficient) tests before expanding long station arms.

For a centred, straight array the empty margins of the repeat pitch do not
locate its cursor. Work in the candidate's original hub-relative coordinates;
translating every record by an integer does not affect this test.
"""

from __future__ import annotations

from math import ceil, floor

from . import arrays, warpers
from ._lat_clearance import _boxes
from .lat_layout import hubs_clear
from .layout import _FRAMES
from .planet import Latitude, scale_range


def may_fit_array(candidate: object, latitude: Latitude) -> bool:
    """Reject only impossible initial centred fits; uncertain designs pass through.

    The full fit remains mandatory. In particular we don't approximate pole
    coverage using the original sites, because the physical fitter can move them.
    """
    if type(candidate) is not arrays.Candidate:
        return True  # ordinary rows, folded candidates and seeded refineries
    head, line = candidate._head, candidate._line
    arms = head.fan.arms
    kind = line._machine.kind
    if kind not in _FRAMES or not arms or not line.towers:
        return True

    # Straight bank belts reach these end cells regardless of belt direction.
    # A station's socket and first two mouth nodes are NOT fixed cells. The
    # remaining lead nodes and the tower centres are exactly fan.occupied.
    end = max(line.ends)
    west, east = -3, 3  # fixed minimum station footprint
    for a in arms:
        tip = a.x + a.direction * end
        west, east = min(west, tip), max(east, tip)
    if east - west + 1 > latitude.cells // 2:
        return False

    # The min/max record centres set the *initial* native cursor, with no
    # safety padding. All machine sockets lie between their machine and belt
    # rows. Mouth nodes likewise lie between the hub and the third belt node.
    ys = [0]
    ys.extend(y for _, y in head.fan.occupied)
    south, north = -3, 3
    bases = len(line.lab_layers) or line.count
    banks = line.banks
    for a in arms:
        d = a.direction
        ys.extend(lane.y for lane in a.lanes)
        ys.extend(a.y + d * y for _, y in line.towers)
        ys.append(a.tower[1])
        # All machines in a given bank share the same Y. A single machine
        # populates just the first bank, not both. Rotations matter for plants.
        turns = (_FRAMES[kind].yaw // 90 + (2 if d < 0 else 0)) % 4
        boxes = _boxes(kind, turns)
        for offset, _ in banks[:bases]:
            y = a.y + d * offset
            ys.append(y)
            for _, lo, _, hi in boxes:
                south = min(south, y + floor(lo + .5))
                north = max(north, y + ceil(hi + .5) - 1)

    supply = head.supply
    if supply:
        # The service is described by waypoints. Interpolated belt nodes,
        # depot arms and the self-coater always lie within these centre bounds.
        start = 2 if supply._port is not None else 0
        ys.extend(y for _, y, _ in supply._path[start:])
        ys.extend(y for _, y, _ in supply._loop)
        ys.extend(y for _, y in supply.towers)
        if supply._box:
            ys.append(supply._box[1])
        if supply.source:
            y = supply.source[1]
            ys.append(y)
            south, north = min(south, y - 3), max(north, y + 3)
    for feed in head.warps:
        ys.append(warpers._cell(feed.hub, feed.port, 4)[1])
        if feed.depot:
            ys.append(feed.depot[1])
        if feed.tower:
            ys.append(feed.tower[1])

    low, high = min(ys), max(ys)
    origin = latitude.row - (low + high + 1) // 2
    first, last = origin + min(south, low), origin + max(north, high)
    # check() verifies the envelope BEFORE adjusting any poles. Neither these
    # mandatory cells nor the full first-pass interval may straddle a tropic.
    if first < latitude.min_row or last > latitude.max_row:
        return False
    # Match the outer metric limits in _lat_clearance.check. A wider real
    # envelope can only worsen these extrema, never bring them back in range.
    narrow, wide = scale_range(first, last, latitude.segments)
    if narrow < .845 or wide > 1.14:
        return False
    if supply and supply.source:
        x, y = supply.source
        seg = latitude.segments
        host = arrays._HUB[candidate._station], 0, origin, seg
        depot = arrays._HUB[supply._spray.delivery], x, origin + y, seg
        if not hubs_clear(host, depot):
            return False
    return True
