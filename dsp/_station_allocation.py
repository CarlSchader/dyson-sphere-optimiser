"""Exact station-capped allocation within the repeatable-stamp forest model.

This path is separate from the cheaper, original building-only solver. Neither
frontiers nor breakpoint searches allocate an array indexed by a user budget.
"""

from __future__ import annotations

import math
from fractions import Fraction
from itertools import chain

from .allocation import Choice, Factory, Family


def _skyline(records):
    """Keep non-dominated (station spend, building spend, lexicographic score).

    Deduplicate equal spends while streaming candidates. A prefix-min tree over
    *observed* building spends answers dominance queries at increasing station
    spend. This is also used with score=-capacity for throughput alternatives.
    """
    by_cost = {}
    for stations, buildings, score, payload in records:
        key = stations, buildings
        if key not in by_cost or score < by_cost[key][0]:
            by_cost[key] = score, payload
    ranks = {b: i for i, b in enumerate(sorted({b for _, b in by_cost}), 1)}
    tree = [None] * (len(ranks) + 1)
    result = []
    for key in sorted(by_cost):
        score, payload = by_cost[key]
        index = ranks[key[1]]
        i = index
        while i and (tree[i] is None or score < tree[i]):
            i -= i & -i
        if i:  # a no-more-expensive state has this score or better
            continue
        result.append(payload)
        i = index
        while i < len(tree):
            if tree[i] is None or score < tree[i]:
                tree[i] = score
            i += i & -i
    return result


def family_rates(family: Family, dual: bool):
    """Capacity, buildings, stations for useful station-connected stamps."""
    return _skyline((t.stations, t.buildings if dual else 0, -t.capacity,
                     (t.capacity, t.buildings, t.stations)) for t in family.tiles if t.stations > 0)


def _fold(factory, entries, prune, merge, zero, spend, stations, budget):
    """Convolve alternative cuts of the forest; prune with whole-factory slack.

    If a partial tree costs more than its own minimum plus global slack, a
    feasible factory containing it could replace it by the cheaper subtree and
    beat the global minimum: impossible. This bound is particularly important
    at enormous repetition counts, where the remaining slack can still be tiny.
    """
    prices = {b: (min(spend(x)[0] for x in xs), min(spend(x)[1] for x in xs))
              for b, xs in entries.items() if xs}
    minimum = []
    for node in factory.nodes:
        costs = []
        for block in node:
            if block in prices and all(minimum[i] is not None for i in block.dependencies):
                s, n = prices[block]
                costs.append((s + sum(minimum[i][0] for i in block.dependencies),
                              n + sum(minimum[i][1] for i in block.dependencies)))
        minimum.append((min(s for s, _ in costs), min(n for _, n in costs)) if costs else None)
    if any(minimum[i] is None for i in factory.roots):
        return []
    slack = stations - sum(minimum[i][0] for i in factory.roots)
    spare = None if budget is None else budget - sum(minimum[i][1] for i in factory.roots)
    if slack < 0 or (spare is not None and spare < 0):
        return []
    nodes = []

    def fits(x, s, n):
        used, size = spend(x)
        return used <= min(stations, s + slack) and (spare is None or size <= min(budget, n + spare))

    def combine(left, lower, dependencies):
        s, n = lower
        left = [x for x in left if fits(x, s, n)]
        for i in sorted(dependencies, key=lambda k: len(nodes[k])):
            if not left or not nodes[i]:
                return []
            s += minimum[i][0]
            n += minimum[i][1]
            left = merge(left, nodes[i], min(stations, s + slack), None if spare is None else min(budget, n + spare))
        return left

    for i, node in enumerate(factory.nodes):
        branches = (combine(entries[b], prices[b], b.dependencies) for b in node if b in prices)
        nodes.append(prune(x for x in chain.from_iterable(branches) if fits(x, *minimum[i]))
                     if minimum[i] is not None else [])
    return combine([zero], (0, 0), factory.roots)


def _limits(stations, budget):
    if type(stations) is not int or stations < 1 or stations.bit_length() > 256:
        raise ValueError("station limit must be a positive integer of at most 256 bits")
    if budget is not None and (type(budget) is not int or budget < 1 or budget.bit_length() > 256):
        raise ValueError("building budget must be a positive integer of at most 256 bits")


def _error(stations, budget):
    limits = f"station limit of {stations}"
    if budget is not None:
        limits += f" and building budget of {budget}"
    return ValueError(f"{limits} cannot support a complete station-connected factory at the requested rate")


def _spends(pairs):
    """Feasibility needs only (stations, buildings), not objective or stamp identities."""
    lowest = {}
    for s, b in pairs:
        if s not in lowest or b < lowest[s]:
            lowest[s] = b
    result = []
    for s, b in sorted(lowest.items()):
        if not result or b < result[-1][1]:
            result.append((s, b))
    return result


def _feasible(factory, rates, num, den, stations, budget):
    def costs(entries):
        for r, b, s in entries:
            step = den * r.numerator
            n = (num * r.denominator + step - 1) // step
            yield n * s, n * b

    if budget is None:
        needed = factory._best(lambda block: min((s for s, _ in costs(rates[block])), default=None), 0)
        return needed is not None and needed <= stations

    local = {block: _spends((s, b) for s, b in costs(entries) if s <= stations and b <= budget)
             for block, entries in rates.items()}
    # Typically one resource alone is binding. These exact lexicographic
    # witnesses cheaply certify feasibility or impossibility before convolution.
    for swap, cap1, cap2 in ((False, stations, budget), (True, budget, stations)):
        base = len(factory.nodes) * cap2 + 1  # no carry even summing a full partition

        def price(block):
            if not local[block]:
                return None
            s, b = local[block][-1 if swap else 0]
            return b * base + s if swap else s * base + b

        witness = factory._best(price, 0)
        if witness is None:
            return False
        first, second = divmod(witness, base)
        if first > cap1:
            return False
        if second <= cap2:
            return True

    def merge(left, right, station_limit, building_limit):
        return _spends((s + t, b + c) for s, b in left for t, c in right
                       if s + t <= station_limit and b + c <= building_limit)

    return bool(_fold(factory, local, _spends, merge, (0, 0), lambda x: x, stations, budget))


def max_rate(factory: Factory, budget: int | None, cap: Fraction | None, stations: int) -> Fraction:
    _limits(stations, budget)
    # Normalize each stamp to its own bottleneck rate in *final products/min*.
    # The per-stamp facility limit was already applied when constructing families.
    rates = {}
    for node in factory.nodes:
        for b in node:
            entries = b.family.station_rates if budget is None else b.family.dual_rates
            rates[b] = [(Fraction(r, b.demand), size, hubs) for r, size, hubs in entries
                        if hubs <= stations and (budget is None or size <= budget)]
    upper = min(max((r * (stations // s if budget is None else min(stations // s, budget // n))
                     for b in factory.nodes[i] for r, n, s in rates[b]), default=0) for i in factory.roots)
    if cap is not None:
        upper = min(upper, cap)
    if upper <= 0:
        raise _error(stations, budget)
    if _feasible(factory, rates, upper.numerator, upper.denominator, stations, budget):
        return Fraction(upper)

    # A finite resource optimum is an integer multiple of at least one normalized
    # stamp rate. Use a common denominator when small. Otherwise, two distinct
    # such breakpoints with denominators <= D are at least 1/D² apart. A grid
    # of that spacing isolates the exact optimum without an enormous global LCM.
    distinct = {r for entries in rates.values() for r, _, _ in entries}
    bound = max(r.denominator for r in distinct) ** 2
    scale = 1
    for r in distinct:
        scale = math.lcm(scale, r.denominator)
        if scale > bound:
            break
    exact_grid = scale <= bound
    if not exact_grid:
        scale = bound
    low, high = 0, math.ceil(upper * scale)  # high is known infeasible
    while high - low > 1:
        mid = (low + high) // 2
        if _feasible(factory, rates, mid, scale, stations, budget):
            low = mid
        else:
            high = mid
    if low == 0:
        raise _error(stations, budget)
    floor = Fraction(low, scale)
    if exact_grid:
        return floor
    return min(math.ceil(floor / r) * r for r in distinct)


def choose(factory: Factory, rate: Fraction, objective: str, budget: int | None, stations: int) -> Choice:
    _limits(stations, budget)
    # At equal *delivered* target throughput prefer area first, then buildings.
    # Explicit fixed-rate objectives retain their original priorities.
    if objective == "throughput":
        objective = "footprint"
    rate = Fraction(rate)

    def prune(choices):
        return _skyline((c.stations, c.buildings if budget is not None else 0, c, c) for c in choices)

    local = {}
    for node in factory.nodes:
        for b in node:
            demand = b.demand * rate
            choices = (t.run(demand, objective) for t in b.family.tiles if 0 < t.stations <= stations)
            local[b] = prune(c for c in choices if c.stations <= stations
                             and (budget is None or c.buildings <= budget))

    winner = factory._best(lambda b: min(local[b], default=None), Choice())
    if winner is None:
        raise _error(stations, budget)
    if winner.stations <= stations and (budget is None or winner.buildings <= budget):
        return winner

    def merge(left, right, station_limit, building_limit):
        return prune(a + b for a in left for b in right if a.stations + b.stations <= station_limit
                     and (building_limit is None or a.buildings + b.buildings <= building_limit))

    choices = _fold(factory, local, prune, merge, Choice(), lambda c: (c.stations, c.buildings), stations, budget)
    if not choices:
        raise _error(stations, budget)
    return min(choices)
