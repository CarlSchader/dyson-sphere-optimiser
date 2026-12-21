"""Single proliferator supply for an entire multi-arm station array.

The cargo crossings are fixed at x=±11. Run down the first bank at z=1,
then around the south edge to feed the opposite bank if present. Compact
arrays use just the eastern crossing and a variable-height approach strip.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import hypot

from .catalog import MACHINES, Machine
from .codec import Building
from .delivery import _emit_waypoints, _length, depot_distributor, spray_port, transfer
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
        if self._box:
            depot_distributor(buildings, *self._box, item)
        first = _emit_waypoints(buildings, self._belt, self._path)
        edge = buildings[first]
        edge.params = (item, 0)
        if self._port is not None:
            edge.input, edge.input_from_slot = source if self.source else 0, self._port
        elif self._box:
            slot = 7 if not self._loop else (4 if edge.x > self._box[0] else 10)
            transfer(buildings, self._sorter, source, first, item, slot)
        if self._loop:
            # Divert already coated units to an elevated return over the main
            # path one cell behind the self-coater. West-only banks mirror X.
            x, y, _ = self._loop[0]
            d = 1 if x > 0 else -1
            pickup = next(i for i in range(first, len(buildings))
                          if buildings[i].x == x and buildings[i].y == y - 1)
            buildings.append(coater(x - 3 * d, y - 1, 90 if d == 1 else 270))
            branch = _emit_waypoints(buildings, self._belt, self._loop)
            transfer(buildings, self._sorter, pickup, branch, item)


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
             compact: bool = False, clear_y: int | None = None) -> Delivery:
    """Return additive hardware and half-open bounds relative to the host.

    Each bus is (x, lowest cargo y, highest cargo y). Reuse requires the host
    to reserve an unobstructed north port, its demand slot and belt binding.
    Host poles cover all production equipment including ingredient coaters.
    Compact arms all face east. clear_y includes the northernmost cargo and
    service obstacles in the approach strip; the folded banks lie east of it.
    """
    if compact:
        if (len(buses) != 1 or buses[0][0] != 11 or type(clear_y) is not int
                or not buses[0][1] <= buses[0][2] <= clear_y):
            raise ValueError("compact arrays need one east bus and a clear northern approach")
        clear_y = max(clear_y, 3)  # station footprint
    elif (not 1 <= len(buses) <= 2 or len({x for x, _, _ in buses}) != len(buses)
          or any(abs(x) != 11 or not -15 <= lo <= hi <= 15 for x, lo, hi in buses)):
        raise ValueError("expected one array spray bus per occupied bank")
    kind = spray.delivery
    if reuse_port is not None and (kind != station or reuse_port not in (0, 1, 2)):
        raise ValueError("array station reuse requires an available north port")
    buses = sorted(buses, reverse=True)
    x, low, _ = buses[0]
    d = 1 if x > 0 else -1
    dedicated = kind in _HUB and reuse_port is None
    pitch = max(STATION_PITCH[station], STATION_PITCH.get(kind, 0))
    if compact:
        # Reserve a level approach above the last coater before ramping, or
        # enough space for the whole second hub and its exclusion radius.
        y = max(clear_y + 5, pitch) if dedicated else clear_y + 3
    else:
        y = 30 if dedicated else 20
    stack = upgrades.spray_stack(sorter, kind)
    rate = belt.speed * stack
    counts = {}
    source = box = None
    port = reuse_port
    loop = ()
    if dedicated:
        source = (x - 14 * d, y)
        port = 10 if d == 1 else 4
        path = [*mouth(source, port), (x - 10 * d, y, 0)]
        counts[_HUB[kind]] = 1
    elif port is not None:
        path = [*mouth((0, 0), port), (1 - port, 4, 0)]
        # p2 bends west immediately after clearing the mouth. Keep the three
        # central cells free at y=5..7 for a warper depot on p1.
        if port == 2:
            path.append((-2, 4, 0))
        path.append((path[-1][0], y, 0))
    else:
        if kind == "box":
            box = (x - 12 * d, y) if spray.self_spray else (x, y + 3)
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
        loop = ((x - 4 * d, y + 1, 0), (x - 4 * d, y + 2, 0), (x - 5 * d, y + 2, 0),
                (x - 6 * d, y + 2, .5), (x - 7 * d, y + 2, 1), (x - 8 * d, y + 2, 1),
                (x - 8 * d, y, 1))
        counts[2313] = 1
        counts[sorter.id] = counts.get(sorter.id, 0) + 1
        rate = min(rate, upgrades.return_rate(sorter, 1, stack) * spray.gross_uses)
    if len(buses) == 2:
        opposite, _, high = buses[1]
        path.extend([(x, -19, 1), (opposite, -19, 1), (opposite, high + 1, 1)])
    else:
        # The upper supply belt can end at the final coater's pickup node,
        # as in game exports. Preserve the legacy tail on non-compact stamps.
        path.append((x, low if compact else low - 1, 1))
    path = tuple(path)
    counts[belt.id] = _length(path) + (_length(loop) if loop else 0)
    poles = ()
    if source or box or loop:
        if compact:
            site = (8, y + 1) if box and not loop else (4, y - 2)
            poles = _compact_power(site, towers, clear_y)
        else:
            poles = _power(8 * d if box and not loop else 4 * d, dedicated, towers)
        counts[2201] = len(poles)

    # Include station spacing across both repeat seams, even if the source
    # is an ILS serving a PLS production array.
    sx, sy = source or (0, 0)
    left = min(min(bus[0] for bus in buses) - 2, min(0, sx) - 5)
    right = max(max(bus[0] for bus in buses) + 3, max(0, sx) + pitch - 5)
    if compact:
        bottom = min(low, -5)
        top = max(max(p[1] for p in path + loop) + 2, bottom + sy + pitch)
        if source:
            top = max(top, sy + 5)
        if box:
            top = max(top, box[1] + 3)
    else:
        bottom = min(min(p[1] for p in path) - 1, -(pitch // 2))
        top = max(y + 6 if box or loop else y + 3, sy + pitch - pitch // 2)
    return Delivery(left, bottom, right, top, source, poles, counts, 60 * rate,
                    spray, belt, sorter, stack, port, box, path, loop)
