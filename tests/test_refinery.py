from collections import Counter, defaultdict
from fractions import Fraction
from itertools import islice
from math import hypot
import unittest

from dsp.catalog import MACHINES, RECIPES
from dsp.chain import Stage
from dsp.proliferation import Spray
from dsp.refinery import banks
from dsp.upgrades import Upgrades
from dsp.wiring import belt_path


_ALL = Upgrades(6, 3, 6)


def choices(rid, *, spray=None, sorter=2014, belt=2003, station="ils", **kwargs):
    stage = Stage(RECIPES[rid], Fraction(1), spray)
    return banks(stage, MACHINES[2308], MACHINES[belt], MACHINES[sorter], station,
                 upgrades=_ALL, **kwargs)


def stamp(bank, direction):
    """Simulate the host's interface, with free edges instead of a station."""
    buildings = []
    external = []
    for points, item, demand in zip(bank.paths, bank.items, bank.demand, strict=True):
        route = [(direction * u, direction * v, z) for u, v, z in points]
        if not demand:
            route.reverse()
        start, _ = belt_path(buildings, MACHINES[2003], route, item, demand)
        ids = tuple(range(start, start + len(route)))
        external.append(ids if demand else ids[::-1])
    bank.append_to(buildings, 0, 0, direction, tuple(external))
    return buildings, external


class RefineryBankTests(unittest.TestCase):
    def test_split_before_overflow_seed_after_split(self):
        for rid in (58, 121):
            for startup in ("manual", "belt", "station"):
                for d in (-1, 1):
                    with self.subTest(recipe=rid, startup=startup, direction=d):
                        bank = next(islice(choices(rid, startup=startup), 3, None))
                        bs, paths = stamp(bank, d)
                        loop = bank._stage.feedback.item
                        splitters = [i for i, b in enumerate(bs) if b.item == 2020]
                        self.assertEqual(len(splitters), 1 + (startup != "manual"))
                        split = splitters[0]
                        before, after = defaultdict(list), defaultdict(list)
                        for i, b in enumerate(bs):
                            if b.item == 2003:
                                if b.output in splitters:
                                    before[b.output].append(i)
                                if b.input in splitters:
                                    after[b.input].append(i)
                        # The discharge belt is the *only* main-splitter inlet.
                        gross, = before[split]
                        self.assertEqual(len(after[split]), 2)
                        self.assertIn(paths[-1][-1], after[split])
                        self.assertEqual(bank.items[-1], loop)
                        self.assertFalse(bank.demand[-1])
                        self.assertEqual(bs[split].filter_id, 0)
                        overflow = bs[paths[-1][-1]]
                        self.assertEqual(bs[split].params[overflow.input_from_slot], 0)
                        priority, = [j for j in after[split] if j != paths[-1][-1]]
                        self.assertEqual(bs[split].params[bs[priority].input_from_slot], 1)
                        if startup != "manual":
                            merge = splitters[1]
                            seed = paths[bank.seed][-1]
                            self.assertEqual(bank.items[bank.seed], loop)
                            self.assertTrue(bank.demand[bank.seed])
                            self.assertIn(seed, before[merge])
                            self.assertEqual(bs[merge].params[bs[seed].output_to_slot], 0)
                            link = self.trace(bs, priority)
                            self.assertEqual(bs[link[-1]].output, merge)
                            self.assertEqual(bs[merge].params[bs[link[-1]].output_to_slot], 1)
                            returning, = after[merge]
                        else:
                            self.assertIsNone(bank.seed)
                            returning = priority
                        # Neither starter nor recycled items have a bypass to
                        # the overflow. Only a machine connects these chains.
                        incoming = self.trace(bs, returning)
                        self.assertEqual(bs[incoming[-1]].output, -1)
                        pickups = [b for b in bs if b.item == 2014 and b.input in incoming]
                        self.assertEqual(len(pickups), bank.count)
                        unloaders = [b for b in bs if b.item == 2014 and b.filter_id == loop]
                        self.assertEqual(len(unloaders), bank.count)
                        for b in unloaders:
                            self.assertEqual(self.trace(bs, b.output)[-1], gross)
                        if rid == 58:
                            coproduct = [b for b in bs if b.item == 2014 and b.filter_id == 1109]
                            self.assertEqual(len(coproduct), bank.count)
                            self.assertTrue(all(b.output in paths[0] for b in coproduct))

    def trace(self, buildings, start):
        chain = []
        i = start
        while i >= 0 and buildings[i].item == 2003:
            self.assertNotIn(i, chain)
            chain.append(i)
            i = buildings[i].output
        return chain

    def test_real_gross_and_arm_bottlenecks(self):
        # Three items must leave the machine for one export. Even with a
        # four-high station the yellow output belt with Mk.III arms is flat.
        for rid in (58, 121):
            flat = list(choices(rid, belt=2001, sorter=2013))[-1]
            stacked = list(choices(rid, belt=2001))[-1]
            self.assertEqual((flat.count, flat.capacity), (8, 120))
            self.assertEqual((stacked.count, stacked.capacity), (32, 480))
            fast = Spray(3, "speed", "belt")
            # The two-grid unloading arm has only 45 transfers per minute.
            self.assertEqual(next(choices(rid, sorter=2011, spray=fast)).capacity, 15)
            self.assertEqual(next(choices(rid, sorter=2013, spray=fast)).capacity, 30)
            output = Spray(3, "off", "belt", target="outputs")
            self.assertEqual(next(choices(rid, spray=output)).capacity, 15)

    def test_only_the_recycle_uses_an_internal_coater(self):
        for rid in (58, 121):
            for target in ("inputs", "outputs", "both"):
                spray = Spray(3, "off" if target == "outputs" else "speed", "belt", target=target)
                bank = next(choices(rid, spray=spray, startup="belt"))
                bs, _ = stamp(bank, 1)
                coats = [b for b in bs if b.item == 2313]
                self.assertEqual(len(coats), int(target != "outputs"))
                self.assertEqual(bank.output_coaters, len(coats))  # powered by the unloading stack
                if coats:
                    self.assertEqual((coats[0].x, coats[0].y, coats[0].yaw), (10, 2, 90))
                    merge = next(i for i, b in enumerate(bs) if b.item == 2020 and b.y == 2)
                    first, = [i for i, b in enumerate(bs) if b.input == merge]
                    returning = self.trace(bs, first)
                    self.assertIn((10, 2), [(bs[i].x, bs[i].y) for i in returning])
                    self.assertTrue(all(b.x > 12 for b in bs if b.item == 2014 and b.input in returning))

    def test_folds_preserve_every_contact_and_power(self):
        for rid in (58, 121):
            for dense in (False, True):
                shapes = [list(choices(rid, startup="belt", dense=dense, folds=n))[-1]
                          for n in (1, 2, 3)]
                self.assertEqual(len({(b.capacity, b.count) for b in shapes}), 1)
                self.assertGreater(shapes[0].width, shapes[1].width)
                self.assertGreater(shapes[1].width, shapes[2].width)
                for bank in shapes:
                    bs, _ = stamp(bank, 1)
                    actual = Counter(b.item for b in bs)
                    actual[2003] -= sum(map(len, bank.paths))
                    self.assertEqual(actual, bank.counts)
                    self.assertEqual(actual[2014], 4 * bank.count)
                    for b in bs:
                        self.assertTrue(0 <= b.x < bank.width and bank.bottom <= b.y < bank.top)
                        if b.item == 2014:
                            self.assertEqual(b.params, (round(abs(b.y - b.y2)),))
                            target = bs[b.input] if bs[b.input].item == 2003 else bs[b.output]
                            self.assertIn(target.yaw, (90, 270))
                        if b.item in (2308, 2014):
                            self.assertLessEqual(min(hypot(b.x - x, b.y - y)
                                                     for x, y in bank.towers), 8.34)

    def test_compact_lookup_matches_full_enumeration(self):
        for runs in (1, 2, 3):
            options = dict(dense=True, folds=runs, startup="station")
            all_banks = list(choices(58, **options))
            for selected in (all_banks[0], all_banks[11], all_banks[-1]):
                self.assertEqual([selected], list(choices(58, length=selected.count, **options)))
        self.assertFalse(list(choices(121, length=3, folds=3)))
        self.assertFalse(list(choices(121, length=75, dense=True)))
        self.assertFalse(list(choices(121, length=9, belt=2001, sorter=2013)))

    def test_reject_invalid_geometry(self):
        self.assertFalse(list(choices(16)))  # no overlap in standard refining
        for kwargs in ({"startup": "station", "station": "none"}, {"startup": "infinite"},
                       {"folds": 0}, {"folds": True}, {"folds": 4}, {"length": 0}):
            with self.assertRaises(ValueError):
                next(choices(58, **kwargs))
