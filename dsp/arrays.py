"""Several independent production lines on one station's twelve ports.

A candidate shares one cargo hub, one optional spray source and one power
network. Ports, arm counts, supply limits and station settings are computed
before the optimizer chooses how often to paste it. See docs/arrays.md.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache

from . import array_lines, array_spray, layout, warpers
from ._fanout import Cell, Fanout, fanouts
from .catalog import MACHINES, STATION_SLOTS, Machine, Recipe
from .codec import Building
from .proliferation import Spray
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

_HUB = {"ils": 2104, "pls": 2103}


@dataclass(frozen=True, slots=True)
class _Head:
    """Fixed services and approaches, independent of production-bank length."""
    fan: Fanout
    supply: array_spray.Delivery | None
    reuse_port: int | None
    warps: tuple[warpers.Feed, ...]
    stock: tuple[Cell, ...]
    counts: dict[int, int]
    left: int
    bottom: int
    right: int
    top: int


def _corridor(port: int) -> set[Cell]:
    if port == 11:
        # Spare east socket beside the cargo bundle, through the turn
        # onto the raised transverse belt at x=11.
        return {(x, 1) for x in range(4, 12)}
    # array_spray turns the west socket outward to clear a centre depot.
    x = -2 if port == 2 else 1 - port
    return {(1 - port, 4)} | {(x, y) for y in range(4, 19)}


def _supply(fan, station, items, inputs, coated, spray, belt, sorter, upgrades, policy, *, short):
    if not spray:
        return None, None, ()
    buses = []
    for d in (1, -1):
        ys = [lane.y for a in fan.arms if a.direction == d
              for item, lane in zip(items, a.lanes) if item in coated]
        if ys:
            buses.append((d * 11, min(ys), max(ys)))
    # Reusing a slot takes a physical port, even if the item is also a feed.
    # A forced internal warper slot must still fit after reserving the spray.
    needed = set(items) | {spray.item}
    if station == "ils" and policy == "ils":
        needed.add(1210)
    reuse = None
    if (station == spray.delivery and (spray.item not in items or spray.item in inputs)
            and len(needed) <= STATION_SLOTS[station]):
        ports = (2, 1, 0) if policy == "box" and station == "ils" else (1, 2, 0)
        if short and not spray.self_spray and buses and buses[0][0] == 11 and buses[0][2] < 1:
            ports = (11, *ports)
        reuse = next((p for p in ports if p not in fan.ports
                      and fan.occupied.isdisjoint(_corridor(p))), None)
    if short or spray.delivery == 'box':
        # Reserve the actual warper hardware before sizing the approach.
        return None, reuse, tuple(buses)
    source = array_spray.delivery(spray, belt, sorter, station=station, reuse_port=reuse,
                                  buses=tuple(buses), towers=tuple(a.tower for a in fan.arms),
                                  upgrades=upgrades)
    return source, reuse, tuple(buses)


def _warp_port(fan: Fanout, reuse: int | None, kind: str):
    """Outside-to-hub corridor and an optional powered distributor site."""
    taken = set(fan.occupied)
    if reuse is not None:
        taken.update(_corridor(reuse))
    for port in ((7, 1, 4) if kind == "box" else (7, 1, 4, 6, 8, 2, 0)):
        if port in fan.ports or port == reuse:
            continue
        dx, dy = ((0, 1), (-1, 0), (0, -1))[port // 3]

        def at(distance, offset):
            return dx * distance + dy * offset, dy * distance - dx * offset

        if any(at(d, 1 - port % 3) in taken for d in range(4, 8)):
            continue
        if kind == "belt":
            return port, None
        if any(at(d, j) in taken for d in range(5, 8) for j in (-1, 1)):
            continue
        for offset in (-3, 3):
            tower = at(6, offset)
            if tower not in taken:
                return port, tower
    return None


def _warpers(fan, reuse, station, spray, supply, items, policy, belt, sorter):
    """Every ILS, including a dedicated spray ILS, needs its own service."""
    if policy == "none":
        return (), ()
    feeds = []
    stock = []
    if station == "ils":
        stored = set(items)
        if reuse is not None:
            stored.add(spray.item)
        fits = len(stored | {1210}) <= STATION_SLOTS[station]
        if policy in ("auto", "ils") and fits:
            stock.append((0, 0))
        elif policy == "ils":
            return None
        else:
            kind = "belt" if policy == "auto" else policy
            service = _warp_port(fan, reuse, kind)
            if not service:
                return None
            port, tower = service
            feeds.append(warpers.plan(belt, sorter, port=port, kind=kind, tower=tower))
    if supply and supply.source and spray.delivery == "ils":
        if policy in ("auto", "ils"):
            stock.append(supply.source)
        else:
            x, y = supply.source
            tower = (x + 3, y + 6) if policy == "box" else None
            feeds.append(warpers.plan(belt, sorter, hub=supply.source, port=1, kind=policy, tower=tower))
    return tuple(feeds), tuple(stock)


@lru_cache(maxsize=512)
def _heads(ys, items, inputs, coated, station, spray, belt, sorter, upgrades, policy,
           margin, *, short=False) -> tuple[_Head, ...]:
    heads = []
    for fan in fanouts(ys, spray is not None):
        supply, reuse, buses = _supply(fan, station, items, inputs, coated, spray, belt, sorter, upgrades, policy,
                                       short=short)
        service = _warpers(fan, reuse, station, spray, supply, items, policy, belt, sorter)
        if service is None:
            continue
        feeds, stock = service
        arms = fan.arms
        if short:
            if not buses or buses[0][0] != 11 or (reuse is None and spray.delivery != 'box'):
                continue
            # A direct outlet can continue under the hub to a second bank.
            # Keep the short north-facing approach limited to a single strip.
            if len(buses) > 1 and reuse != 11:
                continue
            # Clear the actual cargo lanes and any reserved warper bay.
            clear_y = max(5, buses[0][2] + 2, max(y for _, y in fan.occupied) + 1,
                          *(feed.top - 1 for feed in feeds))
            turn_y = min(-5, min(y for _, y in fan.occupied) - 2, *(feed.bottom - 2 for feed in feeds))
            try:
                supply = array_spray.route(spray, belt, sorter, station=station, reuse_port=reuse,
                                           buses=buses, towers=tuple(a.tower for a in arms),
                                           upgrades=upgrades, clear_y=clear_y, turn_y=turn_y)
            except ValueError:
                continue  # No connected power site for this shorter approach.
        elif spray and spray.delivery == "box":
            bays = frozenset((x, y) for f in feeds for x in range(f.left, f.right) for y in range(f.bottom, f.top))
            towers = tuple(a.tower for a in arms) + tuple(f.tower for f in feeds if f.tower)
            supply = array_spray.delivery(spray, belt, sorter, station=station, reuse_port=None,
                                          buses=buses, towers=towers, upgrades=upgrades,
                                          occupied=fan.occupied | bays)
        pitch = STATION_PITCH[station]
        left, right = -5, pitch - 5
        # One-sided collider banks need more room behind their machines
        # than in front of the belts; west arms rotate the entire hull.
        below, above = margin
        bottom = min(a.y - (below if a.direction == 1 else above) for a in arms)
        top = max(a.y + (above if a.direction == 1 else below) for a in arms)
        counts = Counter({_HUB[station]: 1, 2201: len(arms),
                          belt.id: sum(len(lane.lead) for a in arms for lane in a.lanes)})
        if spray:
            counts[2313] = len(arms) * sum(i in coated for i in items)
        for extra in (supply, *feeds):
            if extra:
                counts.update(extra.counts)
                left, bottom = min(left, extra.left), min(bottom, extra.bottom)
                right, top = max(right, extra.right), max(top, extra.top)
        # The repeated centre spacing, not the hub's position within the
        # tile, must meet the pitch. Packing dissimilar rows pads separately.
        top = max(top, bottom + pitch)
        heads.append(_Head(fan, supply, reuse, feeds, stock, dict(counts), left, bottom, right, top))
    # The shorter alternatives are a small, separate set. A cheaper upper
    # bank may not fit at the same signed cursor as a lower bank or vice versa.
    return tuple(heads) if short else tuple(_frontier(heads, belt.id))


def _frontier(heads, belt_id):
    """Drop approaches dominated for *every* line length, before scoring tiers.

    Same arms, spray source and powered hardware give the same capacity,
    stations and power. Compare fixed margins, height, expansion to the west
    and building spend separately: none may increase, even under dual caps.
    """
    groups = {}
    for h in heads:
        hardware = frozenset((i, n) for i, n in h.counts.items() if i not in (belt_id, 2201))
        key = len(h.fan.arms), hardware
        metric = (sum(h.counts.values()), h.top - h.bottom, -h.left, h.right,
                  any(a.x < 0 for a in h.fan.arms))
        options = groups.setdefault(key, {})
        if any(all(a <= b for a, b in zip(old, metric)) for old in options):
            continue
        for old in list(options):
            if all(a <= b for a, b in zip(metric, old)):
                del options[old]
        options[metric] = h
    for options in groups.values():
        yield from options.values()


@dataclass(frozen=True, slots=True)
class Candidate:
    estimate: layout.Estimate
    count: int
    lab_layers: tuple[int, ...]
    _head: _Head
    _line: array_lines.Line
    _recipe: Recipe
    _station: str
    _belt: Machine
    _spray: Spray | None
    _stack: int
    _left: int
    warpers: str  # resolved policy for rerouting the same service during folding
    warpers_fitted = True

    @property
    def open_warpers(self) -> int:
        return sum(feed.depot is None for feed in self._head.warps)

    @property
    def reuses_station(self) -> bool:
        return self._head.reuse_port is not None

    @property
    def arms(self) -> int:
        return len(self._head.fan.arms)

    def hub(self, fan: Fanout, reuse_port: int | None) -> Building:
        """Bind this winning line's materials to a straight or folded fan-out."""
        requested = list(self._recipe.inputs)
        ports = {lane.port: item if item in requested else 0 for a in fan.arms
                 for item, lane in zip(self._line.items, a.lanes, strict=True)}
        if reuse_port is not None:
            if self._spray.item not in requested:
                requested.append(self._spray.item)
            ports[reuse_port] = self._spray.item
        settings = station_params(self._station, requested, list(self._recipe.outputs), ports,
                                  output_stack=self._stack)
        hub = MACHINES[_HUB[self._station]]
        return Building(hub.id, hub.model, 0, 0, params=settings)

    def row(self) -> layout.Row:
        """Stamp the selected plan with fresh records and directed cargo links."""
        head, line = self._head, self._line
        buildings = [self.hub(head.fan, head.reuse_port)]
        for arm in head.fan.arms:
            buildings.append(Building(2201, MACHINES[2201].model, *arm.tower))
            indices = []
            d = arm.direction
            for item, lane, end in zip(line.items, arm.lanes, line.ends, strict=True):
                demand = item in self._recipe.inputs
                path = list(lane.lead)
                path.extend((arm.x + d * x, lane.y, 0) for x in range(end + 1))
                if not demand:
                    path.reverse()
                first, _ = belt_path(buildings, self._belt, path, item, demand, 0, lane.port)
                indices.append({x: first + (len(lane.lead) + x if demand else end - x)
                                for x in range(end + 1)})
                # The coater faces away from the station even on a returning
                # belt. It lies between the hub and *all* sorter contacts.
                if self._spray and self._spray.coats(self._recipe, item):
                    buildings.append(coater(d * 12, lane.y, 90 if d == 1 else 270))
            line.append_to(buildings, arm.x, arm.y, d, tuple(indices))
        exposed = finish(buildings, head.supply, head.warps, head.stock, self._left, head.bottom)
        e = self.estimate
        return layout.Row(e.width, e.height, e.capacity, e.counts.copy(), buildings, exposed,
                          output_coaters=e.output_coaters)


def finish(buildings, supply, feeds, stock, left, bottom) -> tuple[str, ...]:
    """Install station services at the hub origin, then shift the entire stamp."""
    exposed = []
    for service in (supply, *feeds):
        if service:
            service.append_to(buildings)
            exposed.extend(service.ports(left, bottom))
    for b in buildings:
        if b.item == 2104 and (b.x, b.y) in stock:
            warpers.stock(b)
        b.x -= left
        b.y -= bottom
        if b.x2 is not None:
            b.x2 -= left
            b.y2 -= bottom
    return tuple(exposed)


def candidates(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, station: str, *,
               spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
               max_lab_height: int | None = None, warpers: str = "none",
               limit: int | None = None, centered: bool = False) -> Iterator[Candidate]:
    """Estimate each arm length/fan-out without materializing its long runs."""
    inputs = frozenset(recipe.inputs)
    lines = array_lines.options(recipe, machine, belt, sorter, station, spray=spray,
                                upgrades=upgrades, max_lab_height=max_lab_height)
    # An inherited machine effect still applies to the line, but needs no
    # cargo crossing, coating power, delivery hardware or port of its own.
    if spray and not spray.needs_supply(recipe):
        spray = None
    coated = frozenset(i for i in (*recipe.inputs, *recipe.outputs) if spray and spray.coats(recipe, i))
    spray_cost = spray.per_cycle(recipe) if spray else None
    for line in lines:
        margin = (7, 7) if line.lab_layers else (6, 6)
        if machine.kind == "collider":
            # Bounds include the front Tesla row and the rear of the native
            # collider; four-lane banks instead carry a power row on each side.
            margin = {2: (4, 7), 3: (4, 8), 4: (7, 7)}[len(line.ys)]
        args = (line.ys, line.items, inputs, coated, station, spray, belt, sorter, upgrades,
                warpers, margin)
        heads = _heads(*args)
        if centered and spray and not spray.self_spray and spray.delivery in (station, "box"):
            heads += _heads(*args, short=True)
        returns = sum(i in coated and i in recipe.outputs for i in line.items)
        for head in heads:
            arms = head.fan.arms
            n = len(arms)
            counts = head.counts.copy()
            for item, count in line.counts.items():
                counts[item] = counts.get(item, 0) + n * count
            counts[belt.id] += n * sum(end + 1 for end in line.ends)
            if limit is not None and sum(counts.values()) > limit:
                continue
            rate = n * line.capacity
            if head.supply:
                rate = min(rate, head.supply.max_rate / spray_cost)
            left = head.left
            if any(a.x < 0 for a in arms):
                left = min(left, -arms[0].x - line.width)
            right = max(head.right, arms[0].x + line.width)
            score = layout.Estimate(right - left, head.top - head.bottom, rate, counts,
                                    output_coaters=n * returns)
            yield Candidate(score, line.count * n, line.lab_layers * n, head, line, recipe,
                            station, belt, spray, upgrades.station_stack, left, warpers)
