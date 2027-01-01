"""Combine station or box modules without changing the topology of any row."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace
from itertools import combinations
from math import ceil, hypot, sqrt
from typing import TYPE_CHECKING

from .catalog import ITEMS, MACHINES
from .codec import MAX_BUILDINGS, Building, bounds
from .delivery import spray_port
from .stations import STATION_PITCH
from .warpers import WARPER, warper_port

if TYPE_CHECKING:
    from .optimizer import Module
    from .planet import Latitude

# Center the paste on the equator. Stay under half a circumference and about
# 15 degrees north/south; these bounds include each row's reserved margins.
MAX_WIDTH = 480
MAX_HEIGHT = 84
_TOO_LARGE = "combined rows do not fit the equatorial area; use separate blueprints"


def startup_port(x: int, y: int, item: int, yaw: float) -> str:
    """Label the one-time inlet by the side from which to feed it."""
    side = ("south", "west", "north", "east")[round(yaw / 90) % 4]
    return f"startup belt input ({x},{y}): {ITEMS[item]} [{item}] from {side} (one-time)"


def _copy(b: Building, dx: int, dy: int, base: int) -> Building:
    return replace(
        b, x=b.x + dx, y=b.y + dy,
        x2=None if b.x2 is None else b.x2 + dx,
        y2=None if b.y2 is None else b.y2 + dy,
        output=-1 if b.output == -1 else base + b.output,
        input=-1 if b.input == -1 else base + b.input,
    )


def _pitch(hub: Building) -> int:
    return STATION_PITCH[MACHINES[hub.item].kind]


def pack(modules: Iterable[Module], limit: int | None, *, preference: str | None = None,
         latitude: Latitude | None = None) -> list[Building]:
    """Pack in module order. Only closed depot layouts may interlock.

    The shelf fallback reserves full repeat pitches, including station
    exclusion and the approaches needed by open service belts.
    """
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("Mass Construction limit must be a positive integer")
    groups = []
    count = pitch = 0
    station = None
    for module in modules:
        row, repeat = module.row, module.repeat
        if type(repeat) is not int or repeat < 1:
            raise ValueError("module repeat must be a positive integer")
        hubs = [b for b in row.buildings if b.item in (2103, 2104)]
        # The host emits production hubs first; an auxiliary spray hub can be
        # either kind. Its presence alone does not connect a belt-only factory.
        service_ports = ("spray belt input ", "warper belt input ", "startup belt input ")
        # A closed row of bot depots has no hub or station exclusion zone.
        # A lone spray requester never closes an exposed production belt.
        mode = hubs[0].item if hubs else (2101 if row.counts.get(2107) else None)
        if (mode is None or any(not port.startswith(service_ports) for port in row.ports)
                or (station is not None and station != mode)):
            raise ValueError("combined blueprint requires all ILS, all PLS or all box production rows")
        station = mode
        if any(not (-1 <= ref < len(row.buildings))
               for b in row.buildings for ref in (b.input, b.output)):
            raise ValueError("building link outside its module")
        # Check counts and tile area before even expanding a list of references.
        count += len(row.buildings) * repeat
        if limit is not None and count > limit:
            raise ValueError(f"combined blueprint exceeds Mass Construction limit of {limit}")
        need = max(map(_pitch, hubs), default=1)
        if (count > MAX_BUILDINGS or not need <= row.width <= MAX_WIDTH
                or not need <= row.height <= MAX_HEIGHT):
            raise ValueError(_TOO_LARGE)
        pitch = max(pitch, need)
        groups.append((row, repeat, hubs))
    if not groups:
        raise ValueError("no modules to combine")
    if (preference in ('dense', 'balanced') and station == 2101
            and sum(n for _, n, _ in groups) > 1 and not any(row.ports for row, _, _ in groups)):
        from .box_packing import nest

        try:
            baseline = _shelves(groups, pitch)
        except ValueError:
            baseline = None  # the padded shelves may be too big while the actual buildings fit
        packed = nest(groups, baseline, preference, latitude)
        if packed is None:
            raise ValueError(_TOO_LARGE)
        return packed
    return _shelves(groups, pitch)


def _shelves(groups, pitch):
    # Pad every shelf seam for the largest station in the *whole* plan. A
    # neighboring row may be PLS-only even when its neighbor has a spray ILS.
    tiles = []
    height = area = 0
    for row, repeat, hubs in groups:
        dx = dy = 0
        w, h = row.width, row.height
        if hubs:
            dx = max(0, ceil(5 - min(h.x for h in hubs)))
            dy = max(0, ceil(pitch // 2 - min(h.y for h in hubs)))
            w = dx + max(w, ceil(max(h.x for h in hubs)) + pitch - 5)
            h = dy + max(h, ceil(max(h.y for h in hubs)) + pitch - pitch // 2)
        height = max(height, h)
        area += w * h * repeat
        if height > MAX_HEIGHT or area > MAX_WIDTH * MAX_HEIGHT:
            raise ValueError(_TOO_LARGE)
        tiles.extend([(row, w, dx, dy)] * repeat)

    # Aim for roughly square small factories; place widest rows first to
    # balance load across shelves. Keep the wire indices in supplier order.
    shelves = min(MAX_HEIGHT // height, max(1, round(sqrt(area) / height)))
    widths = [0] * shelves
    offsets = [(0, 0)] * len(tiles)
    for i in sorted(range(len(tiles)), key=lambda j: tiles[j][1], reverse=True):
        _, width, dx, dy = tiles[i]
        shelf = min(range(shelves), key=widths.__getitem__)
        offsets[i] = widths[shelf] + dx, shelf * height + dy
        widths[shelf] += width
        if widths[shelf] > MAX_WIDTH:
            raise ValueError(_TOO_LARGE)

    result = []
    for (row, _, _, _), (dx, dy) in zip(tiles, offsets):
        base = len(result)
        result.extend(_copy(b, dx, dy, base) for b in row.buildings)

    # Check actual centers too, including rows with a second station on the right.
    hubs = [b for b in result if b.item in (2103, 2104)]
    if any(hypot(a.x - b.x, a.y - b.y) < max(_pitch(a), _pitch(b))
           for a, b in combinations(hubs, 2)):
        raise ValueError("insufficient station clearance in combined blueprint")
    return result


def _seed_inlets(buildings):
    """Trace each seed merger's non-priority inlet back to its first belt.

    The internal gross-discharge lane can also have an unattached first
    tile bearing the loop item's signal. It ends at a split, not a merger.
    """
    previous = {}
    incoming = defaultdict(list)
    for i, b in enumerate(buildings):
        if 2000 < b.item < 2010 and b.output >= 0:
            if buildings[b.output].item == 2020:
                incoming[b.output].append(i)
            else:
                previous[b.output] = i
    for junction, edges in incoming.items():
        if len(edges) != 2:
            continue
        secondary = [i for i in edges if not buildings[junction].params[buildings[i].output_to_slot]]
        if len(secondary) == 1:
            i = secondary[0]
            while i in previous:
                i = previous[i]
            yield i


def packed_ports(modules: Iterable[Module], limit: int | None, *,
                 buildings: list[Building] | None = None) -> tuple[str, ...]:
    """Locate open service belts from the final, optionally latitude-fitted selection."""
    modules = tuple(modules)
    if not any(m.row.ports for m in modules):
        return ()
    if buildings is None:
        buildings = pack(modules, limit)
    x0, y0, _, _ = bounds(buildings)
    # Check actual edges rather than parsing row descriptions. In particular a
    # distributor-fed belt has no input link, but does have an incoming sorter.
    targets = {b.output for b in buildings}
    starters = set(_seed_inlets(buildings)) if any(b.item == 2020 for b in buildings) else set()
    ports = []
    for i, b in enumerate(buildings):
        if not 2000 < b.item < 2010 or not b.params or b.input != -1 or i in targets:
            continue
        x, y = round(b.x) - x0, round(b.y) - y0
        if i in starters:
            ports.append(startup_port(x, y, b.params[0], b.yaw))
        elif b.params[0] == WARPER:
            ports.append(warper_port(x, y, b.yaw))
        elif b.params[0] in (1141, 1142, 1143):
            ports.append(spray_port(x, y, b.params[0]))
    return tuple(ports)
