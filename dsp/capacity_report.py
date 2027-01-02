"""Explain the installed capacity of a selected manufacturing stamp.

Use the actual machine sockets and belts, including the chosen item order and
sorter reaches. Re-optimizing without spray could change that hardware and
wouldn't answer what happens if the player runs this blueprint dry.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from typing import TYPE_CHECKING, NamedTuple

from .catalog import ITEMS

if TYPE_CHECKING:
    from .chain import Stage
    from .optimizer import Module, Result


class _Limit(NamedTuple):
    cycles: Fraction
    # Label and throughput of each binding device, in its own cargo units.
    devices: tuple[tuple[str, Fraction | None], ...]


def _minimum(options):
    rate = min(option.cycles for option in options)
    return _Limit(rate, tuple(d for option in options if option.cycles == rate for d in option.devices))


def _parallel(parts):
    return _Limit(sum((p.cycles for p in parts), Fraction(0)), tuple(d for p in parts for d in p.devices))


def _wiring(module):
    """Map each cargo lane to its item and the machine bases sharing it."""
    bs = module.row.buildings
    heights = Counter((b.x, b.y) for b in bs if b.item == module.machine.id)
    bases = {i: heights[b.x, b.y] for i, b in enumerate(bs) if b.item == module.machine.id and b.z == 0}
    # The item signal is at the source for ingredients and sink for products.
    belts = {i for i, b in enumerate(bs) if b.item == module.belt.id}
    previous = {bs[i].output: i for i in belts if bs[i].output in belts}
    lanes = {}
    for i in belts:
        if not bs[i].params:
            continue
        node = i
        while node in belts and node not in lanes:
            lanes[node] = i
            node = bs[node].output
        node = previous.get(i)
        while node is not None and node not in lanes:
            lanes[node] = i
            node = previous.get(node)
    contacts = defaultdict(dict)
    for arm in bs:
        if arm.item != module.sorter.id:
            continue
        if arm.output in bases:
            base, belt = arm.output, arm.input
        elif arm.input in bases:
            base, belt = arm.input, arm.output
        else:
            continue  # not a production arm (depot, spray return, etc.)
        contacts[lanes[belt]][base] = arm.params[0]
    return bases, [(bs[i].params[0], arms) for i, arms in contacts.items()]


def _limit(module: Module, result: Result, wiring, *, sprayed: bool) -> _Limit:
    """Apply per-base bounds, then the belts shared by each bank, then the row."""
    stage = module.stage
    recipe = stage.recipe
    spray = stage.spray if sprayed else None
    u, station = result.research.upgrades, result.station
    sorter, belt = module.sorter, module.belt
    machine = 60 * module.machine.speed / recipe.seconds * (spray.speed_factor if spray else 1)
    amounts = recipe.inputs | (stage.outputs if spray else recipe.outputs)
    bases, lanes = wiring
    limits = defaultdict(list)
    for base, height in bases.items():
        limits[frozenset([base])].append(_Limit(machine * height, (('machine speed', None),)))
    for item, arms in lanes:
        demand = item in recipe.inputs
        label = f"{ITEMS[item]} {'input' if demand else 'output'}"
        for base, reach in arms.items():
            rate = 60 * u.sorter_rate(sorter, reach, station, demand)
            limits[frozenset([base])].append(_Limit(rate / amounts[item], ((label + ' sorter', rate),)))
        group = frozenset(arms)
        rate = 60 * belt.speed * u.lane_stack(sorter, station, demand)
        limits[group].append(_Limit(rate / amounts[item], ((label + ' belt', rate),)))
        if station == 'box' and not module.row.counts.get(2020):
            rate = 60 * u.sorter_rate(sorter, 1, station, not demand)
            limits[group].append(_Limit(rate / amounts[item], ((label + ' depot sorter', rate),)))

    # Ordinary rows have one shared bank; a split array can have separate
    # outer belts per half-bank and a common middle belt. These groups are
    # disjoint or nested. Sum the independent branches before capping a trunk.
    branches = {}
    for group, options in sorted(limits.items(), key=lambda pair: len(pair[0])):
        if len(group) > 1:
            options.append(_parallel([branches.pop(i) for i in group if i in branches]))
        branches[min(group)] = _minimum(options)
    hardware = _parallel(list(branches.values()))
    if not spray or not (cans := spray.per_cycle(recipe)):
        return hardware
    # One feed serves every lane, even on a multi-arm array. A splitter
    # under a box has unstacked belt capacity instead of a depot arm limit.
    source = 'none' if spray.delivery == 'box' and module.row.counts.get(2020) else spray.delivery
    rate = 60 * u.belt_rate(belt, sorter, source, True)
    if spray.self_spray:
        stack = u.spray_stack(sorter, source)
        rate = min(rate, 60 * u.return_rate(sorter, 1, stack) * spray.gross_uses)
    return _minimum([hardware, _Limit(rate / cans, (('proliferator feed', rate),))])


def _bottlenecks(limit, repeat):
    descriptions = []
    for (label, rate), count in sorted(Counter(limit.devices).items()):
        if rate is None:
            descriptions.append(label)
        elif count * repeat == 1:
            descriptions.append(f'{label} ({rate}/min)')
        else:
            descriptions.append(f'{label}s ({count * repeat} × {rate}/min)')
    noun = 'Bottleneck' if len(descriptions) == 1 else 'Bottlenecks'
    return f"{noun} at capacity: {'; '.join(descriptions)}."


def _percent(change):
    return f'{float(change * 100):.2f}'.rstrip('0').rstrip('.') + '%'


def benefit(stage: Stage) -> str | None:
    """Local recipe savings at equal output, not a whole-chain import delta."""
    spray = stage.spray
    if not spray or spray.mode == 'off' or not stage.recipe.id:
        return None
    if spray.mode == 'speed':
        return f'Speedup: +{_percent(spray.speed_factor - 1)} machine speed; unchanged ingredients per product.'
    bonus = spray.yield_factor - 1
    saved = ', '.join(f'{ITEMS[i]} {n * stage.cycles * bonus}/min' for i, n in stage.inputs.items())
    return (f'Extra products: +{_percent(bonus)} yield; {_percent(bonus / spray.yield_factor)} fewer ingredients '
            f'at planned output. Saves {saved}.')


def _fractionation(module: Module) -> list[str]:
    """Compare expected successful conversions, not deterministic recipe cycles."""
    f = module.fractionation
    count = module.count * module.repeat
    arms = module.array_lines * module.repeat
    capacity = module.row.capacity * module.repeat
    bounds = {
        'Hydrogen circulation': f.passes * f.probability * count,
        'Hydrogen top-up sorters': f.refill * count,
        'Deuterium collection': f.collection * count,
        'fresh Hydrogen feeds': f.feed * arms,
        'Deuterium output belts': f.drain * arms,
    }
    machines = module.count // module.array_lines
    if f.loop == 'opposed':
        # The longer side of an odd bank may fill its own output while
        # the other still has spare room. Never pool those two capacities.
        bounds.pop('Hydrogen top-up sorters')
        if (machines + 1) // 2 * f.per_machine > f.drain / 2:
            bounds['Deuterium output belts'] = f.collected(machines) * arms
    limits = ', '.join(name for name, rate in bounds.items() if rate == capacity) or 'proliferator feed'
    label = 'bank' if f.loop == 'opposed' else 'line'
    text = [f'Per Fractionator: {f.passes} Hydrogen passes/min at full circulation, '
            f'{_percent(f.probability)} conversion chance, {f.passes * f.probability}/min expected '
            f'before transport limits; {f.machine_kw} kW active.',
            f'Per {label}: fresh Hydrogen up to {f.feed}/min, Deuterium collection up to {f.drain}/min.',
            f'Expected Deuterium capacity: {capacity}/min. Limit: {limits}.']
    if f.probability > Fraction(1, 100):
        dry = f.capacity(machines, plain=True) * arms
        text.append(f'Without spray on the same hardware: {dry}/min expected. '
                    'Unconverted Hydrogen retains its coating.')
    return text


def lines(module: Module, result: Result) -> list[str]:
    """Per-module output rates across all repeats, independent of external supply."""
    stage = module.stage
    if stage.recipe.kind == 'exchanger':
        from . import charging

        per = charging.rate(stage.spray)
        count = module.count * module.repeat
        capacity = module.row.capacity * module.repeat
        mw = per * charging.MW_PER_CELL_MIN
        if module.design in ('discharger', 'balanced'):
            paired = module.design == 'balanced'
            units = count // 2 if paired else count
            limit = 'exchange speed' if capacity == units * per else 'cargo or spray delivery'
            text = [f'Per Energy Exchanger: {per} cells/min at {mw} MW. Exchange preserves spray marks.',
                    f'Installed discharge capacity: {capacity}/min; {units * mw} MW peak. Limit: {limit}.']
            if paired:
                text.append(f'Matched recharge capacity: {units * mw} MW peak. '
                            'Circulating cells do not need fresh spray.')
            return text
        limit = 'charging speed' if capacity == count * per else 'cargo or spray delivery'
        text = [f'Per Energy Exchanger: {per} full cells/min at {mw} MW. '
                f'Installed charging capacity: {capacity}/min; {count * mw} MW peak. Limit: {limit}.']
        if stage.spray and stage.spray.mode == 'speed':
            text.append('Charging preserves the input spray marks. No extra cells or energy per cell.')
        return text
    if module.fractionation:
        return _fractionation(module)
    if module.parts or not stage.recipe.id:
        return []  # shared transfers and special machines use different rate models
    if stage.feedback:
        # A priority loop shares the feed with its own output. Its physical
        # bounds cannot be obtained by treating those belts independently.
        return [summary] if (summary := benefit(stage)) else []
    count = module.count * module.repeat
    spray = stage.spray
    unit = stage.outputs[module.icon]
    capacity = module.row.capacity * module.repeat * unit
    potential = count * 60 * module.machine.speed / stage.recipe.seconds * unit
    if spray:
        potential *= spray.speed_factor
    wiring = _wiring(module)
    limit = _limit(module, result, wiring, sprayed=True)
    headline = f'{ITEMS[module.icon]} capacity: {capacity}/min'
    if potential > capacity:
        headline += f'; machines alone: {potential}/min'
    text = [headline + '.']
    if module.row.capacity == limit.cycles:
        text.append(_bottlenecks(limit, module.repeat))
    else:
        # Do not extrapolate a comparison for an unrecognized transport model.
        return [*text, summary] if (summary := benefit(stage)) else text
    if spray and spray.mode != 'off':
        dry = _limit(module, result, wiring, sprayed=False)
        baseline = dry.cycles * module.repeat * stage.recipe.outputs[module.icon]
        delta = capacity - baseline
        change = 'unchanged' if not delta else f'{"+" if delta > 0 else ""}{delta}/min with spray'
        text.append(f'Without spray on the same hardware: {baseline}/min capacity ({change}).')
    if summary := benefit(stage):
        text.append(summary)
    return text
