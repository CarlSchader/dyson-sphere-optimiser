"""Size a complete recipe partition inside a finite, physically tested wedge.

Select one repeatable design per group, then allow smaller stamps to fill
unused regions on single-stage throughput jobs. A scalar area bound cannot
tell whether copies fit among bands or their neighbours; the geometry oracle
must place each accepted combination. Large searches are bounded.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import replace
from fractions import Fraction
from functools import lru_cache
from heapq import heappop, heappush, nsmallest
from itertools import count
from math import ceil
from typing import NamedTuple

from .allocation import Choice, Family, Tile
from .chain import Plan

# Bound work in terms of the physical menu, not user-provided numeric limits.
_EXACT = 12  # every subset can be checked for these tiny menus
_MAX_PROBES = 96  # shared approximately across groups
_MAX_NODES = 1024
_MAX_PACKS = 96


class _Offer(NamedTuple):
    tile: Tile
    rate: Fraction  # capacity in FINAL products/min per copy
    limit: int

    def run(self, n, objective):
        return self.tile.run(n * self.tile.capacity, objective, station_cap=True)


class _Group(NamedTuple):
    mask: int  # stage indices covered by this alternative
    offers: list[_Offer]


def _shortlist(offers, limit, objective, requested, bands):
    """Diversify expensive geometry probes. Pitches are ranking hints, not
    proofs of fit or dominance: even equal rectangles can have different ports.
    """
    if len(offers) <= limit:
        return offers
    profiles = {}
    leaders = {}
    for i, o in enumerate(offers):
        t, rate, n = o
        size = t.width, t.height
        if size not in profiles:
            # Estimate shelf counts in either orientation, allowing some of
            # the repeat margins to be shared. Actual poses are always tested.
            w, h = max(1, t.width - 1), max(1, t.height - 4)
            profiles[size] = sum(max(x // w * (y // h), x // h * (y // w)) for x, y in bands)
        fits = min(profiles[size], n)
        key = (size, t.stations, t.delivery, t.shared is not None,
               t.array is not None, t.variant is not None)
        if requested is not None:
            score = o.run(n, objective)
            ranks = ((score,), (fits < n, score.footprint, score),
                     (n, t.buildings, score), (t.footprint, score))
        else:
            ranks = ((-rate * fits, t.footprint), (t.footprint, -rate),
                     (not fits, -rate, t.buildings), (not fits, -rate / t.buildings),
                     (-fits, -rate), (t.buildings, -rate))
        for j, rank in enumerate(ranks):
            order = leaders.setdefault(j, {})
            if key not in order or rank < order[key][0]:
                order[key] = rank, i
    orders = [nsmallest(limit, entries.values()) for entries in leaders.values()]
    chosen = dict.fromkeys(i for picks in zip(*orders) for _, i in picks)
    # If only a few nominal pitches exist, also try alternate geometries.
    if len(chosen) < limit:
        chosen.update(dict.fromkeys(range(min(limit, len(offers)))))
    return [offers[i] for i in list(chosen)[:limit]]


def _family_menu(family, placer, target, ceiling, budget, station_limit, objective, cutoff, bands):
    # Rank and measure hardware in the family's own units. If a different
    # material-balance plan reuses it, normalize only the small result below.
    cache = getattr(placer, "allocations", None)
    key = getattr(placer, "sector", None), id(family), target, ceiling, budget, station_limit, objective, cutoff
    if cache is not None and key in cache:
        return cache[key][1]
    offers = []
    for tile in family.tiles:
        if not tile.stations or not placer.eligible(tile):
            continue
        maximum = min(placer.max_stamps, placer.max_repeats(tile))
        if station_limit is not None:
            maximum = min(maximum, station_limit // tile.stations)
        if budget is not None:
            maximum = min(maximum, budget // tile.buildings)
        if maximum < 1:
            continue
        if target is not None:
            required = ceil(target / tile.capacity)
            if required > maximum:
                continue
            maximum = required
        elif ceiling is not None:
            maximum = min(maximum, ceil(ceiling / tile.capacity))
        offers.append(_Offer(tile, tile.capacity, maximum))
    choices = []
    for offer in _shortlist(offers, cutoff, objective, target, bands):
        if target is not None:
            # For a fixed request test actual poses in joint pack order, not for
            # every unrelated candidate in advance.
            choices.append((offer.tile, offer.limit))
        elif placed := placer.fill(offer.tile, offer.limit):
            choices.append((offer.tile, len(placed)))
    if cache is not None:
        if len(cache) >= 256:
            cache.pop(next(iter(cache)))
        cache[key] = family, choices  # retain identity even for a rejected/empty family
    return choices


def _catalogue(groups, placer, requested, cap, budget, station_limit, objective):
    menu = []
    cutoff = max(8, min(20, _MAX_PROBES // len(groups)))
    sector = getattr(placer, "sector", None)
    bands = [(b.width - 1, b.height - 2) for b in sector.bands] if sector else []
    if sum(len(family.tiles) for _, _, family in groups) <= _EXACT:
        cutoff = _EXACT
    for indices, demand, family in groups:
        target = requested * demand if requested is not None else None
        ceiling = cap * demand if cap is not None and target is None else None
        choices = _family_menu(family, placer, target, ceiling, budget, station_limit, objective, cutoff, bands)
        if choices:
            offers = [_Offer(t, Fraction(t.capacity, demand), limit) for t, limit in choices]
            menu.append(_Group(sum(1 << i for i in indices), offers))
    return menu


class _Lower(NamedTuple):
    best: Choice
    buildings: int
    stations: int
    stamps: int


def _choose(menu, n, placer, rate, budget, station_limit, objective, *, probe=False):
    """Best-first exact-cover search at one rate. Price and resource minima
    are independent relaxations. Do not merge states just because their scalar
    costs match: they may fit in entirely different parts of the wedge.
    """
    def key(c):
        return (c.placements, c.footprint, c.buildings) if probe else c

    branches = [[] for _ in range(n)]
    for mask, offers in menu:
        options = [o.run(k, objective) for o in offers if (k := ceil(rate / o.rate)) <= o.limit]
        if options:
            lower = _Lower(min(options, key=key), min(c.buildings for c in options),
                           min(c.stations for c in options), min(c.placements for c in options))
            branches[mask.bit_length() - 1].append((mask, options, lower))

    @lru_cache(maxsize=None)
    def remaining(mask):
        if not mask or remaining.cache_info().currsize >= _MAX_NODES:
            return _Lower(Choice(), 0, 0, 0)
        # The highest unallocated stage is necessarily the terminal of its
        # group. Its upstream indices need not be consecutive in the plan.
        sums = []
        for covered, _, local in branches[mask.bit_length() - 1]:
            if mask & covered != covered:
                continue
            rest = remaining(mask ^ covered)
            if rest is not None:
                sums.append(_Lower(local.best + rest.best, local.buildings + rest.buildings,
                                   local.stations + rest.stations, local.stamps + rest.stamps))
        if sums:
            return _Lower(min((s.best for s in sums), key=key), min(s.buildings for s in sums),
                          min(s.stations for s in sums), min(s.stamps for s in sums))
        return None

    initial = (1 << n) - 1
    if remaining(initial) is None:
        return None
    # One path per subset: the terminal position uniquely determines the
    # next group. Prefer completing a plan among equal optimistic scores.
    tiny = sum(len(g.offers) for g in menu) <= _EXACT
    serial = count()
    queue = [(key(remaining(initial).best), n, next(serial), initial, Choice())]
    packs = 0
    for _ in range(1 << _EXACT if tiny else _MAX_NODES):
        if not queue:
            break
        _, _, _, mask, prefix = heappop(queue)
        if not mask:
            # Restore supplier-first order for materialization and reporting.
            runs = tuple(reversed(prefix.runs))
            placements = placer.pack(runs)
            if placements:
                return replace(prefix, runs=runs), placements
            packs += 1
            if not tiny and packs >= _MAX_PACKS:
                break
            continue
        for covered, options, _ in branches[mask.bit_length() - 1]:
            if mask & covered != covered:
                continue
            after = mask ^ covered
            lower = remaining(after)
            if lower is None:
                continue
            for option in options:
                choice = prefix + option
                if (choice.placements + lower.stamps > placer.max_stamps
                        or budget is not None and choice.buildings + lower.buildings > budget
                        or station_limit is not None and choice.stations + lower.stations > station_limit):
                    continue
                score = key(choice + lower.best)
                heappush(queue, (score, after.bit_count(), next(serial), after, choice))
    return None


def _extend(menu, placer, rate, winner, cap, budget, station_limit):
    """Try two additional single-recipe designs without moving any old stamp.

    Each round compares strict rate improvements under the same source and
    existing global resource ceilings. No capacity from a failed fit counts.
    """
    choice, placements = winner
    main, _ = choice.runs[0]
    for _ in range(2):
        if cap is not None and rate >= cap:
            break
        best = None
        for group in menu:
            for offer in group.offers:
                tile = offer.tile
                if (tile.delivery != main.delivery or tile.footprint > main.footprint
                        or any(tile is t for t, _ in choice.runs)):
                    continue
                room = min(offer.limit, placer.max_stamps - choice.placements)
                if cap is not None:
                    room = min(room, ceil((cap - rate) / offer.rate))
                if budget is not None:
                    room = min(room, (budget - choice.buildings) // tile.buildings)
                if station_limit is not None:
                    room = min(room, (station_limit - choice.stations) // tile.stations)
                if room <= 0:
                    continue
                extra = placer.extend(placements, tile, room)
                if not extra:
                    continue
                total = rate + offer.rate * len(extra)
                if cap is not None:
                    total = min(cap, total)
                option = choice + offer.run(len(extra), "throughput")
                if best is None or (-total, option) < (-best[0], best[1]):
                    best = total, option, extra
        if best is None:
            break
        rate, choice, extra = best
        placements += extra
    return rate, choice, placements


def solve(unit: Plan, groups: list[tuple[tuple[int, ...], Fraction, Family]], placer,
          requested: Fraction | None, cap: Fraction | None, budget: int | None,
          max_stations: int | None, objective: str):
    """Return (verified rate, additive Choice, placements) for one balanced plan."""
    n = len(unit.stages)
    if not n or not groups:
        raise ValueError("no station layouts for this pizza slice")
    if requested is not None and cap is not None and requested > cap:
        raise ValueError("pizza slice target exceeds input supply")
    error = "no complete pizza layout found within slice and resource limits"
    if n > max(len(indices) for indices, _, _ in groups) * placer.max_stamps:
        raise ValueError(error)
    menu = _catalogue(groups, placer, requested, cap, budget, max_stations, objective)
    if not menu:
        raise ValueError(error)
    best = None
    maximize = requested is None
    if maximize:
        # A finite homogeneous-stamp optimum occurs at the material cap or at
        # one of the exact bottleneck breakpoints. No float or user-sized grid.
        rates = sorted({min(cap, k * o.rate) if cap is not None else k * o.rate
                        for _, offers in menu for o in offers for k in range(1, o.limit + 1)})
        per_stamp = {id(o.tile): o.rate for _, offers in menu for o in offers}
        low, high = -1, len(rates)
        while high - low > 1:
            trial = (low + high) // 2
            witness = _choose(menu, n, placer, rates[trial], budget, max_stations, objective, probe=True)
            if witness:
                best = witness
                # Never throw away demonstrated headroom when a different
                # packing at a higher threshold failed within the search cap.
                actual = min(per_stamp[id(t)] * copies for t, copies in best[0].runs)
                low = bisect_right(rates, actual) - 1
            else:
                high = trial
        if low == -1:
            raise ValueError(error)
        requested = rates[low]
    winner = _choose(menu, n, placer, requested, budget, max_stations, objective) or best
    if not winner:
        raise ValueError(error)
    if maximize and n == 1 and objective == "throughput" and hasattr(placer, "extend"):
        return _extend(menu, placer, requested, winner, cap, budget, max_stations)
    return requested, *winner
