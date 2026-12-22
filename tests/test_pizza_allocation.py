"""Independent small exhaustive comparisons for finite wedge allocation."""

from dataclasses import replace
from fractions import Fraction
from itertools import combinations, permutations, product
import random
import unittest

from dsp.allocation import Family, SprayFeeds, Tile
from dsp.catalog import MACHINES, RESEARCH
from dsp.chain import plan
from dsp.pizza_allocation import solve


class Slots:
    """Small physical oracle: variant is the bit mask of compatible shelf sites."""
    max_stamps = 4

    def eligible(self, tile):
        return bool(tile.variant)

    def max_repeats(self, tile):
        return self.max_stamps  # intentionally optimistic

    def fill(self, tile, limit):
        return tuple(i for i in range(self.max_stamps) if tile.variant & (1 << i))[:limit]

    def pack(self, runs):
        stamps = [t for t, n in runs for _ in range(n)]

        def place(index, remaining):
            if index == len(stamps):
                return ()
            for p in remaining:
                if stamps[index].variant & (1 << p):
                    tail = place(index + 1, remaining - {p})
                    if tail is not None:
                        return ((stamps[index], p), *tail)
            return None

        return place(0, set(range(self.max_stamps)))


def tile(ids, slots, capacity, cost, power, area, stations=1):
    return Tile(MACHINES[2302], MACHINES[2011], 1, Fraction(capacity), cost, area, power, ids,
                variant=slots, stations=stations, width=area, height=1)


def exhaustive(groups, requested, cap, budget, max_stations, objective):
    """Enumerate disjoint recipe cuts, all repeats AND every assignment to sites."""
    best = None
    for size in (1, 2, 3):
        for part in combinations(groups, size):
            if sorted(i for indices, _, _ in part for i in indices) != [0, 1, 2]:
                continue
            domains = [[(t, n, t.capacity * n / demand) for t in family.tiles for n in range(1, 5)]
                       for _, demand, family in part]
            for selected in product(*domains):
                copies = sum(n for _, n, _ in selected)
                if copies > 4:
                    continue
                stamps = [t for t, n, _ in selected for _ in range(n)]
                buildings = sum(t.buildings for t in stamps)
                if budget is not None and buildings > budget:
                    continue
                if max_stations is not None and sum(t.stations for t in stamps) > max_stations:
                    continue
                rate = min(r for _, _, r in selected)
                if cap is not None:
                    rate = min(cap, rate)
                if requested is not None:
                    if rate < requested:
                        continue
                    rate = requested
                if not any(all(t.variant & 1 << i for t, i in zip(stamps, order))
                           for order in permutations(range(4), copies)):
                    continue
                area = sum(t.footprint for t in stamps)
                price = {"power": sum(t.power for t in stamps), "buildings": buildings}.get(objective, area)
                score = -rate, price, buildings, area, copies
                if best is None or score < best:
                    best = score
    return best


class PizzaAllocationTests(unittest.TestCase):
    def test_all_small_cut_and_slot_assignments(self):
        unit = plan(1301, 1, RESEARCH["all"], inputs="raw")
        rng = random.Random(721)
        for run in range(16):
            groups = []
            # The first supplier and terminal can be joined despite being
            # non-contiguous; the two possible pairs overlap on the terminal.
            for indices in ((0,), (1,), (2,), (0, 2), (1, 2), (0, 1, 2)):
                ids = tuple(unit.stages[i].recipe.id for i in indices)
                tiles = [tile(ids, rng.randrange(16), Fraction(rng.randint(1, 15), rng.randint(1, 4)),
                              rng.randint(2, 8), rng.randint(8, 50), rng.randint(5, 15), rng.randint(1, 2))
                         for _ in range(2 if len(indices) == 1 else 1)]
                demand = unit.stages[indices[0]].cycles if len(indices) == 1 else Fraction(1)
                groups.append((indices, demand, Family(tiles)))
            for obj in ("buildings", "power", "footprint", "throughput"):
                requested = None if obj == "throughput" else Fraction(rng.randint(1, 14), 2)
                args = (requested, rng.choice((None, Fraction(17, 3))), rng.choice((None, 7, 17)),
                        rng.choice((None, 2, 4, 6)), obj)
                expected = exhaustive(groups, *args)
                with self.subTest(case=run, objective=obj):
                    if expected is None:
                        with self.assertRaises(ValueError):
                            solve(unit, groups, Slots(), *args)
                    else:
                        rate, choice, placed = solve(unit, groups, Slots(), *args)
                        self.assertEqual((-rate, choice.primary, choice.buildings, choice.footprint,
                                          choice.placements), expected)
                        self.assertEqual(len({p for _, p in placed}), len(placed))
                        self.assertEqual([t for t, n in choice.runs for _ in range(n)],
                                         [t for t, _ in placed])
                        covered = [i for t, _ in choice.runs for i in t.recipe_ids]
                        self.assertCountEqual(covered, unit.recipe_ids)

    def test_geometry_limits_rate_even_without_user_caps(self):
        p = plan(1201, 1, RESEARCH["late"])
        # Fastest per-stamp layout only fits in one slot. Two copies of a
        # medium design beat it, but a third won't fit. A zero-hub alternative
        # cannot satisfy station return even if the footprint oracle allows it.
        fast = tile((5,), 1, 10, 4, 100, 4)
        medium = tile((5,), 6, 6, 3, 90, 3)
        loose = tile((5,), 15, 999, 2, 10, 1, stations=0)
        groups = [((0,), Fraction(1), Family([fast, medium, loose]))]
        for bound in (None, 10**50):
            rate, choice, _ = solve(p, groups, Slots(), None, None, bound, bound, "throughput")
            self.assertEqual((rate, choice.runs), (12, ((medium, 2),)))
        with self.assertRaisesRegex(ValueError, "pizza"):
            solve(p, groups, Slots(), Fraction(13), None, None, None, "buildings")

    def test_cache_normalizes_demands_without_reusing_resource_caps(self):
        class Counted(Slots):
            def __init__(self):
                self.allocations = {}
                self.calls = 0

            def fill(self, tile, limit):
                self.calls += 1
                return super().fill(tile, limit)

        p = plan(1201, 1, RESEARCH["all"])
        placer = Counted()
        family = Family([tile((5,), 15, 2, 3, 90, 3)])
        # A graph with double the demand per final item can reuse the same
        # measured hardware, but should report exactly half the throughput.
        def run(demand, budget=None):
            return solve(p, [((0,), Fraction(demand), family)], placer,
                         None, None, budget, None, "throughput")[0]

        self.assertEqual(run(1), 8)
        self.assertEqual(run(2), 4)
        self.assertEqual(placer.calls, 1)
        self.assertEqual(run(2, 3), 1)
        self.assertEqual(placer.calls, 2)

    def test_residual_fill_honors_all_caps_and_the_selected_service(self):
        class Extension(Slots):
            def extend(self, placements, tile, limit):
                occupied = {j for _, j in placements}
                return tuple((tile, j) for j in range(self.max_stamps)
                             if j not in occupied and tile.variant & 1 << j)[:limit]

        p = plan(1201, 1, RESEARCH["all"])
        main = replace(tile((5,), 1, 10, 40, 50, 60), delivery="ils")
        extra = replace(tile((5,), 6, 4, 20, 30, 20), delivery="ils")
        wrong = replace(tile((5,), 8, 9, 15, 30, 15), delivery="box")
        groups = [((0,), Fraction(1), Family([main, extra, wrong]))]
        for budget, stations, cap, expected, used in ((None, None, None, 18, 3), (60, None, None, 14, 2),
                                                      (None, 1, None, 10, 1), (None, None, 12, 12, 2)):
            rate, choice, placed = solve(p, groups, Extension(), None, cap, budget, stations, "throughput")
            self.assertEqual((rate, len(placed), choice.stations), (expected, used, used))
            self.assertTrue(all(t.delivery == "ils" for t, _ in placed))
            self.assertEqual(choice.buildings, sum(t.buildings for t, _ in placed))
            self.assertEqual(len({slot for _, slot in placed}), used)

    def test_equal_rate_prefers_reuse_before_area(self):
        unit = plan(1201, 1, RESEARCH["all"])
        box = replace(tile((5,), 1, 50, 30, 64, 4), auto_feeds=SprayFeeds(boxes=1))
        reuse = replace(tile((5,), 2, 50, 35, 64, 8), auto_feeds=SprayFeeds(reused=1))
        groups = [((0,), Fraction(1), Family([box, reuse]))]
        rate, choice, _ = solve(unit, groups, Slots(), None, Fraction(30), None, None, "throughput")
        self.assertEqual((rate, choice.runs), (30, ((reuse, 1),)))
        _, choice, _ = solve(unit, groups, Slots(), None, None, 30, None, "throughput")
        self.assertEqual(choice.runs, ((box, 1),))
