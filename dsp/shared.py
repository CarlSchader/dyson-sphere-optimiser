"""Whole-factory candidates with direct transfers between different recipes.

Input is the exact balance for one final product/minute. Each physical transfer
has a load in items per final product; there are no intermediate imports or
unpriced connections. See docs/shared.md for search bounds and exclusions.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import replace
from fractions import Fraction
from itertools import combinations, product
from typing import NamedTuple

from . import layout
from .catalog import AUX_MACHINES, ITEMS, MACHINES, STATION_SLOTS, Machine
from .chain import Plan, Stage
from .codec import Building
from .delivery import Delivery, delivery
from .proliferation import Spray
from .shared_routes import heading, mouth, shapes
from .stations import station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

MAX_STAGES = 3
MAX_MACHINES = 4
MAX_LANES = 4
_HUB = {"ils": 2104, "pls": 2103}
_GRID = 1.257894  # metres per equatorial cell


class Part(NamedTuple):
    machine: Machine
    count: int
    sorter: Machine  # external arms and outgoing direct transfers of this stage


class Candidate(NamedTuple):
    row: layout.Row  # capacity in final products/min, NOT cycles/min
    power_kw: Fraction
    stages: tuple[Part, ...]
    belt_items: tuple[int, ...] | None = None  # None denotes the original direct-sorter design


def _supported(stage: Stage) -> bool:
    return stage.recipe.kind in ("assembler", "smelter") and len(stage.recipe.outputs) == 1


def _coats(stage: Stage, item: int) -> bool:
    return stage.spray is not None and stage.spray.coats(stage.recipe, item)


def _direct(producer: Stage, consumer: Stage, item: int) -> bool:
    # A slot-to-slot sorter always carries the producer's raw output. It can
    # neither paint the item nor supply a consumer relying on painted inputs.
    return (not _coats(producer, item) and not _coats(consumer, item)
            and (not consumer.spray or consumer.spray.mode == "off"))


def _groups(children, root):
    """Connected pairs/triples in the forest of exclusive-consumer edges."""
    for child in children[root]:
        yield child, root
        for grandchild in children[child]:
            yield grandchild, child, root
    for a, b in combinations(children[root], 2):
        yield a, b, root


def subplans(unit: Plan) -> Iterable[tuple[tuple[int, ...], Fraction, Plan]]:
    """Yield supplier-first indices, required terminal items per overall product,
    and a normalized Plan for one terminal item. Only the terminal may export.
    A co-product, a split source or a second consumer disqualifies a hidden
    transfer. Spray consumption is always external, even for a matching item.
    """
    stages = unit.stages
    consumers = defaultdict(list)
    producers = Counter()
    for i, stage in enumerate(stages):
        producers.update(stage.recipe.outputs.keys())
        for item in stage.recipe.inputs:
            consumers[item].append(i)
    children = [[] for _ in stages]
    for i, stage in enumerate(stages):
        if not _supported(stage):
            continue
        item, quantity = next(iter(stage.outputs.items()))
        if producers[item] != 1 or len(consumers[item]) != 1 or item in unit.surplus:
            continue
        parent = consumers[item][0]
        sink = stages[parent]
        if parent > i and _supported(sink) and _direct(stage, sink, item):
            if stage.cycles * quantity == sink.cycles * sink.recipe.inputs[item]:
                children[parent].append(i)
    for root, stage in enumerate(stages):
        for indices in _groups(children, root):
            output = stage.cycles * next(iter(stage.outputs.values()))
            group = tuple(replace(stages[j], cycles=stages[j].cycles / output) for j in indices)
            hidden = {next(iter(s.recipe.outputs)) for s in group[:-1]}
            external = defaultdict(Fraction)
            for s in group:
                for item, quantity in s.recipe.inputs.items():
                    if item not in hidden:
                        external[item] += s.cycles * quantity
                if s.spray and s.spray.needs_supply(s.recipe):
                    external[s.spray.item] += s.spray_rate
            yield indices, output, Plan(group, dict(external), {}, tuple(s.recipe.id for s in group))


class _Transfer(NamedTuple):
    source: int | None  # physical machine indices; None is an external belt
    sink: int | None
    item: int
    load: Fraction

    @property
    def owner(self):
        return self.source if self.source is not None else self.sink


class _Network(NamedTuple):
    stages: tuple[Stage, ...]
    counts: tuple[int, ...]
    owners: tuple[int, ...]  # physical machine -> stage
    links: list[_Transfer]
    lanes: list[_Transfer]
    spray: Spray | None  # common tier/source, not necessarily a common stage mode
    coated: tuple[int, ...]  # indices into lanes
    demand: list[int]
    supply: list[int]
    reuse: bool  # main station also feeds the spray bus

    @property
    def output_coaters(self) -> int:
        return sum(self.lanes[i].sink is None for i in self.coated)


def _network(unit, counts, station, spray):
    """Distribute cycles equally. Each consumer draws an equal share from
    each physical producer; each of these edges needs its own real sorter.
    """
    owners = tuple(i for i, count in enumerate(counts) for _ in range(count))
    machines = tuple(unit.stages[i] for i in owners)
    links, lanes = [], []
    for b, stage in enumerate(machines):
        cycles = stage.cycles / counts[owners[b]]
        for item, quantity in stage.recipe.inputs.items():
            suppliers = [a for a, s in enumerate(machines) if item in s.recipe.outputs]
            if suppliers:
                if any(not _direct(machines[a], stage, item) for a in suppliers):
                    return None
                for a in suppliers:
                    links.append(_Transfer(a, b, item, cycles * quantity / len(suppliers)))
            else:
                lanes.append(_Transfer(None, b, item, cycles * quantity))
        if owners[b] == len(counts) - 1:
            item, quantity = next(iter(stage.outputs.items()))
            lanes.append(_Transfer(b, None, item, cycles * quantity))
    if len(lanes) > (3 if spray else MAX_LANES):
        return None
    coated = tuple(i for i, t in enumerate(lanes) if _coats(machines[t.owner], t.item))
    demand = list(dict.fromkeys(t.item for t in lanes if t.source is None))
    supply = list(dict.fromkeys(t.item for t in lanes if t.sink is None))
    if station != "none" and len(demand) + len(supply) > STATION_SLOTS[station]:
        return None
    reuse = (spray is not None and spray.delivery == station and spray.item not in supply
             and len(set(demand) | {spray.item}) + len(supply) <= STATION_SLOTS[station])
    if reuse and spray.item not in demand:
        demand.append(spray.item)
    return _Network(unit.stages, counts, owners, links, lanes, spray, coated, demand, supply, reuse)


def _transport(transfer, belt, sorter, station, upgrades):
    """Final products/min supported by a particular physical arm and its belt."""
    # Centre distances four (direct) and two (belt) give invariant reaches
    # two and one. A slot-to-slot transfer has no station stack multiplier.
    if transfer.source is not None and transfer.sink is not None:
        rate = upgrades.direct_rate(sorter, 2)
    else:
        demand = transfer.source is None
        rate = min(upgrades.sorter_rate(sorter, 1, station, demand),
                   upgrades.belt_rate(belt, sorter, station, demand))
    return 60 * rate / transfer.load


def _equipment(net, equipment, belt, station, upgrades, feed, objective):
    """Exact tier frontier for this topology. Capacity is the minimum of
    independent bounds. At each attainable rate choose the cheapest eligible
    pair per stage, without multiplying whole lists of tier combinations.
    """
    groups = []
    for i, (stage, count) in enumerate(zip(net.stages, net.counts)):
        arms = [t for t in (*net.links, *net.lanes) if net.owners[t.owner] == i]
        limits = [(s, min(_transport(t, belt, s, station, upgrades) for t in arms))
                  for s in equipment["sorter"]]
        if objective != "power":
            limits = [max(limits, key=lambda pair: (pair[1], pair[0].speed))]
        speed = stage.spray.speed_factor if stage.spray else 1
        power = stage.spray.power_factor if stage.spray else 1
        pairs = []
        for machine in equipment[stage.recipe.kind]:
            cycles = 60 * count * machine.speed * speed / stage.recipe.seconds
            for sorter, cap in limits:
                rate = min(cap, cycles / stage.cycles)
                if feed:
                    rate = min(rate, feed.cap)
                cost = count * machine.kw * power + len(arms) * sorter.kw
                # Only the terminal stage unloads onto output belts. Its
                # sorter tier also sets the peak draw of each return coater.
                if i == len(net.stages) - 1 and net.output_coaters:
                    stack = upgrades.lane_stack(sorter, station, False)
                    cost += net.output_coaters * AUX_MACHINES[2313].kw * (stack - 1)
                pairs.append((rate, cost, Part(machine, count, sorter)))
        groups.append(pairs)
    maximum = min(max(rate for rate, _, _ in group) for group in groups)
    rates = {maximum}
    if objective == "power":
        rates.update(rate for group in groups for rate, _, _ in group if rate < maximum)
    seen = set()
    for target in sorted(rates, reverse=True):
        parts = tuple(min((p for p in group if p[0] >= target), key=lambda p: p[1])[2]
                      for group in groups)
        if parts not in seen:
            seen.add(parts)
            yield target, parts


def _endpoint(building, other):
    if not building.recipe:
        return building.x, building.y, -1
    a, b = (building.x, building.y), (other.x, other.y)
    direction = heading(a, b)
    slot = 1 + 3 * ((direction - building.yaw // 90) % 4)
    metres = 1 if MACHINES[building.item].kind == "smelter" else 1.1
    dx, dy = other.x - building.x, other.y - building.y
    scale = metres / (_GRID * (abs(dx) + abs(dy)))
    return building.x + dx * scale, building.y + dy * scale, slot


def _arm(buildings, source, sink, sorter, item):
    a, b = buildings[source], buildings[sink]
    ax, ay, src = _endpoint(a, b)
    bx, by, dst = _endpoint(b, a)
    yaw = 90 * heading((ax, ay), (bx, by))
    reach = 2 if a.recipe and b.recipe else 1
    buildings.append(Building(sorter.id, sorter.model, ax, ay, 0, yaw, bx, by, 0, yaw,
                              input=source, output=sink, input_from_slot=src, output_to_slot=dst,
                              input_to_slot=1, filter_id=item if a.recipe else 0, params=(reach,)))


def _build(net, shape, belt, station, upgrades, feed, rate, parts):
    stages, owners, links, lanes = net.stages, net.owners, net.links, net.lanes
    buildings = []
    ports = []
    if shape.hub:
        hub = MACHINES[_HUB[station]]
        bindings = {r.port: t.item if t.source is None else 0 for t, r in zip(lanes, shape.routes)}
        if net.reuse:
            bindings[2] = net.spray.item
        params = station_params(station, net.demand, net.supply, bindings,
                                output_stack=upgrades.station_stack)
        buildings.append(Building(hub.id, hub.model, *shape.hub, params=params))
    for tower in shape.towers:
        buildings.append(Building(2201, MACHINES[2201].model, *tower))
    base = len(buildings)
    # The square machines have fourfold symmetry; orient each one's front
    # towards its first downstream neighbour instead of enumerating duplicates.
    exits = {t.source: r.cells[-1] for t, r in zip(lanes, shape.routes) if t.sink is None}
    for t in links:
        exits.setdefault(t.source, shape.machines[t.sink])
    for j, i in enumerate(owners):
        p = shape.machines[j]
        yaw = heading(p, exits[j]) * 90
        buildings.append(layout.facility(stages[i].recipe, parts[i].machine, *p, yaw, stages[i].spray))
    for t in links:
        _arm(buildings, base + t.source, base + t.sink, parts[owners[t.owner]].sorter, t.item)
    left, bottom, right, top = shape.bounds
    if feed:
        route = feed.route
        left, bottom, right, top = route.left, route.bottom, route.right, route.top
        ports.extend(route.ports)
    for lane, (t, r) in enumerate(zip(lanes, shape.routes)):
        i = owners[t.owner]
        incoming = t.source is None
        path = list(mouth(shape.hub, r.port)) if shape.hub else []
        path.extend((x, y, 0) for x, y in r.cells)
        if not incoming:
            path.reverse()
        first, edge = belt_path(buildings, belt, path, t.item, incoming,
                                0 if shape.hub else -1, r.port)
        machine = base + t.owner
        a, b = (len(buildings) - 1, machine) if incoming else (machine, first)
        _arm(buildings, a, b, parts[i].sorter, t.item)
        if lane in net.coated:
            # Returning cargo traverses the strip in reverse, after the last
            # machine discharge. The upper bus stays west of both coaters.
            buildings.append(coater(shape.bus + 1, r.cells[0][1]))
        if not shape.hub:
            side = ("north", "east", "south", "west")[heading(r.cells[1], r.cells[0])]
            action = "input" if incoming else "output"
            port = f"{side} {action} ({edge.x - left},{edge.y - bottom})"
            ports.append(f"{port}: {ITEMS[t.item]} [{t.item}]")
    if feed:
        feed.route.append_to(buildings)
    for b in buildings:
        b.x -= left
        b.y -= bottom
        if b.x2 is not None:
            b.x2 -= left
            b.y2 -= bottom
    counts = Counter(b.item for b in buildings)
    power = sum((MACHINES.get(k) or AUX_MACHINES[k]).kw * v for k, v in counts.items())
    if feed:
        # In a mixed-tier group neither the box arm nor the unloading tier
        # can be inferred from the total bill.
        power += upgrades.spray_power_extra(counts, station, net.spray, sorter=feed.sorter,
                                            output_coaters=net.output_coaters,
                                            output_sorter=parts[-1].sorter)
    for stage, part in zip(stages, parts):
        if stage.spray:
            power += part.machine.kw * part.count * (stage.spray.power_factor - 1)
    row = layout.Row(right - left, top - bottom, rate, dict(counts), buildings, tuple(ports),
                     output_coaters=net.output_coaters)
    return Candidate(row, Fraction(power), parts)


class _Feed(NamedTuple):
    route: Delivery
    sorter: Machine
    cap: Fraction


def _feeds(net, shape, station, belt, sorters, upgrades, objective):
    spray = net.spray
    if not spray:
        return [None]
    ys = [shape.routes[i].cells[0][1] for i in net.coated]
    demand = sum(s.spray_rate for s in net.stages)
    options = []
    for sorter in sorters if spray.delivery == "box" or spray.self_spray else sorters[:1]:
        feed = delivery(spray, belt, sorter, station=station, reuse=net.reuse,
                        stations=(shape.hub[0],) if shape.hub else (),
                        buses=((shape.bus, min(ys), max(ys)),), upgrades=upgrades,
                        towers=shape.towers, width=shape.bounds[2],
                        cargo_top=max(r.cells[0][1] for r in shape.routes))
        options.append(_Feed(feed, sorter, feed.max_rate / demand))
    if objective == "power":
        return options
    return [max(options, key=lambda f: (f.cap, f.sorter.speed))]


def candidates(unit: Plan, equipment: dict[str, list[Machine]], belt: Machine,
               station: str, *, objective: str = "buildings",
               upgrades: Upgrades = Upgrades()) -> Iterable[Candidate]:
    """Materialize small whole-factory alternatives. Unsupported plans yield none."""
    stages = unit.stages
    if not 2 <= len(stages) <= MAX_STAGES or unit.surplus:
        return
    if any(not _supported(s) or not equipment.get(s.recipe.kind) for s in stages):
        return
    sprays = [s.spray for s in stages if s.spray and s.spray.needs_supply(s.recipe)]
    if len({(s.tier, s.delivery, s.self_spray) for s in sprays}) > 1:
        return
    spray = sprays[0] if sprays else None
    for counts in product((1, 2), repeat=len(stages)):
        if sum(counts) > MAX_MACHINES:
            continue
        net = _network(unit, counts, station, spray)
        if net is None:
            continue
        adjacency = tuple((t.source, t.sink) for t in net.links)
        docks = tuple(t.owner for t in net.lanes)
        for shape in shapes(len(net.owners), adjacency, docks, station, net.coated):
            for feed in _feeds(net, shape, station, belt, equipment["sorter"], upgrades, objective):
                for rate, parts in _equipment(net, equipment, belt, station, upgrades, feed, objective):
                    yield _build(net, shape, belt, station, upgrades, feed, rate, parts)
