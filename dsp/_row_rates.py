"""Transport limits and lab-tower choices for repeated production lines."""

from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import combinations
from math import ceil

from .catalog import Machine
from .upgrades import Upgrades


@lru_cache(maxsize=1024)
def transport(inputs: tuple[tuple[int, int], ...], outputs: tuple[tuple[int, int | Fraction], ...],
              reaches: tuple[int, ...], end_outputs: bool, station: str, belt: Machine,
              sorter: Machine, upgrades: Upgrades) -> tuple[tuple[int, ...], Fraction, Fraction]:
    """Return material order, cycles/min per base, and cycles/min on shared belts.

    Stations stack the incoming ingredients; outgoing stacks require a pile
    sorter. Thus the largest item count need not get the shortest arm.
    """
    amounts = dict(inputs + outputs)
    demand = {item for item, _ in inputs}
    supply = {item for item, _ in outputs}
    belt_rates = {d: 60 * upgrades.belt_rate(belt, sorter, station, d) for d in (False, True)}
    arm_rates = {(d, r): 60 * upgrades.sorter_rate(sorter, r, station, d)
                 for d in (False, True) for r in set(reaches)}

    def arms(order):
        return min(arm_rates[item in demand, reach] / amounts[item]
                   for item, reach in zip(order, reaches, strict=True))

    if end_outputs:
        # Universe Matrix: a separate one-cell output arm AND product belt
        # on each tower. Only the six input belts are common to the row.
        product, = supply
        order = tuple(sorted(dict(inputs), key=amounts.get, reverse=True))
        order += (product,) * (len(reaches) - len(inputs))
        local = min(arms(order), belt_rates[False] / amounts[product])
        shared = min(belt_rates[True] / amounts[item] for item in demand)
        return order, local, shared

    # The regular banks use reaches 1,1,2,2,3,3. For either direction, sort
    # larger transfers ahead of smaller ones. Try every interleaving of the
    # two directions, keeping the original largest-first order on ties.
    best = sorted(amounts, key=amounts.get, reverse=True)
    local = arms(best)
    if len(best) > 2:
        take = [item for item in best if item in demand]
        give = [item for item in best if item in supply]
        for slots in combinations(range(len(best)), len(give)):
            candidate = take.copy()
            for i, item in zip(slots, give):
                candidate.insert(i, item)
            rate = arms(candidate)
            if rate > local:
                best, local = candidate, rate
    shared = min(belt_rates[item in demand] / qty for item, qty in amounts.items())
    return tuple(best), local, shared


@dataclass(frozen=True)
class Limits:
    """Cycles/min for one production facility, one base, and the entire row."""

    machine: Fraction
    base: Fraction
    shared: Fraction

    def capacity(self, count: int, layers: tuple[int, ...] | None) -> Fraction:
        if layers is None:
            return min(self.shared, count * min(self.machine, self.base))
        return min(self.shared, sum(min(self.machine * h, self.base) for h in layers))

    def stacks(self, count: int, cap: int) -> Iterator[tuple[tuple[int, ...], Fraction]]:
        """Enumerate undominated total lab counts for this many horizontal bases.

        Adding a level has diminishing returns: a tower's rate flattens at
        its base-arm limit. At fixed total, a balanced height distribution
        therefore maximises production. Once the row's shared belts saturate,
        adding labs cannot help any objective.
        """
        ratio = self.base / self.machine
        whole = max(1, min(cap, int(ratio)))
        last = min(cap, ceil(ratio))
        # Totals fitting on fewer bases without losing production cost no
        # more labs there and need fewer sorters, belts and tower sites.
        previous = (count - 1) * whole
        if (count - 1) * min(whole * self.machine, self.base) >= self.shared:
            return
        for total in range(previous + 1, count * last + 1):
            h, taller = divmod(total, count)
            rate = ((count - taller) * min(h * self.machine, self.base)
                    + taller * min((h + 1) * self.machine, self.base))
            yield (h + 1,) * taller + (h,) * (count - taller), min(rate, self.shared)
            if rate >= self.shared:
                break
