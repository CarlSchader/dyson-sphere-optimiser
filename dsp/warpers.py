"""Supply ILS warper tanks without consuming a cargo port when storage is available."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from itertools import product
from math import hypot
import re
from typing import TYPE_CHECKING

from .catalog import MACHINES, Machine, Research
from .codec import Building
from .delivery import depot_distributor, transfer
from .shared_routes import mouth
from .stations import WARPER, storage_slot
from .wiring import emit_belt

if TYPE_CHECKING:
    from .layout import Estimate, Row
    from .proliferation import Spray

POLICIES = ('none', 'auto', 'ils', 'belt', 'box')
_Cell = tuple[int, int]
# Native ILS socket groups at yaw zero. The depot faces back toward the ILS.
_NORMAL = ((0, 1), (-1, 0), (0, -1), (1, 0))
_DEPOT_SLOT = (7, 4, 1, 10)
_SIDES = ('north', 'west', 'south', 'east')


def needs_fit(estimate: Estimate, policy: str, items: Iterable[int], spray: Spray | None = None) -> bool:
    """Is materialization needed to measure extra cost or establish feasibility?

    A false result still requires fit() on the selected placement. Four or
    fewer distinct non-warper items leave room on *every* participating ILS.
    """
    if policy not in POLICIES:
        raise ValueError(f'unknown warper policy: {policy}')
    if policy == 'none' or not estimate.counts.get(2104):
        return False
    if policy in ('belt', 'box'):
        return True
    cargo = set(items) - {WARPER}
    if spray and spray.delivery == 'ils':
        cargo.add(spray.item)
    return len(cargo) >= 5


def regular_belts(estimate: Estimate, policy: str, items: Iterable[int],
                  spray: Spray | None, station: str) -> int | None:
    """Exact incremental belt bill for conventional and spatial single-stage rows.

    The western ILS reserves its south-center socket (a fourth spatial lane
    uses port 8, not 7). The mirrored second ILS leaves its north face free;
    any extra spray ILS has a clear south face. In every case the complete
    straight approach through cell 7 lies inside the existing station pitch.
    No area or power adjustment is needed. Other layouts, and boxes requiring
    a power check, must be physically fitted instead.
    """
    hubs = estimate.counts.get(2104, 0)
    if policy == 'none' or not hubs:
        return 0
    if policy == 'box':
        return None
    if policy == 'belt':
        return 3 * hubs
    if policy not in ('ils', 'auto'):
        raise ValueError(f'unknown warper policy: {policy}')
    if station != 'ils':
        return 0  # The only ILS is a dedicated, single-material spray feed.
    cargo = set(items)
    if len(cargo) > 6:
        return None  # Special lab end belts may add a fourth item to both hubs.
    if len(cargo) == 6:
        return 0  # Three items per bank plus at most one spray item.
    if spray and spray.delivery == 'ils' and hubs == 1:
        cargo.add(spray.item)
    if len(cargo - {WARPER}) <= 4:
        return 0
    if policy == 'ils':
        raise ValueError('ILS has no free warper storage slot; try auto, belt or box')
    return 3  # Only the production station is full, never its spray satellite.


def stock(hub: Building) -> None:
    """Configure a newly built ILS to refill its dedicated tank from storage."""
    if hub.item != 2104 or len(hub.params) != 2048:
        raise ValueError('warper storage requires a configured ILS')
    if WARPER in hub.params[:30:6]:
        # Even a production output in supply mode can refill the tank.
        return
    for i in range(0, 30, 6):
        if not any(hub.params[i:i + 6]):
            slot = storage_slot('ils', WARPER, demand=True)
            hub.params = hub.params[:i] + slot + hub.params[i + 6:]
            return
    raise ValueError('ILS has no free warper storage slot; try auto, belt or box')


def warper_port(x: int, y: int, yaw: float) -> str:
    side = _SIDES[(2 - round(yaw / 90)) % 4]
    return f'warper belt input ({x},{y}): Space Warper [1210] from {side}'


def _cell(hub: _Cell, port: int, distance: int, offset: int = 0) -> _Cell:
    dx, dy = _NORMAL[port // 3]
    lateral = 1 - port % 3 + offset
    return hub[0] + distance * dx + lateral * dy, hub[1] + distance * dy - lateral * dx


@dataclass(frozen=True)
class Feed:
    """A reserved, straight incoming belt plus optional box and pole."""

    left: int
    bottom: int
    right: int
    top: int
    counts: dict[int, int]
    hub: _Cell
    port: int
    belt: Machine
    sorter: Machine
    depot: _Cell | None
    tower: _Cell | None

    def ports(self, left: int, bottom: int) -> tuple[str, ...]:
        if self.depot is not None:
            return ()
        x, y = _cell(self.hub, self.port, 4)
        return (warper_port(x - left, y - bottom, 180 - 90 * (self.port // 3)),)

    def append_to(self, buildings: list[Building]) -> None:
        """Attach to a host with a reserved port, before translating coordinates."""
        index = next((i for i, b in enumerate(buildings)
                      if b.item == 2104 and (b.x, b.y) == self.hub), None)
        if index is None:
            raise ValueError('missing ILS at the reserved warper port')
        hub = buildings[index]
        field = 192 + 4 * self.port
        if hub.yaw or len(hub.params) != 2048 or any(hub.params[field:field + 4]):
            raise ValueError('warper port requires a free socket on a configured north-facing ILS')
        if any((b.output == index and b.output_to_slot == self.port)
               or (b.input == index and b.input_from_slot == self.port) for b in buildings):
            raise ValueError('warper port already has a physical link')
        hub.params = hub.params[:field] + (2,) + hub.params[field + 1:]
        outer = (*_cell(self.hub, self.port, 4), 0)
        first = emit_belt(buildings, self.belt, [outer, *reversed(mouth(self.hub, self.port))])
        buildings[first].params = (WARPER, 0)
        buildings[-1].output, buildings[-1].output_to_slot = index, self.port
        if self.depot is not None:
            src = len(buildings)
            depot_distributor(buildings, *self.depot, WARPER)
            transfer(buildings, self.sorter, src, first, WARPER, _DEPOT_SLOT[self.port // 3])
        if self.tower is not None:
            buildings.append(Building(2201, MACHINES[2201].model, *self.tower))


def plan(belt: Machine, sorter: Machine, *, port: int, hub: _Cell = (0, 0),
         kind: str, tower: _Cell | None = None) -> Feed:
    """Price a port reserved by the caller, with half-open hardware bounds.

    Reserve the spoke through cell 7. The optional depot occupies cell 6 and
    needs the two neighboring columns clear at cells 5–7. Supply a pole site
    if the host can't cover the distributor and sorter from existing towers.
    """
    if type(port) is not int or not 0 <= port < 12 or kind not in ('belt', 'box'):
        raise ValueError('expected an ILS port 0..11 and belt or box warper delivery')
    if kind == 'belt' and tower is not None:
        raise ValueError('a manual warper belt does not need a tower')
    x, y = _cell(hub, port, 4)
    end = _cell(hub, port, 7)
    xs, ys = [x, end[0]], [y, end[1]]
    counts = {belt.id: 3}
    depot = None
    if kind == 'box':
        depot = _cell(hub, port, 6)
        counts.update({2101: 1, 2107: 1, sorter.id: 1})
        xs.extend((depot[0] - 2, depot[0] + 2))
        ys.extend((depot[1] - 2, depot[1] + 2))
        if tower is not None:
            counts[2201] = 1
            xs.extend((tower[0] - 1, tower[0] + 1))
            ys.extend((tower[1] - 1, tower[1] + 1))
    return Feed(min(xs), min(ys), max(xs) + 1, max(ys) + 1, counts,
                hub, port, belt, sorter, depot, tower)


def _obstacles(buildings, hub):
    """Conservative keepouts near the ILS, independent of the length of a row."""
    blocked, poles = set(), []
    for b in buildings:
        if b.item in (2201, 2208):
            poles.append((b.x, b.y))
        # The longest approach needs seven cells and the largest host extends
        # five from its center. No distant production hardware can obstruct it.
        if abs(b.x - hub.x) > 13 or abs(b.y - hub.y) > 13:
            continue
        x, y = round(b.x), round(b.y)
        if 2010 < b.item < 2020:
            x2 = x if b.x2 is None else round(b.x2)
            y2 = y if b.y2 is None else round(b.y2)
            blocked.update(product(range(min(x, x2), max(x, x2) + 1),
                                   range(min(y, y2), max(y, y2) + 1)))
            continue
        if 2000 < b.item < 2010 or b.item == 2201:
            blocked.add((x, y))
            continue
        kind = 'receiver' if b.item == 2208 else (MACHINES[b.item].kind if b.item in MACHINES else 'auxiliary')
        radius = {'ils': 3, 'pls': 3, 'chemical': 4, 'refinery': 4, 'receiver': 4,
                  'collider': 5, 'lab': 2, 'auxiliary': 2}.get(kind, 1)
        blocked.update(product(range(x - radius, x + radius + 1), range(y - radius, y + radius + 1)))
    return blocked, poles


def _poles(center, port, blocked, poles):
    """Prefer using existing power. New towers must link and clear all poles."""
    box, edge = _cell(center, port, 6), _cell(center, port, 4)
    if all(any(hypot(x - a, y - b) <= 8 for a, b in poles) for x, y in (box, edge)):
        yield None
        return
    for d, offset in product((6, 5, 4), (3, -3, 4, -4)):
        x, y = _cell(center, port, d, offset)
        if (x, y) in blocked:
            continue
        nearest = min((hypot(x - a, y - b) for a, b in poles), default=100)
        if 3 <= nearest <= 17:
            yield x, y


def _best_feed(hub, kind, belt, sorter, buildings, bounds):
    center = (hub.x, hub.y)
    blocked, poles = _obstacles(buildings, hub)
    left, bottom, right, top = bounds
    best = None
    for port in (7, 1, 10, 4, 6, 8, 0, 2, 3, 5, 9, 11):
        offset = 192 + port * 4
        if any(hub.params[offset:offset + 4]):
            continue
        if any(_cell(center, port, d) in blocked for d in range(4, 8)):
            continue
        if kind == 'box' and any(_cell(center, port, d, side) in blocked
                                 for d in (5, 6, 7) for side in (-1, 1)):
            continue
        options = _poles(center, port, blocked, poles) if kind == 'box' else (None,)
        for tower in options:
            # Once a powered bay fits in the original tile, only a different
            # socket already covered by an existing pole can improve it.
            if best is not None and best[2] == bounds and tower is not None:
                break
            feed = plan(belt, sorter, port=port, hub=center, kind=kind, tower=tower)
            new = (min(left, feed.left), min(bottom, feed.bottom),
                   max(right, feed.right), max(top, feed.top))
            score = ((new[2] - new[0]) * (new[3] - new[1]), sum(feed.counts.values()))
            if best is None or score < best[0]:
                best = score, feed, new
            if new == bounds and tower is None:
                return feed, new
    if best is None:
        raise ValueError(f'no clear ILS port for a {kind} warper feed')
    return best[1], best[2]


def fit(row: Row, policy: str, belt: Machine, sorter: Machine, research: Research, *,
        box_fallback: bool = False) -> Row:
    """Fit each ILS; auto may try a requester instead of a loose tank belt."""
    if policy not in POLICIES:
        raise ValueError(f'unknown warper policy: {policy}')
    if policy == 'none' or not row.counts.get(2104):
        return row
    if (policy == 'box' or box_fallback) and not {86, 122} <= research.recipes:
        raise ValueError('warper box requires Depot Mk.I and Logistics Distributor research')
    buildings = list(row.buildings)
    counts = Counter(row.counts)
    bounds = 0, 0, row.width, row.height
    feeds = []
    for i, original in enumerate(row.buildings):
        if original.item != 2104:
            continue
        hub = buildings[i] = replace(original)
        slots = hub.params[:30:6]
        if policy == 'ils' or (policy == 'auto' and (WARPER in slots or 0 in slots)):
            stock(hub)
            continue
        # Keep regular storage at every free hub even when a different ILS
        # in the stamp needs a box. Forced box still applies to all hubs.
        kind = ('box' if box_fallback else 'belt') if policy == 'auto' else policy
        feed, bounds = _best_feed(hub, kind, belt, sorter, buildings, bounds)
        feed.append_to(buildings)
        counts.update(feed.counts)
        feeds.append(feed)

    left, bottom, right, top = bounds
    ports = row.ports
    if left or bottom:
        buildings = [replace(b, x=b.x - left, y=b.y - bottom,
                             x2=None if b.x2 is None else b.x2 - left,
                             y2=None if b.y2 is None else b.y2 - bottom) for b in buildings]

        def shift(match):
            return f'({int(match[1]) - left},{int(match[2]) - bottom})'

        ports = tuple(re.sub(r'\((-?\d+),(-?\d+)\)', shift, note) for note in ports)
    ports += tuple(note for feed in feeds for note in feed.ports(left, bottom))
    return replace(row, width=right - left, height=top - bottom, buildings=buildings,
                   counts=dict(counts), ports=ports)
