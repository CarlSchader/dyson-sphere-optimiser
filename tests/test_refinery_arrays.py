"""Integrated feedback stamps, independent of the optimizer's recipe selection."""

from collections import Counter
from fractions import Fraction
from itertools import product
from math import hypot
import unittest

from dsp.catalog import MACHINES, RECIPES
from dsp.chain import Stage
from dsp.compactness import measure
from dsp.proliferation import Spray
from dsp.refinery import candidates
from dsp.upgrades import Upgrades
from tests.test_spatial import decode


ALL = Upgrades(6, 3, 6)


def choices(rid=58, *, station="ils", sorter=2014, spray=None, **kwargs):
    stage = Stage(RECIPES[rid], Fraction(1), spray)
    return candidates(stage, MACHINES[2308], MACHINES[2003], MACHINES[sorter], station,
                      upgrades=ALL, multi=True, **kwargs)


class RefineryArrayTests(unittest.TestCase):
    def test_actual_station_and_loose_endpoints(self):
        for rid, station, startup in product((58, 121), ("none", "pls", "ils"),
                                             ("manual", "station", "belt")):
            if station == "none" and startup == "station":
                continue
            with self.subTest(recipe=rid, station=station, startup=startup):
                arms = 1 if station == "none" else (3 if startup == "station" else 4)
                c = next(c for c in choices(rid, station=station, startup=startup)
                         if c.arms == arms and c.count == 3 * arms)
                row = c.row()
                self.assertEqual(row.capacity, arms * 45)
                self.assertEqual(c.estimate.counts, Counter(b.item for b in row.buildings))
                self.assertEqual(row.counts[2020], arms * (1 + int(startup != "manual")))
                self.assertEqual(sum(s.startswith("startup belt input ") for s in row.ports),
                                 arms if startup == "belt" else 0)
                if station == "none":
                    self.assertEqual(sum(s.startswith("west ") for s in row.ports), 3)
                else:
                    self.check_ports(decode(row), rid, arms, startup)

    def check_ports(self, bs, rid, arms, startup):
        stage = Stage(RECIPES[rid], Fraction(1))
        loop = stage.feedback.item
        hub = bs[0]
        self.assertIn(hub.item, (2103, 2104))
        self.assertEqual(hub.params[328], 4)
        modes = dict(zip(hub.params[:30:6], hub.params[1:30:6]))
        self.assertEqual(modes[loop], 1)  # supply only, even when temporarily seeding
        duties = {}
        for b in bs:
            if b.item != 2003 or 0 not in (b.input, b.output):
                continue
            outgoing = b.input == 0
            port = b.input_from_slot if outgoing else b.output_to_slot
            item = b.params[0]
            self.assertNotIn(port, duties)
            duties[port] = item, outgoing
            field = 192 + 4 * port
            self.assertEqual(hub.params[field], 1 if outgoing else 2)
            if outgoing:
                self.assertEqual(hub.params[6 * (hub.params[field + 1] - 1)], item)
                if item == loop:
                    self.assertEqual(startup, "station")
                    # A seed must terminate at the secondary input of the
                    # merger, not at the gross discharge/overflow splitter.
                    while bs[b.output].item == 2003:
                        b = bs[b.output]
                    merge = bs[b.output]
                    self.assertEqual(merge.item, 2020)
                    self.assertEqual(merge.params[b.output_to_slot], 0)
                    self.assertEqual(merge.params[0], 1)
        expected = Counter({(item, True): arms for item in stage.inputs})
        expected.update({(item, False): arms for item in stage.outputs})
        if startup == "station":
            expected[loop, True] = arms
        self.assertEqual(Counter(duties.values()), expected)
        self.assertEqual(len(duties), 12)

    def test_folded_full_output_and_repeat_pitch(self):
        winner = max(choices(), key=lambda c: c.estimate.capacity)
        self.assertEqual((winner.arms, winner.count, winner.estimate.capacity), (4, 296, 4440))
        original = winner.row()
        alternatives = list(winner.compact_rows())
        folded = min(alternatives, key=lambda row: measure(row).area)
        self.assertLess(measure(folded).empty, measure(original).empty)
        self.assertEqual((folded.width, folded.height), (254, 64))
        self.assertEqual(folded.capacity, original.capacity)
        self.assertEqual(folded.counts, Counter(b.item for b in folded.buildings))
        self.assertEqual(folded.counts[2308], 296)
        self.assertEqual(folded.counts[2020], 4)
        self.assertEqual(folded.counts[2104], 1)
        self.check_ports(decode(folded), 58, 4, "manual")
        bs = folded.buildings
        self.assertEqual(Counter(b.yaw for b in bs if b.recipe), {90: 148, 270: 148})
        self.assertTrue(all(0 <= b.x < folded.width and 0 <= b.y < folded.height for b in bs))
        cells = {(b.x, b.y) for b in bs if b.item == 2003}
        self.assertTrue(cells.isdisjoint((x, y + folded.height) for x, y in cells))

    def test_painted_arms_include_recycle_but_exclude_starter_and_gross(self):
        for rid, target in product((58, 121), ("inputs", "outputs", "both")):
            spray = Spray(3, "off" if target == "outputs" else "speed", "belt", target=target)
            selected = next(c for c in choices(rid, startup="station", spray=spray)
                            if c.arms == 3 and c.count == 12)
            for row in [selected.row(), *selected.compact_rows()]:
                self.assertEqual(row.capacity, selected.estimate.capacity)
                stage = Stage(RECIPES[rid], Fraction(1), spray)
                # Input recoaters see the actual machine unload height, not
                # the nominal output stack of the station sending the seed.
                recycle = int(target != "outputs")
                exported = len(stage.outputs) if target != "inputs" else 0
                self.assertEqual(row.output_coaters, 3 * (recycle + exported))
                bs = row.buildings
                poles = [b for b in bs if b.item == 2201]
                pickup = {(b.x, b.y, b.z) for b in bs if b.item == 2003}
                coated = set()
                for b in (b for b in bs if b.item == 2313):
                    self.assertIn((b.x - 1, b.y, 1), pickup)
                    self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
                    coated.add((b.x, b.y))
                belts = {i for i, b in enumerate(bs) if b.item == 2003}
                for i in belts - {bs[k].output for k in belts}:
                    first, taps = bs[i], 0
                    while i in belts:
                        b = bs[i]
                        taps += int(not b.z and (b.x, b.y) in coated)
                        i = b.output
                    if i >= 0 and bs[i].item == 2020:
                        self.assertEqual(taps, 0)  # gross, bridge or starter
                    elif first.input >= 0 and bs[first.input].item == 2020:
                        self.assertEqual(taps, int(target == "both" or
                                                  target == ("outputs" if i == 0 else "inputs")))

    def test_paste_and_single_shared_source_caps(self):
        spray = Spray(1, "speed", "box", target="both")
        opts = list(choices(sorter=2011, spray=spray))
        # One depot provides at most 90 cans/min at 12 charges per can,
        # paying five per craft across the entire stamp, not per arm.
        self.assertEqual(max(c.estimate.capacity for c in opts), 216)
        self.assertTrue(all(c.estimate.counts[2101] == 1 for c in opts))
        limited = list(choices(121, startup="belt", limit=150))
        self.assertTrue(limited)
        self.assertTrue(all(len(c.row().buildings) <= 150 for c in limited))
        self.assertFalse(list(choices(limit=1)))
