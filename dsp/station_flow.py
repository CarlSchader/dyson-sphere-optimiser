"""Inspect actual station links, independently of the layout search.

A belt *leaving* a station is not a factory output. Only terminal production
sorters delivering the requested item into a station count as product returns.
Rates in the report are scheduled flows, not a simulation of vessel traffic.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING

from .catalog import ITEMS, MACHINES, STATION_SLOTS

if TYPE_CHECKING:
    from .optimizer import Result

_HUBS = {2103: "pls", 2104: "ils"}
_WARPER = 1210


@dataclass(frozen=True)
class Port:
    slot: int
    item: int
    role: str  # ingredient, product, other (intermediate/surplus), spray, warper
    stack: int  # height at the source of this belt
    capacity: Fraction = Fraction(0)  # rated product-return belt items/min


@dataclass(frozen=True)
class Hub:
    module: int  # one-based stamp number in the report
    number: int  # one-based hub number within this stamp
    repeat: int
    kind: str
    ports: tuple[Port, ...]
    storage: tuple[tuple[int, str], ...]
    warpers: str  # none, ils (regular storage), belt, box

    @property
    def unused(self):
        return 12 - len(self.ports)

    @property
    def free_storage(self):
        return STATION_SLOTS[self.kind] - len(self.storage)


@dataclass(frozen=True)
class StationFlow:
    hubs: tuple[Hub, ...]  # one entry per physical hub in each distinct stamp
    returned: Fraction  # requested product/min into stations over ALL repetitions
    belt_equivalents: Fraction

    @property
    def stations(self):
        return sum(h.repeat for h in self.hubs)

    @property
    def ports_used(self):
        return sum(len(h.ports) * h.repeat for h in self.hubs)

    @property
    def product_ports(self):
        return sum(h.repeat for h in self.hubs for p in h.ports if p.role == "product")

    @property
    def capacity(self):
        return sum((p.capacity * h.repeat for h in self.hubs for p in h.ports), Fraction(0))


def _hubs(index, module, product, upgrades):
    bs = module.row.buildings
    hubs = {i: b for i, b in enumerate(bs) if b.item in _HUBS}
    if not hubs:
        return
    belts = {i for i, b in enumerate(bs) if b.item in MACHINES and MACHINES[b.item].kind == "belt"}
    previous = defaultdict(list)
    contacts = defaultdict(list)
    # Each port owns a simple belt chain. Read signals and physical attachments
    # anywhere along that chain, irrespective of building order in the blueprint.
    sources = defaultdict(list)
    pickups = set()
    for i, b in enumerate(bs):
        if i in belts:
            if b.output in belts:
                previous[b.output].append(i)
            if b.input in hubs:
                contacts[b.input].append((b.input_from_slot, i, True))
            if b.output in hubs:
                contacts[b.output].append((b.output_to_slot, i, False))
        elif b.item in MACHINES and MACHINES[b.item].kind == "sorter":
            if b.output in belts:
                sources[b.output].append(b)
            if b.input in belts and bs[b.output].recipe:
                pickups.add(b.input)

    def chain(start, outgoing):
        path = set()
        todo = [start]
        while todo:
            i = todo.pop()
            if i in belts and i not in path:
                path.add(i)
                todo.extend([bs[i].output] if outgoing else previous.get(i, ()))
        return path

    # A machine can inherit a bonus from upstream without any local spray.
    spray_items = {s.spray.item for s in module.stages if s.spray and s.spray.needs_supply(s.recipe)}
    for number, (i, hub) in enumerate(hubs.items(), 1):
        kind = _HUBS[hub.item]
        params = hub.params
        storage = tuple((params[k], "demand" if params[k + 1] == 2 else "supply")
                        for k in range(0, STATION_SLOTS[kind] * 6, 6) if params[k])
        warpers = "ils" if kind == "ils" and any(item == _WARPER for item, _ in storage) else "none"
        ports = []
        for slot, edge, outgoing in sorted(contacts[i]):
            path = chain(edge, outgoing)
            if outgoing:
                item = params[6 * (params[193 + 4 * slot] - 1)]
                # A proliferator can also be a recipe ingredient. Only the
                # separate canister bus has no sorter into a production machine.
                spray = item in spray_items and pickups.isdisjoint(path)
                ports.append(Port(slot, item, "spray" if spray else "ingredient",
                                  params[328] or upgrades.station_stack))
                continue
            arms = [s for j in path for s in sources.get(j, ())]
            producers = [s for s in arms if bs[s.input].recipe]
            item = next((bs[j].params[0] for j in path if bs[j].params), 0)
            # The station stack setting applies in the opposite direction.
            # Here it is the unloading arm that can pile. An exposed warper
            # infeed has no unloading arm and is assumed one-high.
            stack = min((upgrades.lane_stack(MACHINES[s.item], kind, False) for s in arms), default=1)
            capacity = Fraction(0)
            role = "other"
            if producers:
                item = producers[0].filter_id or item
                if (item == product and (item, "supply") in storage and params[192 + 4 * slot] == 2
                        and all(bs[s.input].recipe == module.stage.recipe.id for s in producers)):
                    role = "product"
                    capacity = 60 * stack * min(MACHINES[bs[j].item].speed for j in path)
            elif item == _WARPER and kind == "ils":
                role = "warper"
                warpers = "box" if any(bs[s.input].item == 2101 for s in arms) else "belt"
            ports.append(Port(slot, item, role, stack, capacity))
        yield Hub(index, number, module.repeat, kind, tuple(ports), storage, warpers)


def summarize(result: Result) -> StationFlow:
    """Count repetitions arithmetically; never expand a large repeated factory."""
    hubs = []
    returned = equivalents = Fraction(0)
    for index, module in enumerate(result.modules, 1):
        stamp = tuple(_hubs(index, module, result.product, result.research.upgrades))
        hubs.extend(stamp)
        ratings = [p.capacity for hub in stamp for p in hub.ports if p.role == "product"]
        if ratings:
            # Stage rates already include all repetitions. A stamp has a
            # uniform terminal belt/sorter tier even with parallel lines.
            quantity = module.stage.outputs[result.product]
            gross = module.stage.cycles * quantity
            # Row/array capacity is in cycles; a shared stamp already reports
            # terminal items/min. Check both production and return ceilings.
            produced = module.row.capacity * (1 if module.parts else quantity)
            rated = sum(ratings)
            actual = min(result.rate - returned, gross, min(produced, rated) * module.repeat)
            returned += actual
            equivalents += actual * len(ratings) / rated
    return StationFlow(tuple(hubs), returned, equivalents)


def _belts(hub):
    grouped = Counter((p.role, p.item, p.stack) for p in hub.ports)
    labels = {"ingredient": "feed", "spray": "spray feed", "warper": "tank feed",
              "product": "return", "other": "other return"}
    return ", ".join(f"{n}× {ITEMS[item]} {labels[role]} (stack {stack})"
                     for (role, item, stack), n in sorted(grouped.items()))


def lines(result: Result) -> list[str]:
    """Summarize all hubs and distinguish installed belt rating from actual flow."""
    flow = summarize(result)
    if not flow.hubs:
        return []
    cap = f"/{result.max_stations}" if result.max_stations is not None else ""
    ils = sum(h.repeat for h in flow.hubs if h.kind == "ils")
    text = [f"Stations: {flow.stations}{cap} ({ils} ILS, {flow.stations - ils} PLS; including repeats)",
            f"{ITEMS[result.product]} returned to stations: {flow.returned}/min; "
            f"product return belts: {flow.product_ports}, rated {flow.capacity}/min total; "
            f"{flow.belt_equivalents} full-belt equivalents."]
    for hub in flow.hubs:
        counts = Counter(p.role for p in hub.ports)
        note = ""
        if hub.kind == "ils" and result.warpers != "none":
            note = "; warpers via " + {"ils": "regular storage", "belt": "external belt",
                                       "box": "distributor + box", "none": "no feed"}[hub.warpers]
        text.append(f"  Stamp {hub.module} (x{hub.repeat}), {hub.kind.upper()} {hub.number}: "
                    f"{len(hub.ports)}/12 ports used (ingredient feeds: {counts['ingredient']}, "
                    f"product returns: {counts['product']}, other returns: {counts['other']}, "
                    f"spray: {counts['spray']}, warper: {counts['warper']}, unused: {hub.unused}); "
                    f"storage {len(hub.storage)}/{STATION_SLOTS[hub.kind]} ({hub.free_storage} free){note}.")
        text.append(f"    Belts: {_belts(hub)}.")
    text.append("Returns are gross station inputs, not simulated drone or vessel throughput.")
    if ils and result.warpers != "none":
        text.append("Dedicated warper tanks require Logistics Carrier Engine Lv.4; "
                    "supply warpers for actual traffic.")
    return text
