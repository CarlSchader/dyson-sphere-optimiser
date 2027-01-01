"""Route a multi-recipe stamp independently of its external logistics.

Size production rows with physical belt ends. Connect the intermediate
cargo first, then attach real logistics stations to the remaining cargo
and spray ends, or keep those ends open. In particular no station slot or
station stacking upgrade is needed to move an internally belted item.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from math import ceil
from typing import NamedTuple

from . import belt_routes as routes, cargo_bus, intermediates, layout, warpers
from .allocation import Choice, SprayFeeds, Tile
from .catalog import AUX_MACHINES, ITEMS, MACHINES, STATION_SLOTS
from .codec import Building
from .delivery import spray_port
from .search import SearchInfo
from .shared import Candidate
from .shared_routes import mouth
from .stations import station_params
from .wiring import belt_path

_HUBS = {'ils': 2104, 'pls': 2103}


class _Lane(NamedTuple):
    port: routes.Port
    item: int
    demand: bool
    spray: bool = False


def _bare(m, items, upgrades):
    """Read exposed cargo endpoints by signal and direction, not proximity."""
    row = m.row
    stage = m.stage
    terminals, external, inlets = [], [], []
    for j, b in enumerate(row.buildings):
        if b.item != m.belt.id or not b.params:
            continue
        item = b.params[0]
        if spray_port(b.x, b.y, item) in row.ports:
            inlets.append(j)
            continue
        incoming = item in stage.inputs
        role = 'input' if incoming else 'output'
        direction = (round(b.yaw / 90) + 2 * incoming) % 4
        side = ('north', 'east', 'south', 'west')[direction]
        if f'{side} {role} ({b.x},{b.y}): {ITEMS[item]} [{item}]' not in row.ports:
            continue
        if item not in items:
            external.append((j, incoming))
            continue
        stack = upgrades.lane_stack(m.sorter, 'none', incoming)
        if not incoming and m.fractionation:
            stack = m.fractionation.output_stack
        elif not incoming and stage.recipe.kind == 'exchanger':
            stack = 1
        painted = bool(stage.spray and stage.spray.coats(stage.recipe, item, demand=incoming))
        terminals.append(intermediates._Terminal(item, incoming, routes.Dock(j, direction), stack, painted))
    if len(inlets) + len(external) + len(terminals) != len(row.ports):
        raise ValueError('unrecognized external cargo end')
    reversible = tuple(i for i, t in enumerate(terminals) if t.demand and not t.painted
                       and m.design == 'row' and len(stage.inputs) < 6)
    return routes.Node(replace(row, ports=()), tuple(t.dock for t in terminals), reversible,
                       tuple(inlets), tuple(external)), terminals, 0


def _boundary(m, item, top_up, upgrades, stack, *, station):
    """Short feed or overflow for the external side of a priority junction."""
    bs = []
    # Both ends of this U face the channel, in different columns.
    path = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (1, 2, 0), (0, 2, 0)]
    belt_path(bs, m.belt, path if top_up else path[::-1], item, top_up)
    idx, end = (4, 0) if top_up else (0, 4)
    node = routes.Node(layout.Row(2, 3, 0, {m.belt.id: 5}, bs, ()), (routes.Dock(idx, 3),),
                       external=((end, top_up),))
    if top_up:
        stack = upgrades.lane_stack(m.sorter, station, True)
    return node, stack, 60 * m.belt.speed * stack, 0


def _bank(nodes, edges, station, lanes, layouts, pattern, box_fallback):
    """One physical port per belt, one storage slot per distinct item."""
    needs = list(dict.fromkeys(l.item for l in lanes if l.demand))
    supplies = list(dict.fromkeys(l.item for l in lanes if not l.demand))
    slots = STATION_SLOTS[station]
    policy = layouts.warpers if station == 'ils' else 'none'
    tank = policy in ('box', 'belt')
    if policy == 'auto' and 1210 not in needs + supplies and len(needs + supplies) == slots:
        policy = 'box' if box_fallback else 'belt'
        tank = True
    if policy in ('auto', 'ils') and 1210 not in needs + supplies:
        needs.append(1210)
    # Spread connections around the four faces, or keep consecutive lanes
    # from the same bank on neighboring ports. Reserve the south tank bay.
    spokes = ((10, 1, 4, 11, 0, 3, 9, 2, 5),
              (9, 11, 0, 2, 3, 5, 10, 1, 4),
              (9, 10, 11, 0, 1, 2, 3, 4, 5))[pattern] + (8, 6, 7)
    ports = [p for p in spokes if not tank or p != 7][:len(lanes)]
    if len(ports) != len(lanes):
        raise ValueError('not enough free station ports for cargo and services')
    bindings = {p: l.item if l.demand else 0 for p, l in zip(ports, lanes)}
    settings = station_params(station, needs, supplies, bindings, output_stack=layouts.upgrades.station_stack)
    machine = MACHINES[_HUBS[station]]
    bs = [Building(machine.id, machine.model, 0, 0, params=settings), Building(2201, MACHINES[2201].model, 3, -3)]
    docks = []
    for j, (port, lane) in enumerate(zip(ports, lanes)):
        path = [*mouth((0, 0), port), (*warpers._cell((0, 0), port, 4), 0)]
        first, _ = belt_path(bs, layouts.belt, path if lane.demand else path[::-1], lane.item, lane.demand, 0, port)
        docks.append(routes.Dock(first + 2 if lane.demand else first, -(port // 3) % 4))
        endpoint = len(nodes), j
        src, dst = (endpoint, lane.port) if lane.demand else (lane.port, endpoint)
        edges.append(routes.Edge(src, dst, lane.item))
    tanks = ()
    if tank:
        if policy == 'belt':
            tanks = (len(bs),)
        sorter = min(layouts.equipment['sorter'], key=lambda m: m.kw)
        warpers.plan(layouts.belt, sorter, port=7, kind=policy).append_to(bs)
    counts = dict(Counter(b.item for b in bs))
    nodes.append(routes.Node(layout.Row(12, 12, 0, counts, bs, ()), tuple(docks), tanks=tanks))
    return sum((MACHINES.get(i) or AUX_MACHINES[i]).kw * n for i, n in counts.items())


def _attach(nodes, edges, layouts, spray_source, pattern, box_fallback):
    """Group real external connections into compatible stations."""
    by_kind = {}
    for i, node in enumerate(nodes):
        docks = list(node.docks)
        manual, inlets = [], []
        for j, incoming, service in [*((idx, d, False) for idx, d in node.external),
                                      *((idx, True, True) for idx in node.inlets)]:
            b = node.row.buildings[j]
            source = spray_source if service else layouts.station
            if source not in _HUBS:
                if service:
                    inlets.append(j)
                else:
                    manual.append((j, incoming))
                continue
            by_kind.setdefault(source, []).append(_Lane((i, len(docks)), b.params[0], incoming, service))
            docks.append(routes.Dock(j, (round(b.yaw / 90) + 2 * incoming) % 4))
        nodes[i] = node._replace(docks=tuple(docks), inlets=tuple(inlets), external=tuple(manual))

    if layouts.warpers not in ('none', 'auto') and 'ils' not in by_kind:
        raise ValueError('explicit warper delivery requires an ILS')
    power = 0
    groups_by_hub = []
    # Keep the production station first even when the first stage only
    # exposes a spray end (its ingredients may themselves be made here).
    for kind in sorted(by_kind, key=lambda s: s != layouts.station):
        lanes = by_kind[kind]
        slots = STATION_SLOTS[kind]
        policy = layouts.warpers if kind == 'ils' else 'none'
        banks = []
        # Group identical cargo first. A slot can feed several belts, but a
        # tank inlet takes a physical port and regular warpers take storage.
        for lane in sorted(lanes, key=lambda l: (l.item != 1210, l.item)):
            for group in banks:
                items = {l.item: l.demand for l in group}
                if lane.item in items and items[lane.item] != lane.demand:
                    continue
                items[lane.item] = lane.demand
                reserve = policy == 'ils' and 1210 not in items
                tank = policy in ('box', 'belt') or (policy == 'auto' and len(items) == slots and 1210 not in items)
                if len(group) < 12 - tank and len(items) + reserve <= slots:
                    group.append(lane)
                    break
            else:
                banks.append([lane])
        for group in banks:
            power += _bank(nodes, edges, kind, group, layouts, pattern, box_fallback)
            groups_by_hub.append(group)
    return power, groups_by_hub


def _connections(rows, links, layouts, source):
    # Fixed targets keep the usual manual inlet on a full ILS. Throughput
    # search may spend extra buildings to automate it with a requester.
    compare = layouts.auto_warpers and {86, 122} <= layouts.research.recipes
    for pattern in range(3 if layouts.station in _HUBS or source in _HUBS else 1):
        for box_fallback in (False, True):
            nodes, edges = list(rows), list(links)
            try:
                power, groups = _attach(nodes, edges, layouts, source, pattern, box_fallback)
            except ValueError as exc:
                layouts.info.reject(exc)
                break
            if layouts.max_stations and len(groups) > layouts.max_stations:
                layouts.info.reject(ValueError(f'connected stamp needs {len(groups)} stations; '
                                               f'limit is {layouts.max_stations}'))
                return  # changing port assignments cannot remove a hub
            if (layouts.station in _HUBS and not groups) or len(nodes) > intermediates._MAX_NODES:
                return
            yield nodes, edges, power, groups
            if not compare or not any(node.tanks for node in nodes):
                break


def _templates(unit, layouts, source, cache):
    """Size straight, independent rows with no phantom production stations.

    An unstationed feed is priced conservatively at one high. When a real
    station replaces it, the extra coater draw is charged separately below.
    """
    from .optimizer import _delivered

    supply = 'belt' if source in _HUBS else source
    local = replace(unit, stages=tuple(_delivered(s, supply) for s in unit.stages))
    base = replace(layouts, station='none', max_stations=None,
                   auto_sources=False, auto_warpers=False, warpers='none', latitude=None,
                   sector=None, cache=cache, info=SearchInfo('rows', 1))
    groups = base.groups(local, None)
    if len(groups) != len(local.stages):
        raise ValueError('not all stages support a routable cargo row')
    return local, base, groups


def _limits(groups, target):
    """Probe full target stamps first; smaller ones may repeat or fit a budget."""
    upper = min(max(t.capacity for t in family.tiles) / demand for _, demand, family in groups)
    if target is not None:
        upper = target / ceil(target / upper)
    smallest = min(min(t.capacity for t in family.tiles) / demand for _, demand, family in groups)
    return tuple(dict.fromkeys((upper, upper / 2, upper / 4, upper / 8, min(upper, smallest))))


def _priced_rows(product, unit, base, groups, target):
    from .optimizer import _build

    choice = Choice()
    for _, demand, family in groups:
        per = target * demand
        choice += min(t.run(per, base.objective) for t in family.tiles if t.capacity >= per)
    return _build(product, target, choice, unit, base, ())[1]


def _site(modules, layouts, mode, source, pools):
    made = {i for m in modules for i in m.stage.outputs}
    consumed = {i for m in modules for i in m.stage.inputs}
    internal = dict.fromkeys(sorted(made & consumed))
    linked = internal if mode != 'box' else {}

    def boundary(*args):
        return _boundary(*args, station=layouts.station)

    nodes, edges, parts, power, capacity = intermediates.network(
        modules, linked, 1, layouts.research, strip=_bare, endpoint=boundary)
    u = layouts.upgrades
    target = modules[-1].stage.cycles * modules[-1].stage.outputs[modules[-1].icon]
    if mode == 'box':
        for item in internal:
            made_rate = sum(m.stage.cycles * m.stage.outputs.get(item, 0) for m in modules)
            used_rate = sum(m.stage.cycles * m.stage.inputs.get(item, 0) for m in modules)
            if made_rate == used_rate:
                continue
            # A mixed pool needs a real depot at the external interface as
            # well: inject imported stock or export the net surplus by bot.
            top_up = made_rate < used_rate
            owner = next(m for m in modules if item in m.stage.inputs)
            box, _, limit, draw = intermediates._boundary(
                owner, item, not top_up, u, 1, allow_splitter=87 in layouts.research.recipes)
            end = box.docks[0].index
            box.row.buildings[end].params = (item, 0)
            nodes.append(box._replace(docks=(), external=((end, top_up),)))
            power += draw
            capacity = min(capacity, target * limit / abs(made_rate - used_rate))
    grouped = {item: [] for item in pools}
    for i, (m, node) in enumerate(zip(modules, nodes)):
        spray = m.stage.spray
        if source in _HUBS and spray and spray.self_spray and node.inlets:
            power += 90 * (u.station_stack - 1)
        external, docks = [], list(node.docks)
        for j, incoming in node.external:
            b = node.row.buildings[j]
            item = b.params[0]
            height = u.lane_stack(m.sorter, layouts.station, True)
            if incoming and item in pools:
                grouped[item].append(((i, len(docks)), m))
                docks.append(routes.Dock(j, (round(b.yaw / 90) + 2) % 4))
                height = u.lane_stack(m.sorter, 'none' if pools[item] else 'box', True)
            elif item in internal:
                # Only the transfer is bot-fed. The raw inputs and the final
                # collection belt remain on the selected external logistics.
                stack = u.lane_stack(m.sorter, 'none', False)
                box, height, limit, draw = intermediates._boundary(
                    m, item, incoming, u, stack, allow_splitter=87 in layouts.research.recipes)
                load = m.stage.cycles * (m.stage.inputs if incoming else m.stage.outputs)[item]
                capacity = min(capacity, target * limit / load)
                power += draw
                contact, depot = (i, len(docks)), (len(nodes), 0)
                docks.append(routes.Dock(j, (round(b.yaw / 90) + 2 * incoming) % 4))
                nodes.append(box)
                edges.append(routes.Edge(depot, contact, item) if incoming else routes.Edge(contact, depot, item))
            else:
                external.append((j, incoming))
            if incoming and spray and spray.coats(m.stage.recipe, item, demand=True):
                power += 90 * (height - 1)
        nodes[i] = node._replace(docks=tuple(docks), external=tuple(external))
    for item, sinks in grouped.items():
        power += intermediates.shared_request(nodes, edges, item, [p for p, _ in sinks], sinks[0][1], pools[item])
    return nodes, edges, tuple(linked), parts, power, capacity


def _placements(nodes, edges, layouts):
    # Short closed chains often have a much smaller ground route. Keep the
    # search bounded; dense graphs use the crossing-capable channel router.
    if (len(nodes) <= 5 and len(edges) <= 5
            and not any(n.external or n.inlets or n.tanks for n in nodes)):
        yield from routes.routes(nodes, edges, layouts.belt, layouts.objective, layouts.balanced,
                                 layouts.latitude, attempts_limit=2)
    yield from cargo_bus.rows(nodes, edges, layouts.belt, layouts.objective, layouts.latitude,
                              balanced=layouts.balanced)


def _sites(product, unit, layouts, mode, source, target, cache):
    """Try compatible multi-port requesters as well as independent boxes."""
    try:
        local, base, groups = _templates(unit, layouts, source, cache)
    except ValueError as exc:
        layouts.info.reject(exc)
        return
    seen = set()
    for demand in _limits(groups, target):
        modules = _priced_rows(product, local, base, groups, demand)
        key = tuple((m.machine.id, m.sorter.id, m.count, m.lab_layers, m.fractionation) for m in modules)
        if key in seen:
            continue
        shared = intermediates.common_requests(modules, 1, layouts.research, internal=True) if mode == 'box' else {}
        for pools in (shared, {}) if shared else ({},):
            try:
                site = _site(modules, layouts, mode, source, pools)
            except ValueError as exc:
                layouts.info.reject(exc)
                continue
            seen.add(key)
            yield modules, site


def candidates(product, unit, layouts, mode, source, target, cache):
    """Materialize verified whole-chain tiles. Price the actual final records."""
    for modules, site in _sites(product, unit, layouts, mode, source, target, cache):
        rows, links, items, parts, power, capacity = site
        for nodes, edges, hub_power, groups_by_hub in _connections(rows, links, layouts, source):
            kw = power + hub_power
            hubs = len(groups_by_hub)
            for row, original in _placements(nodes, edges, layouts):
                size = len(row.buildings)
                if layouts.limit is not None and size > layouts.limit:
                    layouts.info.reject(ValueError('connected stamp exceeds the Mass Construction limit'))
                    break
                if layouts.building_budget is not None and size > layouts.building_budget:
                    layouts.info.reject(ValueError('connected stamp exceeds the building budget'))
                    break
                raw = original or row
                raw.capacity = capacity
                last = modules[-1]
                candidate = Candidate(raw, kw, parts, items)
                sources = SprayFeeds()
                if layouts.auto_sources and source:
                    services = sum(bool(m.stage.spray_rate) for m in modules)
                    if source in _HUBS:
                        reused = sum(any(l.spray for l in lanes) and any(not l.spray for l in lanes)
                                     for lanes in groups_by_hub)
                        sources = SprayFeeds(reused=reused, dedicated=sum(any(l.spray for l in lanes)
                                                      for lanes in groups_by_hub) - reused)
                    elif source == 'belt':
                        sources = SprayFeeds(exposed=services)
                    else:
                        sources = SprayFeeds(boxes=services)
                open_warps = None
                if layouts.auto_warpers:
                    open_warps = sum(p.startswith('warper belt input') for p in row.ports)
                yield Tile(last.machine, last.sorter, last.count, capacity, size, row.width * row.height, kw,
                           tuple(m.stage.recipe.id for m in modules), shared=candidate, fitted=raw,
                           stations=hubs, delivery=source, width=row.width, height=row.height,
                           auto_feeds=sources, open_warpers=open_warps,
                           depots=row.counts.get(2101, 0) if mode == 'box' else 0)
                break


def select(options, incumbent, requested, layouts):
    """Try belting the winning graph, or recover a station-capped graph.

    Throughput is a hard primary objective. Never replace a working factory
    with a lower rate just to avoid an intermediate logistics trip.
    """
    mode = layouts.intermediates
    if mode == 'auto' and incumbent is not None:
        _, _, choice, graph, _ = incumbent
        if len(choice.runs) == 1 and choice.runs[0][0].shared is not None:
            return None  # already one local, direct-sorter factory
        options = [(u, cap) for u, cap in options if u is graph]
    best = None
    cache = {}  # open row families can be shared across graph and spray choices
    for unit, cap in options:
        product = layouts.product
        found = False
        source = next((s.spray.delivery for s in unit.stages if s.spray_rate), None)
        sources = [source]
        if source in _HUBS and layouts.auto_sources:
            if {86, 122} <= layouts.research.recipes:
                sources.append('box')
            if layouts.max_stations is not None:
                sources.append('belt')
        if mode == 'box' and not {86, 122} <= layouts.research.recipes:
            raise ValueError('box intermediates require Depot Mk.I and Logistics Distributor research')
        target = requested if requested is not None else cap
        for delivery in sources:
            if layouts.warpers not in ('none', 'auto') and 'ils' not in (delivery, layouts.station):
                layouts.info.reject(ValueError('explicit warper delivery requires an ILS'))
                continue
            for tile in candidates(product, unit, layouts, mode, delivery, target, cache):
                layouts.info.routed += 1
                limits = []
                if target is not None:
                    limits.append(target)
                if layouts.max_stations is not None:
                    if not tile.stations:
                        continue
                    limits.append(tile.capacity * (layouts.max_stations // tile.stations))
                if layouts.building_budget is not None:
                    limits.append(tile.capacity * (layouts.building_budget // tile.buildings))
                if not limits:
                    raise ValueError('throughput is unbounded: supply a capped input or add --budget')
                rate = min(limits)
                if not rate or requested is not None and rate < requested:
                    continue
                found = True
                if incumbent is not None and rate < incumbent[1]:
                    continue
                choice = tile.run(rate, layouts.objective, station_cap=layouts.max_stations is not None)
                if mode == 'auto' and incumbent is not None and rate == incumbent[1]:
                    previous = incumbent[2]
                    if (choice.open_inlets, choice.feeds) > (previous.open_inlets, previous.feeds):
                        continue  # don't turn an automatic service into a manual hookup on a tie
                key = -rate, choice
                if best is None or key < best[0]:
                    best = key, rate, choice, unit, ()
            if found and requested is not None:
                break  # prefer the selected station over auxiliary delivery at fixed rates
        if found and not (mode == 'auto' and incumbent is not None):
            layouts.info.feasible += 1
    return best
