"""Turn balanced internal box handoffs into physical, rate-checked cargo networks."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from fractions import Fraction
from math import ceil, gcd
from typing import TYPE_CHECKING, NamedTuple

from . import belt_routes as routes, layout
from .catalog import AUX_MACHINES, ITEMS, MACHINES
from .codec import Building
from .allocation import Factory
from .delivery import depot_distributor, spray_port, transfer
from .shared import Part

if TYPE_CHECKING:
    from .optimizer import Module, Result
    from .upgrades import Upgrades

_DIRECTIONS = ((0, 2), (2, 0), (0, -2), (-2, 0))
_MAX_NODES = 48  # cap each independent routing search, not the number of stages in a plan


class _Terminal(NamedTuple):
    item: int
    demand: bool
    dock: routes.Dock
    stack: int
    painted: bool


def _strip(module: Module, items, upgrades: Upgrades):
    """Remove only the endpoint equipment. The complete coated run survives."""
    row = module.original_row or module.row
    stage, belt = module.stage, module.belt.id
    bs = row.buildings
    inlets = [i for i, b in enumerate(bs) if b.item == belt and b.params
              and spray_port(b.x, b.y, b.params[0]) in row.ports]
    if len(inlets) != len(row.ports):
        raise ValueError('unrecognized service belt')
    removed = set()
    terminals = []
    previous = {b.output: i for i, b in enumerate(bs) if b.item == belt}
    for i, dist in enumerate(bs):
        item = dist.filter_id
        if dist.item != 2107 or item not in items:
            continue
        demand = dist.params[1] == 2
        if item not in (stage.inputs if demand else stage.outputs):
            continue
        depot = dist.input
        box = bs[depot]
        if box.item != 2101:
            raise ValueError('missing depot under distributor')
        discard = {i, depot}
        if box.input >= 0 and bs[box.input].item == 2020:
            # A splitter has two rigid socket nodes. Keep the first regular
            # grid node, not either fitting, when detaching it from the box.
            splitter = box.input
            ends = [j for j, b in enumerate(bs) if b.item == belt and
                    (b.input if demand else b.output) == splitter]
            if len(ends) != 1:
                raise ValueError('ambiguous depot splitter connection')
            first = ends[0]
            second = bs[first].output if demand else previous[first]
            anchor = bs[second].output if demand else previous[second]
            discard.update((splitter, first, second))
        else:
            arms = [j for j, b in enumerate(bs) if b.item == module.sorter.id and
                    (b.input if demand else b.output) == depot]
            if len(arms) != 1:
                raise ValueError('ambiguous depot arm')
            arm = bs[arms[0]]
            anchor = arm.output if demand else arm.input
            discard.add(arms[0])
        if anchor < 0 or bs[anchor].item != belt:
            raise ValueError('missing cargo belt at depot')
        # A canister requester is a service, not a production input even
        # if this very stage consumes the same item as an ingredient.
        if demand and stage.spray and item == stage.spray.item:
            j = anchor
            while j >= 0 and bs[j].item == belt and bs[j].z < .1:
                j = bs[j].output
            if j >= 0 and bs[j].item == belt and bs[j].z >= .1:
                continue
        b = bs[anchor]
        delta = box.x - b.x, box.y - b.y
        if delta not in _DIRECTIONS:
            raise ValueError('unsupported cargo belt approach')
        direction = _DIRECTIONS.index(delta)
        stack = upgrades.lane_stack(module.sorter, 'box', demand)
        if not demand:
            if module.fractionation:
                stack = module.fractionation.output_stack
            elif stage.recipe.kind == 'exchanger':
                stack = 1
        painted = bool(stage.spray and stage.spray.coats(stage.recipe, item, demand=demand))
        terminals.append(_Terminal(item, demand, routes.Dock(anchor, direction), stack, painted))
        removed.update(discard)

    expected = (stage.inputs.keys() | stage.outputs.keys()) & items.keys()
    if {t.item for t in terminals} != expected:
        raise ValueError('unmatched internal cargo endpoint')
    remap = {old: new for new, old in enumerate(i for i in range(len(bs)) if i not in removed)}
    anchors = {t.dock.index: t.item for t in terminals}
    keep = []
    for old in remap:
        b = bs[old]
        if old not in anchors and (b.input in removed or b.output in removed):
            raise ValueError('depot also serves a retained connection')
        copy = replace(b, input=remap.get(b.input, -1), output=remap.get(b.output, -1))
        if old in anchors:
            copy.params = (anchors[old], 0)
            if b.input in removed:
                copy.input_from_slot = 0
        keep.append(copy)
    docks = tuple(t.dock._replace(index=remap[t.dock.index]) for t in terminals)
    reversible = tuple(j for j, t in enumerate(terminals) if t.demand and not t.painted
                       and module.design == 'row' and len(stage.inputs) < 6)
    node = routes.Node(replace(row, buildings=keep, counts=dict(Counter(b.item for b in keep))),
                       docks, reversible, tuple(remap[i] for i in inlets))
    saved = sum((MACHINES.get(bs[j].item) or AUX_MACHINES[bs[j].item]).kw for j in removed)
    return node, terminals, saved


def _boundary(m, item, top_up, upgrades, stack, *, allow_splitter=True):
    """One real endpoint for a bot handoff, net import or co-product overflow."""
    sorter = m.sorter
    split = allow_splitter and sorter.id != 2014
    bs = [Building(2201, MACHINES[2201].model, 3, 2)]
    run = range(2, 5) if top_up else range(4, 1, -1)
    lane = layout._Lane(0, -1, (), run, 0, 0, 0, 0, 1, box=(0, 0, 4))
    indices, _ = layout._belt(bs, m.belt, sorter, lane, item, top_up, splitter_boxes=split)
    counts = dict(Counter(b.item for b in bs))
    node = routes.Node(layout.Row(6, 4, 0, counts, bs, ()), (routes.Dock(indices[4], 1),))
    if top_up:
        stack = upgrades.lane_stack(sorter, 'none' if split else 'box', True)
        speed = upgrades.belt_rate(m.belt, sorter, 'none' if split else 'box', True)
    else:
        speed = m.belt.speed * stack
        if not split:
            speed = min(speed, upgrades.sorter_rate(sorter, 1, 'none', True))
    power = sum((MACHINES.get(i) or AUX_MACHINES[i]).kw * n for i, n in counts.items())
    return node, stack, 60 * speed, power


def common_requests(modules, repeat, research, *, internal=False):
    """Compatible ingredient requests in one paste, never canisters or supplies.

    Require the aggregate *installed* demand to fit one source. In particular,
    never pool independent Fractionator makeup ports or the two halves of a
    bank that actually needs more than one belt.
    """
    made = {i for m in modules for i in m.stage.outputs}
    users = defaultdict(list)
    for m in modules:
        for item in m.stage.inputs:
            if (item in made) == internal:
                users[item].append(m)
    u = research.upgrades
    factor = min(m.row.capacity * m.repeat / m.stage.cycles for m in modules)
    shared = {}
    for item, sinks in users.items():
        count = sum(m.repeat // repeat for m in sinks)
        if not 2 <= count <= 4 or any(m.fractionation for m in sinks):
            continue
        owner = sinks[0]
        if any(m.sorter != owner.sorter for m in sinks):
            continue
        if not internal:
            # Only substitute an unambiguous single cargo extraction per row.
            # A separate canister supply may have exactly the same item ID.
            if any(sum(b.item == 2107 and b.params[1] == 2 and b.filter_id == item
                       for b in m.row.buildings) != 1 for m in sinks):
                continue
        split = owner.sorter.id != 2014 and 87 in research.recipes
        mode = 'none' if split else 'box'
        limit = 60 * u.belt_rate(owner.belt, owner.sorter, mode, True)
        demand = sum(m.stage.cycles * m.stage.inputs[item] for m in sinks) / repeat
        if factor * demand <= limit:
            shared[item] = split
    return shared


def shared_request(nodes, edges, item, destinations, owner, split):
    """One filtered requester with separate physical exits for each consumer."""
    if not 2 <= len(destinations) <= 4:
        raise ValueError('a shared depot requires two to four free output ports')
    bs = [Building(2201, MACHINES[2201].model, -3, -2)]
    depot_distributor(bs, 0, 0, item, on_splitter=split)
    docks = []
    for dest, slot in zip(destinations, (1, 3, 0, 2)):
        if split:
            # The router adds both rigid mouth nodes when attaching this edge.
            dock = routes.Dock(1, slot, slot)
        else:
            x, y = _DIRECTIONS[slot]
            dock = routes.Dock(len(bs), slot)
            bs.append(Building(owner.belt.id, owner.belt.model, x, y, yaw=90 * slot,
                               input_to_slot=1, params=(item, 0)))
            transfer(bs, owner.sorter, 1, dock.index, item, 3 * slot + 1)
        edges.append(routes.Edge((len(nodes), len(docks)), dest, item))
        docks.append(dock)
    counts = dict(Counter(b.item for b in bs))
    nodes.append(routes.Node(layout.Row(6, 6, 0, counts, bs, ()), tuple(docks), requester=True))
    return sum((MACHINES.get(i) or AUX_MACHINES[i]).kw * n for i, n in counts.items())


class _Unavailable(ValueError):
    def __init__(self, item, reason):
        self.item = item
        super().__init__(f'{ITEMS[item]} {reason}')


def network(modules: list[Module], items, repeat: int, research, *, strip=_strip, endpoint=_boundary,
            requests=None):
    """Build internal edges independently of the factory's external logistics."""
    upgrades = research.upgrades
    if sum(m.repeat // repeat for m in modules) > _MAX_NODES:
        raise ValueError('too many physical rows for one routing search')
    nodes, edges, parts = [], [], []
    registry = defaultdict(list)
    power = Fraction(0)
    factor = min(m.row.capacity * m.repeat / m.stage.cycles for m in modules)
    detached = items | requests if requests else items
    for m in modules:
        node, terminals, saved = strip(m, detached, upgrades)
        copies = m.repeat // repeat
        power += copies * (m.power_kw - saved)
        parts.append(Part(m.machine, m.count * copies, m.sorter))
        for _ in range(copies):
            for j, t in enumerate(terminals):
                registry[t.item, t.demand].append(((len(nodes), j), t, m))
            nodes.append(node)
    for item, split in (requests or {}).items():
        sinks = registry[item, True]
        power += shared_request(nodes, edges, item, [p for p, _, _ in sinks], sinks[0][2], split)
    belt = modules[0].belt
    for item in items:
        src, dst = registry[item, False], registry[item, True]
        if not src or not dst:
            raise _Unavailable(item, 'has no matched production lanes')
        demand = sum(m.stage.cycles * m.stage.inputs.get(item, 0) for m in modules) / repeat
        made = sum(m.stage.cycles * m.stage.outputs.get(item, 0) for m in modules) / repeat
        if (len(src) + len(dst) > 2 or made != demand) and 87 not in research.recipes:
            raise _Unavailable(item, 'needs Splitter research')
        low = min(t.stack for _, t, _ in src)
        high = max(t.stack for _, t, _ in src)
        boundary = None
        if made != demand:
            owner = dst[0][2] if made < demand else src[0][2]
            node, stack, rate, draw = endpoint(owner, item, made < demand, upgrades, low)
            boundary = len(nodes), 0
            nodes.append(node)
            factor = min(factor, rate / abs(made - demand))
            power += draw
            low, high = min(low, stack), max(high, stack)
        for _, t, m in dst:
            # A link cannot manufacture the piles previously supplied by
            # an extractor. Conservatively derate pickup and lane together.
            if low < t.stack:
                if m.fractionation and m.fractionation.loop == 'opposed' and m.fractionation.loop_stack > 1:
                    raise _Unavailable(item, 'needs stacked makeup for the opposed Fractionators')
                # Even the longest arm may handle the entire flow at one high.
                # Otherwise fall back to proportionally derating the old row.
                slow = 60 * upgrades.sorter_rate(m.sorter, 3, 'none', True)
                required = m.stage.cycles * m.stage.inputs[item] / m.repeat
                factor = min(factor, max(slow / required, m.row.capacity * m.repeat * low / (m.stage.cycles * t.stack)))
            if t.painted:
                power += AUX_MACHINES[2313].kw * (high - t.stack)
        # Even a splitter tree has just one trunk. Limit its *aggregate*
        # throughput, not one full belt per destination.
        factor = min(factor, 60 * belt.speed * low / max(made, demand))
        if factor < 1:
            raise _Unavailable(item, 'exceeds the intermediate belt or pickup rate')
        routes.connect(nodes, edges, item, [p for p, _, _ in src], [p for p, _, _ in dst],
                       boundary, top_up=made < demand)
    if len(nodes) > _MAX_NODES:
        raise ValueError('too many junctions and rows for one routing search')
    terminal = modules[-1]
    capacity = terminal.stage.cycles * terminal.stage.outputs[terminal.icon] * factor / repeat
    return nodes, edges, tuple(parts), power, capacity


def _join(result: Result, indices, items, budget: int | None) -> Module:
    """Normalize repeated banks to one connected stamp; never join across pastes."""
    modules = [result.modules[i] for i in indices]
    repeat = gcd(*(m.repeat for m in modules))
    requests = common_requests(modules, repeat, result.research)
    if not requests:
        return _routed(result, modules, repeat, items, budget, {})
    # Materialize both geometries. Detouring to a common requester can
    # cost more belt or land than it saves; don't trade away the objective.
    try:
        shared = _routed(result, modules, repeat, items, budget, requests)
    except ValueError:
        return _routed(result, modules, repeat, items, budget, {})
    try:
        separate = _routed(result, modules, repeat, items, budget, {})
    except ValueError:
        return shared

    def score(m):
        area = m.row.width * m.row.height
        count = len(m.row.buildings)
        primary = {'footprint': area, 'power': m.power_kw}.get(result.optimize, count)
        return primary, m.row.counts[2101], count, area

    return min((shared, separate), key=score)


def _routed(result, modules, repeat, items, budget, requests):
    nodes, edges, parts, power, capacity = network(modules, items, repeat, result.research, requests=requests)
    terminal = modules[-1]
    balanced = bool(result.compaction and result.compaction[0].preference == 'balanced')
    problem = 'no clear route within the placement bounds'
    for row, original in routes.routes(nodes, edges, terminal.belt, result.optimize, balanced, result.latitude):
        cost = len(row.buildings)
        if result.research.limit is not None and cost > result.research.limit:
            problem = 'connected stamp exceeds the Mass Construction limit'
            continue
        if budget is not None and cost * repeat > budget:
            problem = 'connected stamp exceeds the building budget'
            continue
        row.capacity = capacity
        if original:
            original.capacity = capacity
        return replace(terminal, stages=tuple(m.stage for m in modules), parts=tuple(parts),
                       design='belt', row=row, original_row=original, repeat=repeat, power_kw=power,
                       count=parts[-1].count, belt_items=tuple(items), fractionation=None,
                       lab_layers=(), array_lines=0)
    raise ValueError(problem)


def _groups(owners):
    """Connected components, including fan-out and co-product joins."""
    groups = []
    for item, indices in owners.items():
        group = set(indices)
        rest = []
        for previous in groups:
            if group.isdisjoint(previous):
                rest.append(previous)
            else:
                group.update(previous)
        groups = [*rest, group]
    for group in groups:
        yield sorted(group), {i: ids for i, ids in owners.items() if ids[0] in group}


def _alternatives(result, unit, layouts, budget):
    """Try smaller self-contained copies for saturated or oversized networks.

    Use the same selected graph and spray policy. Re-run physical allocation
    at the per-copy demand, never round a fractional lane or clone an entire
    full-rate line. Only throughput mode may also try lower scheduled rates.
    """
    from .compactness import refine
    from .optimizer import _build

    if len(unit.stages) > _MAX_NODES:
        return
    factory = Factory(unit, layouts.groups(unit, result.rate))
    compact = result.compaction
    seen = set()

    def sizes():
        if budget is not None and result.optimize != 'buildings':
            yield result.rate, 1, 'buildings'  # allow a smaller bill for the same target
        if any(m.repeat > 1 or m.count > 1 for m in result.modules):
            # Use the installed lane counts and paste limit to seed a
            # bounded rescaling search; actual links are checked below.
            minimum = ceil(result.buildings / result.research.limit) if result.research.limit else 1
            peak = max(m.repeat for m in result.modules)
            for copies in dict.fromkeys((max(2, minimum, peak), max(2, minimum), max(3, minimum + 1))):
                yield result.rate, copies, result.optimize
        if budget and result.optimize == 'throughput' and result.intermediates == 'belt':
            # Leave a progressively larger allowance for longer routes.
            for reserve in (5, 15, 30, 50):
                try:
                    rate = factory.max_rate(budget * (100 - reserve) // 100, result.rate)
                except ValueError:
                    break
                if rate < result.rate:
                    yield rate, 1, result.optimize

    for rate, copies, objective in sizes():
        choice = factory.choose(rate / copies, objective, None)
        runs = tuple((t, n * copies) for t, n in choice.runs)
        key = rate, tuple((id(t), n) for t, n in runs)
        if key in seen:
            continue
        seen.add(key)
        choice = replace(choice, runs=runs)
        actual, modules = _build(result.product, rate, choice, unit, layouts, ())
        trial = replace(result, rate=rate, modules=modules, plan=actual)
        if compact:
            trial = refine(trial, choice, None, dense=compact[0].preference == 'dense')
        yield trial


def optimize(result: Result, mode: str, budget: int | None, unit, layouts) -> Result:
    """Prefer local cargo belts; retain complete box handoffs on failure."""
    outputs, inputs = defaultdict(list), defaultdict(list)
    for i, m in enumerate(result.modules):
        for item in m.stage.outputs:
            outputs[item].append(i)
        for item in m.stage.inputs:
            inputs[item].append(i)
    owners = {item: outputs[item] + inputs[item] for item in sorted(outputs.keys() & inputs.keys())}
    if not owners:
        return result
    spare = None if budget is None else budget - result.buildings
    modules = dict(enumerate(result.modules))
    pending = list(_groups(owners))
    while pending:
        indices, group = pending.pop()
        original = sum(len(modules[i].row.buildings) * modules[i].repeat for i in indices)
        try:
            joined = _join(result, indices, group, None if spare is None else original + spare)
        except ValueError as exc:
            if len(indices) == len(result.modules) and len(group) == len(owners):
                for alternative in _alternatives(result, unit, layouts, budget):
                    try:
                        joined = _join(alternative, indices, group, budget)
                    except ValueError:
                        continue
                    return replace(alternative, modules=(joined,))
            if mode == 'belt':
                raise ValueError(f'cannot belt all intermediates: {exc}; try --intermediates auto') from None
            # Remove one whole handoff, never one branch of a material pool.
            # Prefer cutting high fan-out / central edges to split large DAGs.
            middle = sum(indices) / len(indices)
            cut = (exc.item if isinstance(exc, _Unavailable) else
                   max(group, key=lambda i: (len(group[i]), -abs(sum(group[i]) / len(group[i]) - middle))))
            del group[cut]
            pending.extend(_groups(group))
            continue
        if spare is not None:
            spare += original - len(joined.row.buildings) * joined.repeat
        for i in indices[:-1]:
            del modules[i]
        modules[indices[-1]] = joined
    # Compaction statistics describe the selected stages before linking.
    return replace(result, modules=tuple(modules.values()))
