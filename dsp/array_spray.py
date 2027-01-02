"""One proliferator source feeding up to two transverse coater buses.

Ordinary array crossings are at x=±11. The first bank is fed southward at
z=1 with an optional U around the southern edge to feed the second. Compact
arrays use the east crossing only. Refineries may need a second crossing for
their internal return belts, separate from the station-facing cargo.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import hypot

from .catalog import MACHINES, Machine
from .codec import Building
from .delivery import _emit_waypoints, _length, box_approach, depot_distributor, spray_port, transfer
from .proliferation import Spray
from .shared_routes import Cell, mouth
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import Point, coater

_HUB = {"ils": 2104, "pls": 2103}


@dataclass(frozen=True)
class Delivery:
    left: int
    bottom: int
    right: int
    top: int
    source: Cell | None  # additional logistics station only; reserve its north mouth for warpers
    towers: tuple[Cell, ...]
    counts: dict[int, int]
    max_rate: Fraction  # external proliferator per minute, shared by all coaters
    _spray: Spray
    _belt: Machine
    _sorter: Machine
    _stack: int
    _port: int | None
    _box: Cell | None
    _path: tuple[Point, ...]
    _loop: tuple[Point, ...]

    def ports(self, left: int, bottom: int) -> tuple[str, ...]:
        if self._spray.delivery != "belt":
            return ()
        x, y, _ = self._path[0]
        return (spray_port(x - left, y - bottom, self._spray.item),)

    def append_to(self, buildings: list[Building]) -> None:
        """In host coordinates; building zero is the host station."""
        for pole in self.towers:
            buildings.append(Building(2201, MACHINES[2201].model, *pole))
        item = self._spray.item
        source = len(buildings)
        if self.source:
            kind = self._spray.delivery
            hub = MACHINES[_HUB[kind]]
            params = station_params(kind, [item], [], {self._port: item}, output_stack=self._stack)
            buildings.append(Building(hub.id, hub.model, *self.source, params=params))
        append_supply(buildings, self._belt, self._sorter, item, self._path, self._loop,
                      station=source if self.source else 0, port=self._port, box=self._box)


def self_loop(x: int, y: int, d: int) -> tuple[Point, ...]:
    """Short return ramp from coated canisters to the self-coater's upper feed."""
    return ((x - 4 * d, y + 1, 0), (x - 4 * d, y + 2, 0), (x - 5 * d, y + 2, 0),
            (x - 6 * d, y + 2, .5), (x - 7 * d, y + 2, 1), (x - 8 * d, y + 2, 1),
            (x - 8 * d, y, 1))


def append_supply(buildings: list[Building], belt: Machine, sorter: Machine, item: int,
                  path: tuple[Point, ...], loop: tuple[Point, ...], *, station: int,
                  port: int | None, box: Cell | None) -> None:
    """Emit and bind a shared spray belt, its optional requester, and self-feed."""
    source = len(buildings)
    if box:
        depot_distributor(buildings, *box, item)
    first = _emit_waypoints(buildings, belt, path)
    edge = buildings[first]
    edge.params = (item, 0)
    if port is not None:
        edge.input, edge.input_from_slot = station, port
    elif box:
        slot = 7 if not loop else (4 if edge.x > box[0] else 10)
        transfer(buildings, sorter, source, first, item, slot)
    if loop:
        # Divert already coated units to the upper belt one cell behind the
        # self-coater. The relative direction handles either end of a bank.
        x, y, _ = loop[0]
        d = 1 if x > loop[-1][0] else -1
        pickup = next(i for i in range(first, len(buildings)) if buildings[i].x == x and buildings[i].y == y - 1)
        buildings.append(coater(x - 3 * d, y - 1, 90 if d == 1 else 270))
        branch = _emit_waypoints(buildings, belt, loop)
        transfer(buildings, sorter, pickup, branch, item)


def _power(x, high, hosts):
    """Link a source pole to the arm poles. Empty northern banks have a
    free connector site on their own x=±7 arm-tower column, away from x=0.
    """
    poles = []
    for y in (28, 18) if high else (18,):
        poles.append((x, y))
        if any(hypot(u - x, v - y) <= 17 for u, v in hosts):
            break
    else:
        # No northern bank. The central east line owns a free site here.
        bridge = (7, 12)
        if not any(3 <= hypot(u - 7, v - 12) <= 17 for u, v in hosts):
            raise ValueError("array spray power needs a central arm tower")
        poles.append(bridge)
    return tuple(poles)


def _compact_power(site, hosts, clear_y):
    """The head covers the coaters. Link the auxiliary hardware above it.

    A separate logistics station may have to stand far north of a short
    bank. A free column directly below its pole can bridge that distance.
    """
    x, y = site

    def distance(height):
        return min((hypot(x - u, height - v) for u, v in hosts), default=float("inf"))

    nearest = distance(y)
    if 3 <= nearest <= 17:
        return (site,)
    if nearest > 17:
        for mid in range(max(clear_y + 1, y - 17), y - 2):
            if 3 <= distance(mid) <= 17:
                return (site, (x, mid))
    raise ValueError("compact spray source cannot link to the array towers")


@lru_cache(maxsize=512)
def delivery(spray: Spray, belt: Machine, sorter: Machine, *, station: str,
             reuse_port: int | None, buses: tuple[tuple[int, int, int], ...],
             towers: tuple[Cell, ...], upgrades: Upgrades = Upgrades(),
             compact: bool = False, clear_y: int | None = None,
             occupied: frozenset[Cell] = frozenset()) -> Delivery:
    """Return additive hardware and half-open bounds relative to the host.

    Each bus is (x, lowest cargo y, highest cargo y). Reuse requires the host
    to reserve a clear north approach or the spare upper east socket,
    its demand slot and belt binding.
    Host poles cover all production equipment including ingredient coaters.
    Compact arms all face east. clear_y includes the northernmost cargo and
    service obstacles in the approach strip; the folded banks lie east of it.
    For ordinary boxes, occupied includes cargo (even uncoated), poles and
    reserved warper bays on both sides of the station.
    """
    if compact:
        # A box, manual inlet or reused hub can also feed a short chemical
        # approach. The self-coating loop needs the full horizontal run.
        short = not spray.self_spray and (spray.delivery in ("belt", "box") or reuse_port is not None)
        allowed_x = (6, 11) if short else (11,)
        if (len(buses) != 1 or buses[0][0] not in allowed_x or type(clear_y) is not int
                or not buses[0][1] <= buses[0][2] <= clear_y):
            raise ValueError("compact arrays need one east bus and a clear northern approach")
        clear_y = max(clear_y, 3)  # station footprint
    elif (not 1 <= len(buses) <= 2 or len({x for x, _, _ in buses}) != len(buses)
          or any(abs(x) != 11 or not -15 <= lo <= hi <= 15 for x, lo, hi in buses)):
        raise ValueError("expected one array spray bus per occupied bank")
    buses = tuple(sorted(buses, reverse=True))
    if not compact and spray.delivery == "box" and reuse_port is None:
        # A dual feed turns below the entire fan. Try starting on either
        # bank: a tall northern arm need not push the opposite box away.
        turn_y = min(-5, *(lo - 2 for _, lo, _ in buses), *(y - 2 for _, y in occupied))
        choices = []
        orders = (buses, buses[::-1]) if len(buses) == 2 else (buses,)
        for order in orders:
            x, _, high = order[0]
            # The direct ramp needs just its own strip; the horizontal
            # self-coater and its return must clear the whole station head.
            if spray.self_spray:
                top = max(3, *(hi for _, _, hi in buses), *(y for _, y in occupied))
            else:
                top = max(0, high, *(y for u, y in occupied if abs(u - x) <= 3))
            try:
                choices.append(route(spray, belt, sorter, station=station, reuse_port=None,
                                     buses=order, towers=towers, upgrades=upgrades,
                                     clear_y=top, turn_y=turn_y))
            except ValueError:
                continue  # No clear linked pole; try the other side or the original approach.
        if choices:
            return min(choices, key=lambda s: (s.top - s.bottom, sum(s.counts.values())))
    return route(spray, belt, sorter, station=station, reuse_port=reuse_port,
                 buses=buses, towers=towers, upgrades=upgrades,
                 clear_y=clear_y if compact else None, turn_y=-19)


def route(spray: Spray, belt: Machine, sorter: Machine, *, station: str, reuse_port: int | None,
          buses: tuple[tuple[int, int, int], ...], towers: tuple[Cell, ...], upgrades: Upgrades,
          clear_y: int | None, turn_y: int) -> Delivery:
    """Route ordered crossings for a validated array or recycle-bank head.

    The first bus runs south; an optional second runs north after the U at
    turn_y. A north approach can start above clear_y or at fixed Y. An
    east-facing outlet follows the reserved corridor directly to the ramp.
    """
    kind = spray.delivery
    if reuse_port is not None and (kind != station or reuse_port not in (0, 1, 2, 11)):
        raise ValueError("array station reuse requires an available spray port")
    x, low, high = buses[0]
    if reuse_port == 11 and (x != 11 or high >= 1 or spray.self_spray):
        raise ValueError('east spray port requires a clear approach above the pickups')
    d = 1 if x > 0 else -1
    dedicated = kind in _HUB and reuse_port is None
    pitch = max(STATION_PITCH.get(station, 0), STATION_PITCH.get(kind, 0))
    if clear_y is not None:
        # Reserve a level approach above the last coater before ramping, or
        # enough space for the whole second hub and its exclusion radius.
        y = clear_y + (5 if dedicated else 3)
        if dedicated and station != "none":
            y = max(y, pitch)
    else:
        y = 30 if dedicated else 20
    stack = upgrades.spray_stack(sorter, kind)
    rate = belt.speed * stack
    counts = {}
    source = box = None
    powered = False
    port = reuse_port
    loop = ()
    if dedicated:
        source = (x - 14 * d, y)
        port = 10 if d == 1 else 4
        path = [*mouth(source, port), (x - 10 * d, y, 0)]
        counts[_HUB[kind]] = 1
    elif port == 11:
        # The upper east socket already points down the spare lane. Rise
        # alongside the cargo and turn south one cell before the first pickup.
        y = 1
        path = [*mouth((0, 0), port), (4, y, 0)]
    elif port is not None:
        path = [*mouth((0, 0), port), (1 - port, 4, 0)]
        # p2 bends west immediately after clearing the mouth. Keep the three
        # central cells free at y=5..7 for a warper depot on p1.
        if port == 2:
            path.append((-2, 4, 0))
        path.append((path[-1][0], y, 0))
    else:
        if kind == "box":
            if clear_y is None:
                box = (x - 12 * d, y) if spray.self_spray else (x, y + 3)
            else:
                y, box, powered = box_approach(x, d, clear_y, towers, spray.self_spray)
            counts.update({2101: 1, 2107: 1, sorter.id: 1})
            rate = min(rate, upgrades.sorter_rate(sorter, 1, "none", False))
        if spray.self_spray:
            path = [(x - 10 * d, y, 0)]
            if kind == "belt":
                path.insert(0, (x - 10 * d, y + 3, 0))
        else:
            path = [(x, y + 1, 0), (x, y, 0), (x, y - 1, .5), (x, y - 2, 1)]
    if port is not None or spray.self_spray:
        path.extend([(x - 3 * d, y, 0), (x - 2 * d, y, .5), (x - d, y, 1), (x, y, 1)])
    if spray.self_spray:
        loop = self_loop(x, y, d)
        counts[2313] = 1
        counts[sorter.id] = counts.get(sorter.id, 0) + 1
        rate = min(rate, upgrades.return_rate(sorter, 1, stack) * spray.gross_uses)
    # An upper belt can end at the last pickup. Preserve the legacy tail on
    # the fixed-height arrays; variable-height heads end on the pickup itself.
    tail = int(clear_y is None)
    if len(buses) == 2:
        opposite, _, high = buses[1]
        path.extend([(x, turn_y, 1), (opposite, turn_y, 1), (opposite, high + tail, 1)])
    else:
        path.append((x, low - tail, 1))
    path = tuple(path)
    counts[belt.id] = _length(path) + (_length(loop) if loop else 0)
    poles = ()
    if (source or box or loop) and not powered:
        if clear_y is not None:
            site = (x - 3 * d, y + 1) if box and not loop else (x - 7 * d, y - 2)
            poles = _compact_power(site, towers, clear_y)
        else:
            poles = _power(8 * d if box and not loop else 4 * d, dedicated, towers)
        counts[2201] = len(poles)

    # Include station spacing across both repeat seams, even if the source
    # is an ILS serving a PLS production array.
    sx, sy = source or (0, 0)
    left = min(min(bus[0] for bus in buses) - 2, min(0, sx) - 5)
    right = max(max(bus[0] for bus in buses) + 3, max(0, sx) + pitch - 5)
    if clear_y is not None:
        # A direct outlet has no northern approach to reserve. Centre the
        # exclusion pitch on the station instead of pushing it north.
        bottom = min(min(p[1] for p in path), -(pitch // 2) if port == 11 else -5)
        hub_span = sy if station != "none" else 0
        top = max(max(p[1] for p in path + loop) + 2, bottom + hub_span + pitch)
        if station == "none":
            # The first bus can be as close as x=2. The source, its supply
            # loop and tower can lie west of the production belt entrances.
            left = min(0, min(p[0] for p in path + loop) - 1,
                       *(u - 1 for u, _ in poles))
            if source:
                left = min(left, sx - 5)
            if box:
                left = min(left, box[0] - 2)
            right = max(max(bus[0] for bus in buses) + 3, left + pitch)
        if source:
            top = max(top, sy + 5)
        if box:
            top = max(top, box[1] + 3)
    else:
        bottom = min(min(p[1] for p in path) - 1, -(pitch // 2))
        top = max(y + 6 if box or loop else y + 3, sy + pitch - pitch // 2)
    return Delivery(left, bottom, right, top, source, poles, counts, 60 * rate,
                    spray, belt, sorter, stack, port, box, path, loop)
