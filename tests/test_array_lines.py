from collections import Counter, defaultdict
from fractions import Fraction
from itertools import permutations
from math import hypot
import unittest

from dsp.array_lines import options
from dsp.catalog import MACHINES, RECIPES
from dsp.proliferation import Spray
from dsp.upgrades import Upgrades
from dsp.wiring import belt_path


_ALL = Upgrades(6, 3, 6)


def lines(recipe, machine, *, sorter=2014, spray=None, upgrades=_ALL, height=None):
    return list(options(RECIPES[recipe], MACHINES[machine], MACHINES[2003], MACHINES[sorter],
                        "ils", spray=spray, upgrades=upgrades, max_lab_height=height))


def stamp(recipe, line, direction):
    # A short, straight approach stands in for the station fan-out.
    buildings = []
    indices = []
    for item, y, end in zip(line.items, line.ys, line.ends, strict=True):
        demand = item in recipe.inputs
        xs = range(-2, end + 1) if demand else range(end, -3, -1)
        path = [(direction * u, direction * y, 0) for u in xs]
        first, _ = belt_path(buildings, MACHINES[2003], path, item, demand)
        indices.append({u: first + i for i, u in enumerate(xs)})
    line.append_to(buildings, 0, 0, direction, tuple(indices))
    return buildings, {idx: item for item, mapping in zip(line.items, indices) for idx in mapping.values()}


class ArrayLineTests(unittest.TestCase):
    def test_saturation_and_width_bound(self):
        arm = lines(51, 2318)[-1]
        self.assertEqual((arm.count, arm.capacity), (60, 3600))
        self.assertEqual(arm.width, 122)
        # Extra products do not bypass the two component belts.
        sprayed = lines(51, 2318, spray=Spray(3, "extra", "belt"))[-1]
        self.assertEqual((sprayed.count, sprayed.capacity), (60, 3600))
        self.assertNotIn(2313, sprayed.counts)  # station head owns coaters
        self.assertEqual(lines(1, 2302)[-1].count, 120)
        self.assertEqual(lines(1, 2319)[-1].capacity, 7200)
        slow = lines(51, 2305)[-1]
        self.assertEqual(slow.width, 200)
        self.assertEqual(slow.capacity, slow.count * 30)
        self.assertFalse(lines(75, 2901))  # six inputs use the other lab layout

    def test_duplicate_belts_serve_distinct_banks(self):
        # A double ore feed supplies 2:1 graphite. The central output is
        # shared, and each bank can access only its own outer input belt.
        arms = lines(17, 2319)
        ordinary = [arm for arm in arms if len(arm.items) == 2]
        split = [arm for arm in arms if len(arm.items) == 3]
        self.assertEqual(ordinary[-1].capacity, 3600)
        self.assertEqual(split[-1].capacity, 7200)
        self.assertEqual(split[-1].items, (1006, 1109, 1006))
        self.assertEqual(split[-1].count, 80)
        # For 1 -> 1.25 the repeated belt must instead be the product.
        reverse = lines(1, 2319, spray=Spray(3, "extra", "box"))[-1]
        self.assertEqual(reverse.items, (1101, 1001, 1101))
        self.assertEqual(reverse.capacity, 7200)

    def test_coproducts_need_separate_unloading_arms(self):
        # Fire ice gives two graphene and one hydrogen, or 2.5 and 1.25
        # with Mk.III bonus. The yellow output sorters handle 90/min and
        # 45/min, limiting this plant to 36 cycles even with stacked inputs.
        line = lines(32, 2317, sorter=2011, spray=Spray(3, "extra", "belt"))[0]
        self.assertEqual(line.capacity, 36)
        bs, _ = stamp(RECIPES[32], line, -1)
        filters = {b.filter_id for b in bs if b.item == 2011 and b.filter_id}
        self.assertEqual(filters, set(RECIPES[32].outputs))
        self.assertEqual(len(lines(16, 2308)), 25)
        self.assertFalse(lines(24, 2309))  # four-belt chemical bank not supported

    def test_arm_permutation_and_odd_bank_balance(self):
        # Independent permutation oracle at low sorter speed, with and
        # without station stack research. Far arms swap on opposing sides.
        recipe = RECIPES[51]
        amounts = recipe.inputs | recipe.outputs
        for level in (0, 1, 3):
            up = Upgrades(station_stacking=level)
            for line in lines(51, 2318, sorter=2011, upgrades=up)[:5]:
                def maximum(order):
                    return sum(min(60, *(Fraction(90) * (level + 1 if i in recipe.inputs else 1)
                                         / (amounts[i] * reach) for i, reach in zip(order, spans)))
                               for spans in ((3, 2, 1) if j % 2 == 0 else (1, 2, 3)
                                             for j in range(line.count)))
                self.assertEqual(line.capacity, max(map(maximum, permutations(amounts))))
                self.assertEqual(line.capacity, maximum(line.items))

    def test_towers_and_contact_geometry_in_both_directions(self):
        for rid, mid in ((1, 2302), (17, 2319), (5, 2305), (51, 2318), (66, 2319),
                         (97, 2318), (9, 2902), (18, 2901), (16, 2308), (23, 2309),
                         (32, 2317), (35, 2317)):
            arms = lines(rid, mid, height=5)
            for arm in (arms[0], arms[3], arms[-1]):
                for d in (1, -1):
                    with self.subTest(recipe=rid, count=arm.count, direction=d):
                        self.check_contacts(RECIPES[rid], mid, arm, d)

    def check_contacts(self, recipe, mid, arm, direction):
        bs, cargo = stamp(recipe, arm, direction)
        bill = Counter(b.item for b in bs if b.item != 2003)
        self.assertEqual(bill, arm.counts)
        self.assertEqual(bill[mid], arm.count)
        poles = [b for b in bs if b.item == 2201]
        self.assertLessEqual(direction * poles[0].x, 4)
        for p, q in zip(poles, poles[1:]):
            self.assertTrue(3 <= abs(p.x - q.x) <= 17)
        sockets = defaultdict(dict)
        for b in bs:
            if b.item not in (2003, 2201):
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
            if b.item == mid:
                yaw = 90 if mid == 2308 else 0
                self.assertEqual(b.yaw, yaw if direction == 1 else yaw + 180)
            if b.item == mid and b.z:
                parent = bs[b.input]
                self.assertEqual((b.x, b.y, b.z, b.recipe),
                                 (parent.x, parent.y, parent.z + 3, parent.recipe))
            if b.item != 2014:
                continue
            inbound = b.input in cargo
            machine, belt = (b.output, b.input) if inbound else (b.input, b.output)
            self.assertEqual((bs[machine].item, bs[machine].z), (mid, 0))
            self.assertEqual(b.filter_id, 0 if inbound else cargo[belt])
            slot = b.output_to_slot if inbound else b.input_from_slot
            self.assertNotIn(slot, sockets[machine])
            sockets[machine][slot] = cargo[belt]
            self.assertEqual(b.params, (round(abs(b.y - b.y2)),))
            self.assertEqual(b.yaw, 0 if b.y2 > b.y else 180)
            steps = round((b.x - bs[belt].x) * (20 if bs[belt].yaw == 90 else -20))
            self.assertEqual(b.input_offset if inbound else b.output_offset, steps)
        self.assertEqual(len(sockets), len(arm.lab_layers) or arm.count)
        if arm.lab_layers:
            self.assertEqual(sum(arm.lab_layers), arm.count)
            self.assertLessEqual(max(arm.lab_layers), 5)
        for used in sockets.values():
            self.assertCountEqual(used.values(), recipe.inputs | recipe.outputs)
