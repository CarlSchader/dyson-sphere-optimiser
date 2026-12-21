"""Combine whole station modules without changing the topology of any row."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from itertools import combinations
from math import hypot, sqrt
from typing import TYPE_CHECKING

from .catalog import MACHINES
from .codec import MAX_BUILDINGS, Building
from .layout import STATION_PITCH

if TYPE_CHECKING:
    from .optimizer import Module

# Center the paste on the equator. Stay under half a circumference and about
# 15 degrees north/south; these bounds include each row's reserved margins.
MAX_WIDTH = 480
MAX_HEIGHT = 84
_TOO_LARGE = "combined rows do not fit the equatorial area; use separate blueprints"


def _copy(b: Building, dx: int, dy: int, base: int) -> Building:
    return replace(
        b, x=b.x + dx, y=b.y + dy,
        x2=None if b.x2 is None else b.x2 + dx,
        y2=None if b.y2 is None else b.y2 + dy,
        output=-1 if b.output == -1 else base + b.output,
        input=-1 if b.input == -1 else base + b.input,
    )


def pack(modules: Iterable[Module], limit: int | None) -> list[Building]:
    """Pack a single station plan on balanced shelves, retaining module order.

    Row width and height are safe tiling pitches, including station clearance.
    This is a bounded placement heuristic, not an optimal rectangle packer.
    """
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("Mass Construction limit must be a positive integer")
    tiles = []
    count = area = height = 0
    station = None
    for module in modules:
        row, repeat = module.row, module.repeat
        if type(repeat) is not int or repeat < 1:
            raise ValueError("module repeat must be a positive integer")
        hubs = {b.item for b in row.buildings if b.item in (2103, 2104)}
        if len(hubs) != 1 or (station is not None and station not in hubs):
            raise ValueError("combined blueprint requires all ILS or all PLS rows")
        station = hubs.pop()
        if any(not (-1 <= ref < len(row.buildings))
               for b in row.buildings for ref in (b.input, b.output)):
            raise ValueError("building link outside its module")
        # Check counts and tile area before even expanding a list of references.
        count += len(row.buildings) * repeat
        if limit is not None and count > limit:
            raise ValueError(f"combined blueprint exceeds Mass Construction limit of {limit}")
        pitch = STATION_PITCH[MACHINES[station].kind]
        if not (pitch <= row.width <= MAX_WIDTH and pitch <= row.height <= MAX_HEIGHT):
            raise ValueError(_TOO_LARGE)
        height = max(height, row.height)
        area += row.width * row.height * repeat
        if count > MAX_BUILDINGS or area > MAX_WIDTH * MAX_HEIGHT:
            raise ValueError(_TOO_LARGE)
        tiles.extend([row] * repeat)
    if station is None:
        raise ValueError("no modules to combine")

    # Aim for roughly square small factories; place widest rows first to
    # balance load across shelves. Keep the wire indices in supplier order.
    shelves = min(MAX_HEIGHT // height, max(1, round(sqrt(area) / height)))
    widths = [0] * shelves
    offsets = [(0, 0)] * len(tiles)
    for i in sorted(range(len(tiles)), key=lambda j: tiles[j].width, reverse=True):
        shelf = min(range(shelves), key=widths.__getitem__)
        offsets[i] = widths[shelf], shelf * height
        widths[shelf] += tiles[i].width
        if widths[shelf] > MAX_WIDTH:
            raise ValueError(_TOO_LARGE)

    result = []
    for row, (dx, dy) in zip(tiles, offsets):
        base = len(result)
        result.extend(_copy(b, dx, dy, base) for b in row.buildings)

    # Check actual centers too, including rows with a second station on the right.
    hubs = [b for b in result if b.item == station]
    if any(hypot(a.x - b.x, a.y - b.y) < pitch for a, b in combinations(hubs, 2)):
        raise ValueError("insufficient station clearance in combined blueprint")
    return result
