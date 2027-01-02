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
_SPLITTER = 2020


@dataclass(frozen=True)
class Port:
    slot: int
    item: int
    role: str  # ingredient, product, other (intermediate/surplus), spray, warper, startup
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
    delivered: Fraction = Fraction(0)  # consumed sails/min or matrices/min per color
    feed_ports: int = 0  # active belts for consumption-only stages, including repeats
    feed_capacity: Fraction = Fraction(0)  # summed feed belt rating in items/min
    feed_equivalents: Fraction = Fraction(0)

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
    def startup_ports(self):
        """Temporary outlets sharing a production supply slot, including repeats."""
        return sum(h.repeat for h in self.hubs for p in h.ports if p.role == "startup")

    @property
    def capacity(self):
        return sum((p.capacity * h.repeat for h in self.hubs for p in h.ports), Fraction(0))


def _overflows(bs, inputs, outputs, chain, sources, pickups):
    """Map each true overflow outlet to its gross machine-discharge belt.

    Check that the *other*, priority branch feeds the producing machines,
    possibly through the priority input of a separate startup merger. Never
    traverse a non-priority seed inlet backwards as a source of production.
    """
    result = {}
    for splitter, outlets in outputs.items():
        if len(outlets) != 2 or len(inputs[splitter]) != 1 or bs[splitter].filter_id:
            continue
        priority = [i for i in outlets if bs[splitter].params[bs[i].input_from_slot]]
        if len(priority) != 1:
            continue
        overflow, = [i for i in outlets if i != priority[0]]
        discharge = chain(inputs[splitter][0], False)
        returning = chain(priority[0], True)
        for i in tuple(returning):
            merge = bs[i].output
            if (merge in outputs and len(outputs[merge]) == 1 and len(inputs[merge]) == 2
                    and bs[merge].params[bs[i].output_to_slot]
                    and sum(bs[merge].params[bs[j].output_to_slot] for j in inputs[merge]) == 1):
                returning.update(chain(outputs[merge][0], True))
        machines = {s.input for i in discharge for s in sources.get(i, ()) if bs[s.input].recipe}
        if machines and machines == {m for i in returning for m in pickups.get(i, ())}:
            result[overflow] = discharge
    return result


def _feed_consumer(b) -> bool:
    return not b.recipe and (b.item == 2311 or (b.item in (2901, 2902) and b.params[:1] == (2,)))


def _feed_items(result: Result) -> tuple[int, ...]:
    # Both research and sail launch consume one of each input per cycle.
    stage = result.plan.stages[-1]
    return tuple(stage.inputs) if not stage.recipe.outputs else ()


def _photon_receiver(b) -> bool:
    return b.item == 2208 and b.params == (1208,)


def _hubs(index, module, product, upgrades, feed_items=(), feeds=None):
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
    pickups = defaultdict(set)
    split_in, split_out = defaultdict(list), defaultdict(list)
    receiver_in, receiver_out = set(), set()
    charger_out, discharger_out, fractionator_out = set(), set(), set()
    balanced_returns = {}
    if module.design == 'balanced':
        from .exchange_loop import circuits

        balanced_returns = circuits(bs)
    belt_sorters = []
    for i, b in enumerate(bs):
        if i in belts:
            if b.output in belts:
                previous[b.output].append(i)
            if b.input in hubs:
                contacts[b.input].append((b.input_from_slot, i, True))
            elif b.input >= 0 and bs[b.input].item == _SPLITTER:
                split_out[b.input].append(i)
            elif b.input >= 0 and _photon_receiver(bs[b.input]):
                receiver_out.add(i)
            elif b.input >= 0 and bs[b.input].item == 2209 and b.input_from_slot == 0:
                if bs[b.input].params == (1,):
                    charger_out.add(i)
                elif bs[b.input].params == (-1,) and module.design != 'balanced':
                    discharger_out.add(i)
            elif b.input >= 0 and bs[b.input].item == 2314 and b.input_from_slot == 0:
                # Only port zero produces Deuterium. The two side ports
                # circulate Hydrogen and never count toward station returns.
                fractionator_out.add(i)
            if b.output in hubs:
                contacts[b.output].append((b.output_to_slot, i, False))
            elif b.output >= 0 and bs[b.output].item == _SPLITTER:
                split_in[b.output].append(i)
            elif b.output >= 0 and _photon_receiver(bs[b.output]):
                receiver_in.add(i)
                pickups[i].add(b.output)
        elif b.item in MACHINES and MACHINES[b.item].kind == "sorter":
            if b.output in belts:
                sources[b.output].append(b)
            if b.input in belts and (bs[b.output].recipe or _feed_consumer(bs[b.output])):
                pickups[b.input].add(b.output)
            elif b.input in belts and b.output in belts:
                belt_sorters.append(b)

    def chain(start, outgoing):
        path = set()
        todo = [start]
        while todo:
            i = todo.pop()
            if i in belts and i not in path:
                path.add(i)
                todo.extend([bs[i].output] if outgoing else previous.get(i, ()))
        return path

    if receiver_in:
        # Recognize lens trunks feeding Ray Receiver port-1 stubs via belt sorters.
        stubs = set()
        for entry in receiver_in:
            stubs.update(chain(entry, False))
        for b in belt_sorters:
            if b.output in stubs:
                pickups[b.input].add(b.output)

    loop = module.stage.feedback
    overflow = _overflows(bs, split_in, split_out, chain, sources, pickups)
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
                stack = params[328] or upgrades.station_stack
                # The seed draws from an existing *supply* slot, not a
                # continuous ingredient demand. It still uses a physical port.
                if loop and item == loop.item and (item, "supply") in storage:
                    role = "startup"
                elif item in spray_items and pickups.keys().isdisjoint(path):
                    role = "spray"  # not a recipe ingredient of the same ID
                else:
                    role = "ingredient"
                if (feeds is not None and role == "ingredient" and item in feed_items
                        and (item, "demand") in storage and params[192 + 4 * slot] == 1):
                    consumers = {m for j in path for m in pickups.get(j, ())}
                    if consumers and all(bs[m].item == module.machine.id and _feed_consumer(bs[m])
                                         for m in consumers):
                        feeds[item].append(60 * stack * min(MACHINES[bs[j].item].speed for j in path))
                ports.append(Port(slot, item, role, stack))
                continue
            discharge = next((overflow[j] for j in path if j in overflow), None)
            arms = [s for j in (discharge or path) for s in sources.get(j, ())]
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
                        and (not loop or item != loop.item or discharge is not None)
                        and all(bs[s.input].recipe == module.stage.recipe.id for s in producers)):
                    role = "product"
                    capacity = 60 * stack * min(MACHINES[bs[j].item].speed for j in path)
            elif (not receiver_out.isdisjoint(path) or not charger_out.isdisjoint(path)
                  or not discharger_out.isdisjoint(path) or edge in balanced_returns):
                item = 1208 if not receiver_out.isdisjoint(path) else 2207 if not charger_out.isdisjoint(path) else 2206
                stack = 1  # Direct port taps do not have a piling arm.
                if product == item and (item, "supply") in storage and params[192 + 4 * slot] == 2:
                    role = "product"
                    capacity = 60 * min(MACHINES[bs[j].item].speed for j in path)
            elif item == 1121 and module.stage.recipe.kind == 'fractionator':
                direct = not fractionator_out.isdisjoint(path)
                # A collector arm picks up the second node of a port-zero stub.
                collected = any(not fractionator_out.isdisjoint(previous.get(s.input, ())) for s in arms)
                if direct:
                    stack = 1
                if ((direct or collected) and product == item and (item, "supply") in storage
                        and params[192 + 4 * slot] == 2):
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
    delivered = feed_capacity = feed_equivalents = Fraction(0)
    feed_ports = 0
    feed_items = _feed_items(result)
    for index, module in enumerate(result.modules, 1):
        feeds = defaultdict(list) if feed_items else None
        stamp = tuple(_hubs(index, module, result.product, result.research.upgrades, feed_items, feeds))
        hubs.extend(stamp)
        if feed_items:
            if all(feeds[m] for m in feed_items):
                feed_ports += sum(len(feeds[m]) for m in feed_items) * module.repeat
                feed_capacity += sum(sum(feeds[m]) for m in feed_items) * module.repeat
                rated = min(sum(feeds[m]) for m in feed_items)
                actual = min(result.rate - delivered, module.stage.cycles,
                             min(module.row.capacity, rated) * module.repeat)
                delivered += actual
                feed_equivalents += sum(actual * len(feeds[m]) / sum(feeds[m]) for m in feed_items)
            continue
        ratings = [p.capacity for hub in stamp for p in hub.ports if p.role == "product"]
        if ratings:
            # Stage.outputs is NET of recycle. Several stages may contribute
            # the same requested item; rates already include every repetition.
            quantity = module.stage.outputs[result.product]
            scheduled = module.stage.cycles * quantity
            # Row/array capacity is in cycles; a shared stamp already reports
            # terminal items/min. Check both production and return ceilings.
            produced = module.row.capacity * (1 if module.parts else quantity)
            rated = sum(ratings)
            actual = min(result.rate - returned, scheduled, min(produced, rated) * module.repeat)
            returned += actual
            equivalents += actual * len(ratings) / rated
    return StationFlow(tuple(hubs), returned, equivalents, delivered, feed_ports,
                       feed_capacity, feed_equivalents)


def _belts(hub):
    grouped = Counter((p.role, p.item, p.stack) for p in hub.ports)
    labels = {"ingredient": "feed", "spray": "spray feed", "warper": "tank feed",
              "product": "return", "other": "other return", "startup": "one-time seed"}
    return ", ".join(f"{n}× {ITEMS[item]} {labels[role]} (stack {stack})"
                     for (role, item, stack), n in sorted(grouped.items()))


def lines(result: Result) -> list[str]:
    """Summarize all hubs and distinguish installed belt rating from actual flow."""
    flow = summarize(result)
    if not flow.hubs:
        return []
    cap = f"/{result.max_stations}" if result.max_stations is not None else ""
    ils = sum(h.repeat for h in flow.hubs if h.kind == "ils")
    text = [f"Stations: {flow.stations}{cap} ({ils} ILS, {flow.stations - ils} PLS; including repeats)"]
    feed_items = _feed_items(result)
    if feed_items:
        if len(feed_items) == 1:
            subject = f"{ITEMS[feed_items[0]]} delivered from stations: {flow.delivered}/min"
        else:
            subject = (f"Matrices delivered from stations: {flow.delivered}/min each "
                       f"({flow.delivered * len(feed_items)}/min total)")
        kind = "matrix" if result.science is not None else "sail"
        text.append(f"{subject}; {kind} feed belts: {flow.feed_ports}, rated {flow.feed_capacity}/min total; "
                    f"{flow.feed_equivalents} full-belt equivalents.")
    else:
        text.append(f"{ITEMS[result.product]} returned to stations: {flow.returned}/min; "
                    f"product return belts: {flow.product_ports}, rated {flow.capacity}/min total; "
                    f"{flow.belt_equivalents} full-belt equivalents.")
    for hub in flow.hubs:
        counts = Counter(p.role for p in hub.ports)
        note = ""
        seed = f", startup: {counts['startup']}" if counts["startup"] else ""
        if hub.kind == "ils" and result.warpers != "none":
            note = "; warpers via " + {"ils": "regular storage", "belt": "external belt",
                                       "box": "distributor + box", "none": "no feed"}[hub.warpers]
        text.append(f"  Stamp {hub.module} (x{hub.repeat}), {hub.kind.upper()} {hub.number}: "
                    f"{len(hub.ports)}/12 ports used (ingredient feeds: {counts['ingredient']}, "
                    f"product returns: {counts['product']}, other returns: {counts['other']}, "
                    f"spray: {counts['spray']}, warper: {counts['warper']}{seed}, unused: {hub.unused}); "
                    f"storage {len(hub.storage)}/{STATION_SLOTS[hub.kind]} ({hub.free_storage} free){note}.")
        text.append(f"    Belts: {_belts(hub)}.")
    if feed_items:
        text.append("Deliveries are gross station outputs, not simulated drone or vessel throughput.")
    elif any(m.stage.feedback for m in result.modules):
        text.append("Station returns exclude internal recycling and the one-time seed. "
                    "Drone and vessel transport rates are not simulated.")
    else:
        text.append("Returns are gross station inputs, not simulated drone or vessel throughput.")
    if ils and result.warpers != "none":
        text.append("Dedicated warper tanks require Logistics Carrier Engine Lv.4; "
                    "supply warpers for actual traffic.")
    return text
