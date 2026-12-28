"""Operational EM-Rail Ejectors: station-fed, input-only Solar Sail arrays.

One cycle consumes a sail. Nominal capacity assumes a clear firing window;
it is not a prediction of orbital visibility. No crafting recipe is set on
an ejector. See docs/launch.md for the native settings and spacing rules.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from . import layout
from .array_spray import append_supply, self_loop
from .catalog import AUX_MACHINES, MACHINES, Machine, Recipe, Research
from .chain import Plan, Stage
from .codec import Building
from .delivery import _length
from .proliferation import Spray, validate_spray
from .search import SearchInfo, SprayPolicy
from .shared_routes import mouth
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

SAIL = 1501
EJECTOR = Machine(2311, 72, 'ejector', Fraction(1), 1800)
RECIPE = Recipe(0, 'ejector', Fraction(3), {SAIL: 1}, {}, 'Solar Sail launch', productive=False)
_HUB = {'ils': 2104, 'pls': 2103}
_TOWER = MACHINES[2201]
_SOCKET = 2.25 / layout._GRID


@dataclass(frozen=True)
class Launch:
    orbit: int | str
    ejectors: int
    rate_per_ejector: Fraction
    capacity: Fraction  # installed, after physical feed limits, before external supply caps


def orbit_settings(orbit: int | str) -> tuple[int, int, int]:
    # Orbit ID, sandbox boost (never enabled), Auto Orbit.
    if orbit == 'auto':
        return 0, 0, 1
    if type(orbit) is not int or not 1 <= orbit <= 20:
        raise ValueError('orbit must be an integer from 1 to 20 or auto')
    return orbit, 0, 0


def rate_per_ejector(spray: Spray | None) -> Fraction:
    return 60 / RECIPE.seconds * (spray.speed_factor if spray else 1)


def power(counts: dict[int, int], spray: Spray | None, stack: int) -> Fraction:
    """Active launchers plus logistics. All coaters take station-fed cargo."""
    kw = sum(MACHINES[i].kw * n for i, n in counts.items() if i in MACHINES)
    kw += AUX_MACHINES[2313].kw * counts.get(2313, 0) * stack
    return Fraction(kw) + counts[EJECTOR.id] * EJECTOR.kw * (spray.power_factor if spray else 1)


def check_clearance(stamps) -> None:
    """Test actual spherical chords, including the meridian seam and other bands.

    Each stamp supplies (buildings, signed origin row, longitude cells).
    Sorters and low belts/coaters do not obstruct an ejector's barrel.
    """
    from .polar import _chord, _world

    guns, towers, stations = [], [], []
    groups = {2311: guns, 2201: towers, 2103: stations, 2104: stations}
    for buildings, origin, cells in stamps:
        for b in buildings:
            if b.item in groups:
                groups[b.item].append(_world(b.x, origin + b.y, cells))
    for i, gun in enumerate(guns):
        if any(_chord(gun, other) < 10.61 for other in guns[:i]):
            raise ValueError('EM-Rail Ejectors are too close together')
        if (any(_chord(gun, tower) < 7.65 for tower in towers)
                or any(_chord(gun, hub) < 14.30 for hub in stations)):
            raise ValueError('EM-Rail Ejector muzzle obstructed by a tower or station')


def plans(policy: SprayPolicy, research: Research, info: SearchInfo) -> Iterator[Plan]:
    """One unit of demand denotes one launch/min, not a manufactured sail."""
    if not {70, 71} <= research.recipes:
        raise ValueError('Solar Sail Orbit System research is required for EM-Rail Ejectors')
    modes = [None]
    if policy.tier:
        if policy.mode == 'extra':
            raise ValueError('EM-Rail Ejectors support speedup only, not extra products')
        if policy.target == 'outputs':
            raise ValueError('EM-Rail Ejectors have no outputs to coat')
        spray = Spray(policy.tier, 'speed', policy.delivery, policy.self_spray, target='inputs')
        validate_spray(RECIPE, spray, research)
        modes = [spray, None] if policy.target == 'auto' else [spray]
    info.graphs = 1
    for mode in modes:
        if info.evaluated >= info.budget:
            info.truncated = True
            return
        info.evaluated += 1
        stage = Stage(RECIPE, Fraction(1), mode)
        imports = {SAIL: Fraction(1)}
        if mode:
            imports[mode.item] = stage.spray_rate
        yield Plan((stage,), imports, {}, (0,))


def _station(kind, x, y, ports, spray, spray_ports, stack):
    machine = MACHINES[_HUB[kind]]
    demand = [SAIL]
    bindings = dict.fromkeys(ports, SAIL)
    if spray:
        demand.append(spray.item)
        bindings.update(dict.fromkeys(spray_ports, spray.item))
    params = station_params(kind, demand, [], bindings, output_stack=stack)
    return Building(machine.id, machine.model, x, y, params=params)


def _ejector(bs, x, y, pickup, sorter, orbit):
    """Connect the north or south socket on a yaw-zero ejector, one cell out."""
    belt = bs[pickup]
    side = 1 if belt.y > y else -1
    yaw = 180 if side == 1 else 0
    target = len(bs)
    bs.append(Building(EJECTOR.id, EJECTOR.model, x, y, params=orbit_settings(orbit)))
    bs.append(Building(sorter.id, sorter.model, belt.x, belt.y, 0, yaw,
                       x, y + side * _SOCKET, 0, yaw, input=pickup, output=target,
                       input_from_slot=-1, input_to_slot=1, output_to_slot=2 if side == 1 else 3,
                       params=(1,)))


def _tower(bs, x, y):
    bs.append(Building(_TOWER.id, _TOWER.model, x, y))


def _line(bs, hub, port, direction, offset, end, belt):
    """An east/west station feed. Return the belt index at each straight X."""
    x, y = hub
    side = 1 if offset > 0 else -1
    start = x + 4 * direction
    path = [*mouth(hub, port), *((start, y + d, 0) for d in range(side, offset, side))]
    indices = {}
    for u in range(start, end + direction, direction):
        indices[u] = len(bs) + len(path)
        path.append((u, y + offset, 0))
    belt_path(bs, belt, path, SAIL, True, 0, port)
    return indices


def _coating_path(x, y, port, direction, height, stop, self_spray):
    """A clear level approach, two half ramps and a transverse upper bus."""
    line = y + height
    bus = x + direction * (17 if self_spray else 7)
    path = [*mouth((x, y), port)]
    if height:
        path.append((x, line, 0))
    elif self_spray:
        path.append((x + 4 * direction, line, 0))  # clear the fractional mouth before the long run
    path.extend(((bus - 3 * direction, line, 0), (bus - 2 * direction, line, .5),
                 (bus - direction, line, 1), (bus, line, 1), (bus, y + stop, 1)))
    loop = self_loop(bus, line, direction) if self_spray else ()
    return tuple(path), loop


def _feed_limit(belt, sorter, station, upgrades, spray):
    """A whole station belt, and one dedicated one-grid sorter per launcher."""
    rate = rate_per_ejector(spray)
    if upgrades.sorter_rate(sorter, 1, station, True) * 60 < rate:
        raise ValueError('sorter cannot sustain the launch rate')
    return upgrades.belt_rate(belt, sorter, station, True) * 60


@dataclass(frozen=True)
class Strip:
    """One or two parallel banks on a 10-cell grid with a common station."""

    station: str
    belt: Machine
    sorter: Machine
    orbit: int | str
    stack: int
    spray: Spray | None
    lengths: tuple[int, ...]
    first: int
    estimate: layout.Estimate

    @property
    def arms(self):
        return len(self.lengths)

    def row(self) -> layout.Row:
        x, y = 5, self.estimate.height // 2
        ports = (11, 9)[:self.arms]
        bs = [_station(self.station, x, y, ports, self.spray, (1,), self.stack)]
        _tower(bs, x + 5, y)
        if self.spray:
            path, loop = _coating_path(x, y, 1, 1, 4, 1 if self.arms == 1 else -3, self.spray.self_spray)
            append_supply(bs, self.belt, self.sorter, self.spray.item, path, loop, station=0, port=1, box=None)
            if loop:
                _tower(bs, x + 13, y)
        # A pole five cells diagonally from both banks clears the moving
        # barrels while powering both complete sorter transfers.
        for i in range(max(self.lengths)):
            _tower(bs, x + self.first - 5 + 10 * i, y)
        for side, port, n in zip((1, -1), ports, self.lengths):
            sites = range(x + self.first, x + self.first + n * 10, 10)
            indices = _line(bs, (x, y), port, 1, 2 * side, sites[-1] + 1, self.belt)
            if self.spray:
                bs.append(coater(x + (18 if self.spray.self_spray else 8), y + 2 * side))
            for site in sites:
                _ejector(bs, site, y + 5 * side, indices[site], self.sorter, self.orbit)
        e = self.estimate
        if Counter(b.item for b in bs) != e.counts:
            raise ValueError('launch bank differs from its priced hardware')
        return layout.Row(e.width, e.height, e.capacity, e.counts, bs, ())


def strips(station, belt, sorter, orbit, upgrades, spray, *, paired: bool) -> Iterator[Strip]:
    """Enumerate balanced banks within one 480-cell equatorial repeat pitch."""
    from .packing import MAX_WIDTH

    feed = _feed_limit(belt, sorter, station, upgrades, spray)
    rate = rate_per_ejector(spray)
    first = 25 if spray and spray.self_spray else 15
    maximum = min((MAX_WIDTH - 5 - first - 10) // 10 + 1, ceil(feed / rate))
    for arms in range(1, 3 if paired else 2):
        base = Counter({_HUB[station]: 1, _TOWER.id: 1})
        if spray:
            path, loop = _coating_path(0, 0, 1, 1, 4, 1 if arms == 1 else -3, spray.self_spray)
            base[2313] = arms + int(bool(loop))
            base[belt.id] = _length(path)
            if loop:
                base[belt.id] += _length(loop)
                base[sorter.id] += 1
                base[_TOWER.id] += 1
        for n in range(arms, maximum * arms + 1):
            lengths = (n,) if arms == 1 else ((n + 1) // 2, n // 2)
            last = first + 10 * (lengths[0] - 1)
            counts = base.copy()
            counts[EJECTOR.id] = n
            counts[sorter.id] += n
            counts[_TOWER.id] += lengths[0]
            counts[belt.id] += sum(first + 10 * (k - 1) + 1 for k in lengths)
            # One spray feed can always service both lines: even Mk.I has
            # 12 charges per can and the source uses the same belt and stack.
            capacity = sum(min(k * rate, feed) for k in lengths)
            estimate = layout.Estimate(5 + last + 10, max(20, STATION_PITCH[station]), capacity, dict(counts))
            yield Strip(station, belt, sorter, orbit, upgrades.station_stack, spray, lengths, first, estimate)
