"""One canister belt for both ends of a six-input Universe Matrix array.

West and east cargo is straight at the two coating strips. The eastern hub
has one spare, outward-facing port and a fourth demand slot. Leave the outer
south row clear for a level connection between the two elevated strips.
All geometry here is in untranslated head coordinates; estimates keep only
waypoints, so increasing the distance between the heads costs no extra probes.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import ceil, floor, hypot

from . import warpers as warp
from .array_spray import append_supply, self_loop
from .catalog import MACHINES, RECIPES, STATION_SLOTS, Machine
from .codec import Building
from .delivery import _length, spray_port as inlet
from .proliferation import Spray
from .shared_routes import Cell, mouth
from .stations import storage_slot
from .upgrades import Upgrades
from .wiring import Point, coater

_HUB = {"ils": 2104, "pls": 2103}
_RECIPE = RECIPES[75]


def _request(hub: Building, kind: str, port: int, item: int) -> None:
    """Add one demand and bind an actual outlet without renumbering cargo slots."""
    field = 192 + 4 * port
    params = list(hub.params)
    if hub.yaw or len(params) != 2048 or any(params[field:field + 4]):
        raise ValueError("Universe spray needs an unused east station port")
    for i in range(STATION_SLOTS[kind]):
        start = i * 6
        if not any(params[start:start + 6]):
            params[start:start + 6] = storage_slot(kind, item, demand=True)
            params[field:field + 2] = 1, i + 1
            hub.params = tuple(params)
            return
    raise ValueError("no east station storage slot for Universe spray")


@dataclass(frozen=True, slots=True)
class Service:
    left: int
    bottom: int
    right: int
    top: int
    counts: dict[int, int]
    max_rate: Fraction | None  # external canisters/min; None means no local coaters
    output_coaters: int
    open_warpers: int
    _spray: Spray | None
    _belt: Machine
    _sorter: Machine
    _kind: str
    _west: Cell
    _east: Cell
    _stock: bool
    _port: int | None
    _coaters: tuple[tuple[int, int, int], ...]
    _path: tuple[Point, ...]
    _loop: tuple[Point, ...]
    _box: Cell | None
    _pole: Cell | None
    _warps: tuple[warp.Feed, ...]

    @property
    def fixed_rows(self) -> tuple[int, int]:
        """Outermost invariant record centres, not padding or adjusted sockets."""
        ys = [self._west[1], self._east[1]]
        # Latitude fitting can move the first TWO nodes of a station outlet,
        # but every subsequent whole-cell belt waypoint is immutable in Y.
        fixed = self._path[2:] if self._port is not None else self._path
        ys.extend(y for _, y, _ in (*fixed, *self._loop, *self._coaters))
        if self._box:
            ys.append(self._box[1])
        for feed in self._warps:
            ys.append(warp._cell(feed.hub, feed.port, 4)[1])  # outer entry, not the tank mouth
            if feed.depot:
                ys.append(feed.depot[1])
        return min(ys), max(ys)

    def ports(self, left: int, bottom: int) -> tuple[str, ...]:
        labels = ()
        if self._path and self._spray.delivery == "belt":
            x, y, _ = self._path[0]
            labels = (inlet(x - left, y - bottom, self._spray.item),)
        return labels + tuple(label for feed in self._warps for label in feed.ports(left, bottom))

    def append_to(self, buildings: list[Building]) -> None:
        hubs = {(b.x, b.y): i for i, b in enumerate(buildings) if b.item == _HUB[self._kind]}
        west, east = hubs[self._west], hubs[self._east]
        if self._port is not None:
            _request(buildings[east], self._kind, self._port, self._spray.item)
        if self._stock:
            for index in (west, east):
                warp.stock(buildings[index])
        for feed in self._warps:
            feed.append_to(buildings)
        if not self._path:
            return
        item = self._spray.item
        for x, y, yaw in self._coaters:
            buildings.append(coater(x, y, yaw))
        if self._pole:
            buildings.append(Building(2201, MACHINES[2201].model, *self._pole))
        append_supply(buildings, self._belt, self._sorter, item, self._path, self._loop,
                      station=east, port=self._port, box=self._box)


def _covers(sites, targets):
    return all(any(hypot(x - u, y - v) <= 8 for u, v in sites) for x, y in targets)


def _power(site, targets, hosts):
    if _covers(hosts, targets):
        return None
    nearest = min((hypot(site[0] - u, site[1] - v) for u, v in hosts), default=100)
    if not 3 <= nearest <= 17 or not _covers((site,), targets):
        raise ValueError("no powered site for Universe service equipment")
    return site


def _feed(spray, belt, sorter, upgrades, west_bus, east_bus, west_ys, east_ys,
          east, north, south, hosts, port):
    """Feed the east strip southwards, optionally turning north on the west.

    If only the west needs coating, an east station can cross the clear NORTH
    edge directly; a box or loose belt can start at the west strip itself.
    """
    x = east_bus if east_ys or port is not None else west_bus
    d = -1 if x == east_bus else 1
    y = north + 3
    box = pole = None
    loop = ()
    stack = upgrades.spray_stack(sorter, spray.delivery)
    rate = belt.speed * stack
    counts = Counter()
    if port is not None:
        # Turn north immediately outside the mouth. Its east/south neighbour
        # (p9) can still receive warpers through a separate straight spoke.
        path = [*mouth(east, port), (east[0] + 4, east[1], 0), (east[0] + 4, y, 0)]
    else:
        if spray.delivery == "box":
            box = (x - 12 * d, y) if spray.self_spray else (x, y + 3)
            counts.update({2101: 1, 2107: 1, sorter.id: 1})
            rate = min(rate, upgrades.sorter_rate(sorter, 1, "none", False))
        if spray.self_spray:
            path = [(x - 10 * d, y, 0)]
            if not box:
                path.insert(0, (x - 10 * d, y + 3, 0))
        else:
            path = [(x, y + 1, 0), (x, y, 0), (x, y - 1, .5), (x, y - 2, 1)]
    if port is not None or spray.self_spray:
        path.extend(((x - 3 * d, y, 0), (x - 2 * d, y, .5), (x - d, y, 1), (x, y, 1)))
    if spray.self_spray:
        loop = self_loop(x, y, d)
        counts.update({2313: 1, sorter.id: 1})
        rate = min(rate, upgrades.return_rate(sorter, 1, stack) * spray.gross_uses)
    if east_ys and west_ys:
        path.extend(((x, south - 2, 1), (west_bus, south - 2, 1), (west_bus, max(west_ys) + 1, 1)))
    elif east_ys:
        path.append((east_bus, min(east_ys) - 1, 1))
    else:
        if x != west_bus:
            path.append((west_bus, y, 1))
        path.append((west_bus, min(west_ys) - 1, 1))
    if loop or box:
        if loop:
            site = x - 8 * d, y - 2
            targets = [(x - k * d, y) for k in (4, 7, 10)] + [(loop[0][0], y + 1)]
            if box:
                targets.append(box)
        else:
            site = x - 3 * d, y + 1
            targets = [box, (x, y + 1)]
        pole = _power(site, targets, hosts)
        if pole:
            counts[2201] += 1
    path = tuple(path)
    counts[belt.id] = _length(path) + (_length(loop) if loop else 0)
    return path, loop, box, pole, counts, 60 * rate


@lru_cache(maxsize=512)
def plan(spray: Spray | None, belt: Machine, sorter: Machine, *, station: str, upgrades: Upgrades,
         west: Cell, east: Cell, west_bus: int, east_bus: int, west_lanes: tuple, east_lanes: tuple,
         north: int, south: int, towers: tuple[Cell, ...], spray_port: int = 10, warpers: str = "none",
         west_free: int | None = None) -> Service:
    """Additional service bill in the common, pre-translation head frame.

    Lane tuples are (ground Y, item, ingredient?). Leave one straight cargo
    cell at west_bus+1 / east_bus-1 for each coater. Require candidate poles
    to cover them. Reserve the eastern middle outlet for same-station spray;
    outer streets north+1..north+6 and south-2 must be clear. Forced loose/
    boxed warpers additionally require an unused western north/south bay.
    The caller constructs both production-only hubs (bindings and stacking)
    before append_to; this object installs every remaining building/setting.
    """
    if station not in _HUB or west[1] != east[1] or west_bus >= east_bus or warpers not in warp.POLICIES:
        raise ValueError("unsupported Universe station head or service policy")
    if spray_port != 10:
        raise ValueError("Universe spray requires free east-facing port 10")
    counts = Counter()
    bounds = [(west[0], west[1], west[0] + 1, west[1] + 1), (east[0], east[1], east[0] + 1, east[1] + 1)]
    painted = []
    paths = []
    outputs = 0
    for x, lanes, yaw in ((west_bus + 1, west_lanes, 90), (east_bus - 1, east_lanes, 270)):
        ys = []
        for y, item, demand in lanes:
            if spray is not None and spray.coats(_RECIPE, item, demand=demand):
                if not south <= y <= north:
                    raise ValueError("Universe coating lane outside head bounds")
                ys.append(y)
                painted.append((x, y, yaw))
                bounds.append((x - 2, y, x + 3, y + 1))
                outputs += not demand
        paths.append(ys)
    if not _covers(towers, ((x, y) for x, y, _ in painted)):
        raise ValueError("station head cannot power its Universe cargo coaters")
    path = loop = ()
    box = pole = rate = port = None
    if spray is not None and spray.needs_supply(_RECIPE):
        if not painted or spray.delivery not in (station, "box", "belt"):
            raise ValueError("Universe spray requires reused station, box or belt")
        port = spray_port if spray.delivery == station else None
        path, loop, box, pole, extra, rate = _feed(spray, belt, sorter, upgrades, west_bus, east_bus,
                                                 *paths, east, north, south, towers, port)
        counts.update(extra)
        counts[2313] += len(painted)
        bounds.extend((floor(x), floor(y), ceil(x) + 1, ceil(y) + 1) for x, y, _ in (*path, *loop))
        if box:
            x, y = box
            bounds.append((x - 2, y - 2, x + 3, y + 3))
        if pole:
            x, y = pole
            bounds.append((x - 1, y - 1, x + 2, y + 2))
    feeds = []
    if station != "ils" and warpers not in ("none", "auto"):
        raise ValueError("explicit warper service requires ILS heads")
    if warpers in ("box", "belt"):
        if west_free not in (1, 7):
            raise ValueError("Universe cargo has no clear west warper port")
        hosts = towers + ((pole,) if pole else ())
        for hub, p in ((west, west_free), (east, 9)):
            feed = warp.plan(belt, sorter, hub=hub, port=p, kind=warpers)
            if feed.depot:
                x, y = feed.depot
                site = (x - 3, y) if hub == west else (x + 1, y - 3)
                tower = _power(site, (feed.depot, warp._cell(hub, p, 4)), hosts)
                if tower:
                    feed = warp.plan(belt, sorter, hub=hub, port=p, kind=warpers, tower=tower)
            feeds.append(feed)
            counts.update(feed.counts)
            bounds.append((feed.left, feed.bottom, feed.right, feed.top))
    left, bottom, right, top = zip(*bounds)
    return Service(min(left), min(bottom), max(right), max(top), dict(counts), rate, outputs,
                   len(feeds) if warpers == "belt" else 0, spray, belt, sorter, station, west, east,
                   station == "ils" and warpers in ("auto", "ils"), port, tuple(painted), path, loop,
                   box, pole, tuple(feeds))
