from collections import Counter
from fractions import Fraction
from math import hypot
import unittest

from dsp.catalog import MACHINES, RECIPES
from dsp.layout import capacity, estimate, loads, row
from dsp.proliferation import Spray


class CoatedRowTests(unittest.TestCase):
    def test_machine_output_belt_and_sorter_are_distinct_limits(self):
        mk1 = Spray(1, "speed", "belt")
        mk3 = Spray(3, "extra", "belt")
        # Mk.I assembler: base 45 cycles/min plus 25% speed.
        self.assertEqual(capacity(RECIPES[5], MACHINES[2303], MACHINES[2001], MACHINES[2013],
                                  "none", 1, spray=mk1), Fraction(225, 4))
        # The output belt can drain only 360 ingots/min at 1.25 per cycle.
        self.assertEqual(capacity(RECIPES[1], MACHINES[2302], MACHINES[2001], MACHINES[2013],
                                  "ils", 8, spray=mk3), 288)
        # 2.5 circuit boards per cycle and a single 90/min unloading arm.
        self.assertEqual(capacity(RECIPES[50], MACHINES[2305], MACHINES[2003], MACHINES[2011],
                                  "pls", 1, spray=mk3), 36)
        self.assertEqual(loads(RECIPES[16], mk3), {1007: 2, 1120: Fraction(5, 4), 1114: Fraction(5, 2)})
        with self.assertRaisesRegex(ValueError, "speedup only"):
            loads(RECIPES[74], mk3)

    def test_delivery_sorter_limits_throughput_at_net_sprays_per_unit(self):
        inputs = RECIPES[50], MACHINES[2305], MACHINES[2003], MACHINES[2011], "ils", 25
        # A single 90/min box sorter, three sprayed inputs per cycle. Mk.II
        # supplies 24 sprays, or 27 net after self-feeding its own coater.
        for self_spray, limit in ((False, 720), (True, 810)):
            spray = Spray(2, "speed", "box", self_spray)
            self.assertEqual(capacity(*inputs, spray=spray), limit)
        self.assertEqual(capacity(*inputs, spray=Spray(2, "speed", "belt")), 900)

    def test_spare_storage_reused_without_overwriting_cargo_slots(self):
        # Recipe 107 also consumes the spray item as an ordinary ingredient.
        # Both its cargo belt and elevated supply need the same demand slot.
        spray = Spray(1, "extra", "pls")
        for recipe in (50, 107):
            tile = row(RECIPES[recipe], MACHINES[2305], MACHINES[2003], MACHINES[2013],
                       "pls", 1, spray=spray)
            self.assertEqual(tile.counts[2103], 1)
            hub = tile.buildings[0]
            self.assertEqual(hub.params[:24:6].count(spray.item), 1)
            feeds = [b for b in tile.buildings if b.input == 0 and b.params == (spray.item, 0)]
            self.assertEqual(len(feeds), 2 if recipe == 107 else 1)
            self.assertIn(2, [b.input_from_slot for b in feeds])
            for b in feeds:
                port = 192 + b.input_from_slot * 4
                self.assertEqual(hub.params[port], 1)
                slot = 6 * (hub.params[port + 1] - 1)
                self.assertEqual(hub.params[slot:slot + 2], (spray.item, 2))
        # Give spray its own station if storage is full or the factory supplies
        # (rather than demands) this proliferator item.
        for recipe in (7, 106):
            tile = row(RECIPES[recipe], MACHINES[2305], MACHINES[2003], MACHINES[2013],
                       "pls", 1, spray=spray)
            self.assertEqual(tile.counts[2103], 2)

    def test_physical_coating_all_frames_and_sources(self):
        for recipe_id in (1, 9, 10, 16, 24, 39, 50, 74, 75, 104):
            recipe = RECIPES[recipe_id]
            machine = next(m for m in MACHINES.values() if m.kind == recipe.kind)
            for station in ("none", "pls", "ils"):
                args = recipe, machine, MACHINES[2003], MACHINES[2013], station, 2
                for source in ("belt", "box", "pls", "ils"):
                    for feedback in (False, True):
                        mode = "extra" if recipe.productive and not feedback else "speed"
                        spray = Spray(3, mode, source, feedback)
                        with self.subTest(recipe=recipe_id, station=station, spray=spray):
                            tile = row(*args, spray=spray)
                            score = estimate(*args, spray=spray)
                            self.assertEqual(score.counts, Counter(b.item for b in tile.buildings))
                            self.assertEqual((tile.width, tile.height, tile.capacity),
                                             (score.width, score.height, score.capacity))
                            self.assertEqual(tile.counts[2313], len(recipe.inputs) + int(feedback))
                            self.assertEqual(sum("spray belt input" in p for p in tile.ports),
                                             int(source == "belt"))
                            self.check_geometry(tile, recipe, spray)

    def check_geometry(self, tile, recipe, spray):
        bs = tile.buildings
        poles = [b for b in bs if b.item == 2201]
        belts = {i for i, b in enumerate(bs) if b.item == 2003}
        positions = {(bs[i].x, bs[i].y, bs[i].z): i for i in belts}
        self.assertEqual(len(positions), len(belts))
        upstream = {bs[i].output: i for i in belts if bs[i].output in belts}
        coated = set()
        for b in bs:
            self.assertTrue(0 <= b.x < tile.width and 0 <= b.y < tile.height)
            if b.item not in (2003, 2101, 2201):
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
            if b.recipe:
                speed = int(spray.mode == "speed")
                self.assertEqual(b.params, (1, speed) if recipe.kind == "lab" else (speed,))
            if b.item != 2313:
                continue
            # Both the cargo and elevated supply must physically pass through
            # the coater. The cargo path needs two straight tiles each side.
            self.assertIn(b.yaw, (90, 270))
            sign = 1 if b.yaw == 90 else -1
            i = positions[b.x - sign * 2, b.y, 0]
            for offset in range(-2, 3):
                self.assertEqual(i, positions[b.x + sign * offset, b.y, 0])
                self.assertEqual(bs[i].yaw, b.yaw)
                i = bs[i].output
            upper = positions[b.x - sign, b.y, 1]
            self.assertIn(bs[upper].yaw, (0, 180))
            coated.add(positions[b.x, b.y, 0])

        # Trace all machine feeds backwards through their own coater to a
        # labelled belt end. No sorter may collect cargo before the coater.
        fed = Counter()
        for arm in bs:
            if arm.item != 2013 or not bs[arm.output].recipe:
                continue
            i = arm.input
            path = {i}
            while i in upstream:
                i = upstream[i]
                self.assertNotIn(i, path)
                path.add(i)
            self.assertEqual(len(path & coated), 1)
            fed[arm.output, bs[i].params[0]] += 1
        expected = Counter((i, item) for i, machine in enumerate(bs) if machine.recipe
                           for item in recipe.inputs)
        self.assertEqual(fed, expected)
