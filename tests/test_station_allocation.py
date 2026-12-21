"""Independent integer placement oracles for the station-limited factory solver."""

import random
import unittest
from fractions import Fraction as F

from dsp.allocation import Factory, Family, Tile
from dsp.catalog import MACHINES, RESEARCH
from dsp.chain import plan


def stamp(ids, capacity, buildings, stations, area, power=10):
    return Tile(MACHINES[2303], MACHINES[2012], 1, F(capacity), buildings, area, power, ids, stations=stations)


def enumerate_factories(groups, nstages, station_limit, budget):
    """Enumerate physical stamps, not solver frontiers, breakpoints or forest logic.

    Take the first uncovered stage; try every group containing it that does not
    overlap any placed stage, every concrete tile and every integer repeat count.
    """
    def recurse(remaining, available, rate, ns, size, area, power, placements):
        if not remaining:
            yield rate, ns, size, area, power, placements
            return
        first = min(remaining)
        for indices, demand, family in groups:
            if first not in indices or not remaining.issuperset(indices):
                continue
            for t in family.tiles:
                if t.stations == 0:
                    continue
                for count in range(1, available // t.stations + 1):
                    nb = size + count * t.buildings
                    if budget is not None and nb > budget:
                        break
                    possible = count * t.capacity / demand
                    yield from recurse(remaining.difference(indices), available - count * t.stations,
                                       possible if rate is None else min(rate, possible), ns + count * t.stations,
                                       nb, area + count * t.footprint, power + count * t.power, placements + count)

    return recurse(set(range(nstages)), station_limit, None, 0, 0, 0, 0, 0)


class StationAllocationTests(unittest.TestCase):
    def test_single_hub_vs_repeats_and_ties(self):
        unit = plan(1101, 1, RESEARCH['all'])
        ids = unit.recipe_ids
        family = Family([stamp(ids, 30, 8, 1, 4), stamp(ids, 60, 21, 2, 7),
                         stamp(ids, 60, 20, 2, 7), stamp(ids, 10000, 1, 0, 1)])
        factory = Factory(unit, [((0,), F(1), family)])
        self.assertEqual(factory.max_rate(None, None, 1), 30)
        self.assertEqual(factory.max_rate(None, None, 2), 60)
        self.assertEqual(factory.max_rate(16, None, 2), 60)
        self.assertEqual(factory.max_rate(None, F(521, 9), 2), F(521, 9))  # non-breakpoint supply cap
        compact = factory.choose(60, 'throughput', None, 2)
        self.assertEqual((compact.footprint, compact.buildings, compact.stations, compact.placements), (7, 20, 2, 1))
        tight = factory.choose(60, 'throughput', 16, 2)
        self.assertEqual((tight.footprint, tight.buildings, tight.stations, tight.placements), (8, 16, 2, 2))
        self.assertEqual(factory.choose(60, 'buildings', None, 2).buildings, 16)
        self.assertEqual(factory.choose(60, 'throughput', None).buildings, 1)  # original uncapped objective
        with self.assertRaisesRegex(ValueError, 'station'):
            factory.choose(61, 'throughput', None, 2)

    def test_two_constraints_can_reject_both_single_resource_winners(self):
        unit = plan(1201, 1, RESEARCH['all'], inputs='raw')
        groups = [((i,), F(1), Family([stamp((rid,), 1, 12, 1, 3), stamp((rid,), 1, 8, 3, 1)]))
                  for i, rid in enumerate(unit.recipe_ids)]
        factory = Factory(unit, groups)
        # One stamp of each type is necessary. Neither choosing the fewest
        # stations nor the fewest buildings independently finds a feasible plan.
        self.assertEqual(factory.max_rate(20, None, 4), 1)
        result = factory.choose(1, 'throughput', 20, 4)
        self.assertEqual((result.primary, result.footprint, result.stations, result.buildings), (4, 4, 4, 20))
        self.assertEqual(sorted(t.stations for t, _ in result.runs), [1, 3])
        for budget, limit in ((19, 4), (20, 3)):
            with self.assertRaisesRegex(ValueError, 'station.*building budget'):
                factory.max_rate(budget, None, limit)

    def test_exhaustive_overlapping_partitions_and_every_repeat(self):
        unit = plan(1303, 1, RESEARCH['all'], inputs='raw')
        self.assertEqual(unit.recipe_ids, (1, 3, 59, 50, 53, 51))
        # Circuit Boards may be hidden by the Processor; iron may alternatively
        # be hidden by boards. A merge cannot overlap another merge. Copper is
        # not exclusive: even the cheapest combined branches must also pay for it.
        sets = [(i,) for i in range(6)] + [(0, 3), (2, 4), (3, 5), (4, 5),
                                             (0, 3, 5), (2, 4, 5), (3, 4, 5)]
        for seed in (7, 31, 83):
            rng = random.Random(seed)
            groups = []
            for indices in sets:
                ids = tuple(unit.recipe_ids[i] for i in indices)
                tiles = [stamp(ids, F(rng.randrange(1, 6), rng.randrange(1, 5)), rng.randrange(3, 10),
                               rng.randrange(1, 4), rng.randrange(1, 9), F(rng.randrange(2, 15), 2))
                         for _ in range(2)]
                groups.append((indices, F(rng.randrange(1, 5), 2), Family(tiles)))
            factory = Factory(unit, groups)
            for stations, budget, cap in ((3, None, None), (6, None, None), (9, 32, None),
                                          (8, None, F(5, 9)), (9, 24, F(47, 19))):
                factory_states = list(enumerate_factories(groups, 6, stations, budget))
                with self.subTest(seed=seed, stations=stations, budget=budget, cap=cap):
                    if not factory_states:
                        with self.assertRaisesRegex(ValueError, 'station'):
                            factory.max_rate(budget, cap, stations)
                        continue
                    optimum = max(row[0] for row in factory_states)
                    if cap is not None:
                        optimum = min(optimum, cap)
                    self.assertEqual(factory.max_rate(budget, cap, stations), optimum)
                    for rate in (optimum, optimum / 3):
                        for objective in ('throughput', 'buildings', 'footprint', 'power'):
                            expected = min(({'buildings': size, 'power': kw}.get(objective, area), size, area, n)
                                           for actual, _, size, area, kw, n in factory_states if actual >= rate)
                            chosen = factory.choose(rate, objective, budget, stations)
                            self.assertEqual((chosen.primary, chosen.buildings, chosen.footprint, chosen.placements),
                                             expected)
                            self.assertEqual(chosen.stations, sum(t.stations * n for t, n in chosen.runs))
                            self.assertLessEqual(chosen.stations, stations)
                            ids = [rid for t, _ in chosen.runs for rid in t.recipe_ids]
                            self.assertCountEqual(ids, unit.recipe_ids)

    def test_huge_sparse_caps_and_non_lattice_breakpoint(self):
        unit = plan(1301, 1, RESEARCH['all'], inputs='raw')
        groups = [((i,), F(1), Family([stamp((rid,), F(1, den), 4, 1, 2)]))
                  for i, (rid, den) in enumerate(zip(unit.recipe_ids, (13, 17, 19), strict=True))]
        factory = Factory(unit, groups)
        # Denominators have LCM larger than 19². The optimum is not on the
        # solver's auxiliary search grid; it must return the exact fraction.
        whole = 10 ** 60
        limit = 49 * whole + 4
        for budget in (None, 4 * limit):
            rate = factory.max_rate(budget, None, limit)
            self.assertEqual(rate, whole + F(1, 17))
            allocation = factory.choose(rate, 'throughput', budget, limit)
            self.assertEqual((allocation.stations, allocation.buildings), (limit, 4 * limit))
            self.assertEqual(len(allocation.runs), 3)  # never materialize all repetitions
            with self.assertRaisesRegex(ValueError, 'station'):
                factory.choose(rate + F(1, 10 ** 55), 'throughput', budget, limit)

    def test_zero_station_tiles_and_invalid_limits(self):
        unit = plan(1101, 1, RESEARCH['all'])
        factory = Factory(unit, [((0,), F(1), Family([stamp(unit.recipe_ids, 1, 9, 0, 4)]))])
        for value in (0, -1, True, 1.0, 2 ** 256):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'station'):
                factory.max_rate(None, None, value)
        with self.assertRaisesRegex(ValueError, 'station-connected'):
            factory.max_rate(50, F(1), 10)
        with self.assertRaisesRegex(ValueError, 'station-connected'):
            factory.choose(F(1), 'throughput', None, 10)
