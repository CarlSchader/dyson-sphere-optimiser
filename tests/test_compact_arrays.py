from collections import Counter, defaultdict
from fractions import Fraction
from math import hypot
import unittest

from dsp import compact_arrays
from dsp.catalog import RECIPES
from dsp.codec import bounds
from dsp.proliferation import Spray
from tests.test_arrays import ALL, best, options
from tests.test_spatial import decode


def folded(base, warpers="auto"):
    return list(compact_arrays.candidates(base, warpers=warpers, upgrades=ALL))


class CompactArrayTests(unittest.TestCase):
    def test_real_square_with_both_directions_of_cargo(self):
        for target, effect, coaters, cans in (("both", "extra", 12, Fraction(975, 2)),
                                              ("inputs", "extra", 9, 450),
                                              ("outputs", "off", 3, 30)):
            with self.subTest(target=target):
                spray = Spray(3, effect, "belt", target=target)
                base = best(28, 2305, spray=spray, warpers="auto")
                self.assertEqual(base.estimate.capacity, 1800)
                self.assertEqual(spray.per_cycle(RECIPES[28]) * base.estimate.capacity, cans)
                rows = folded(base)
                self.assertTrue(any(bounds(t.buildings)[2:] == (80, 42) for t in rows))
                tile = next(t for t in rows if bounds(t.buildings)[2:] == (63, 63))
                self.assertEqual((tile.width, tile.height), (63, 63))
                self.assertEqual(tile.counts[2313], coaters)
                self.assertEqual(tile.output_coaters, 0 if target == "inputs" else 3)
                self.assertEqual(tile.capacity, base.estimate.capacity)
                self.check_casimir(decode(tile), spray)

    def check_casimir(self, bs, spray):
        # Recover paths and contacts from the serialized records. Both the
        # supply and return paths must still visit *all* three passes.
        r = RECIPES[28]
        belts = {i for i, b in enumerate(bs) if b.item == 2003}
        positioned = {(bs[i].x, bs[i].y, bs[i].z): i for i in belts}
        self.assertEqual(len(positioned), len(belts))
        coated = set()
        arms = defaultdict(list)
        poles = [b for b in bs if b.item == 2201]
        for b in bs:
            if b.item == 2313:
                coated.add(positioned[b.x, b.y, 0])
                self.assertIn((b.x - 1, b.y, 1), positioned)
            if b.item == 2014:
                i, j = (b.input, b.output) if b.input in belts else (b.output, b.input)
                self.assertEqual(bs[j].recipe, 28)
                arms[i].append(j)
            if b.item not in (2201, 2003):
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
        self.assertEqual(sum(map(len, arms.values())), 324)
        self.assertIn(1210, bs[0].params[:30:6])
        incoming = Counter(bs[i].output for i in belts if bs[i].output in belts)
        self.assertTrue(all(n == 1 for n in incoming.values()))
        cargo = Counter()
        seen = set()
        for start in belts - incoming.keys():
            i = start
            route = []
            while i in belts:
                self.assertNotIn(i, seen)
                seen.add(i)
                route.append(i)
                i = bs[i].output
            demand = bs[start].input == 0
            if not demand and i != 0:
                self.assertEqual(bs[start].params, (spray.item, 0))
                continue
            edge = bs[start] if demand else bs[route[-1]]
            item = edge.params[0]
            cargo[item] += 1
            contacts = [k for k, index in enumerate(route) if index in arms]
            rows = Counter(bs[j].y for index in route for j in arms[index])
            self.assertEqual(sorted(rows.values()), [9, 9, 9])
            self.assertLessEqual((len(route) - 1 - max(contacts)) if demand else min(contacts), 1)
            taps = [k for k, index in enumerate(route) if index in coated]
            self.assertEqual(len(taps), int(spray.coats(r, item)))
            if taps:
                if demand:
                    self.assertLess(taps[0], min(contacts))
                else:
                    self.assertGreater(taps[0], max(contacts))
        self.assertEqual(seen, belts)
        self.assertEqual(cargo, dict.fromkeys((*r.inputs, *r.outputs), 3))

    def test_bare_four_lane_corner_is_inside_repeat_rectangle(self):
        # The station's southernmost turn reaches y=-4 even when the first
        # bank's southern lane is y=-3. Never let the two paste edges merge.
        choices = list(options(28, 2305, station="pls"))
        for arms in (1, 2, 3):
            base = max((c for c in choices if c.arms == arms), key=lambda c: c.count)
            shapes = folded(base, "none")
            self.assertTrue(shapes)
            for tile in shapes:
                self.assertTrue(all(0 <= b.x < tile.width and 0 <= b.y < tile.height
                                    for b in tile.buildings))
                cells = {(b.x, b.y) for b in tile.buildings if b.item == 2003}
                self.assertTrue(cells.isdisjoint((x, y + tile.height) for x, y in cells))

    def test_preserve_services_and_plain_or_duplicated_banks(self):
        for rid, mid, stations, source in ((1, 2319, 1, None), (65, 2319, 1, None),
                                           (51, 2318, 1, None), (28, 2305, 1, "box"),
                                           (28, 2305, 1, "ils"), (28, 2305, 2, "ils")):
            spray = Spray(3, "extra", source, True, target="both") if source else None
            base = best(rid, mid, stations=stations, spray=spray, warpers="auto")
            shapes = folded(base)
            self.assertTrue(shapes)
            for t in shapes:
                self.assertEqual(t.capacity, base.estimate.capacity)
                self.assertEqual(t.counts, Counter(b.item for b in t.buildings))
                self.assertEqual(t.output_coaters, base.estimate.output_coaters)
                for i, n in base.estimate.counts.items():
                    if i not in (2201, 2003):
                        self.assertEqual(t.counts[i], n)

    def test_lab_relayout_preserves_towers_and_requires_a_real_service_port(self):
        base = best(9, 2902, warpers="auto")
        self.assertEqual(base.arms, 4)
        shapes = folded(base)
        self.assertTrue(shapes)
        for row in shapes:
            self.assertEqual(row.capacity, base.estimate.capacity)
            self.assertEqual(row.counts[2902], sum(base.lab_layers))
            self.assertEqual(row.counts[2014], 3 * len(base.lab_layers))
            self.assertIn(1210, row.buildings[0].params[:30:6])
        # All twelve cargo ports are used. A forced warper belt cannot be
        # conjured up by dropping a matrix return or consuming a storage slot.
        self.assertFalse(folded(base, "belt"))
