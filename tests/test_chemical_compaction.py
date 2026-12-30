"""Chemical station compaction must keep the actual roles of every lane."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from math import hypot
import unittest

from dsp import generate
from dsp.cli import main
from dsp.codec import bounds
from tests.test_spatial import decode


class ChemicalCompactionTests(unittest.TestCase):
    options = dict(product=1123, recipes={1123: 32}, optimize="throughput", station="ils",
                   max_stations=1, research="all-no-fog-machines", warpers="auto",
                   proliferator=3, spray_mode="auto", spray_delivery="auto")

    @classmethod
    def setUpClass(cls):
        cls.original = generate(**cls.options)
        cls.square = generate(**cls.options, compact=True)
        cls.dense = generate(**cls.options, compact="dense")

    def test_equal_production_square_and_dense_alternatives(self):
        self.assertEqual(self.original.compaction, ())
        original, = self.original.modules
        self.assertEqual((original.row.width, original.row.height), (432, 36))
        self.assertEqual((self.original.buildings, self.original.counts[2201]), (3179, 84))
        for result in (self.square, self.dense):
            m, = result.modules
            comparison, = result.compaction
            self.assertTrue(comparison.changed)
            self.assertEqual((comparison.before.width, comparison.before.height), (427, 30))
            self.assertLess(comparison.after.empty, comparison.before.empty)
            self.assertLess(comparison.after.imbalance, comparison.before.imbalance)
            self.assertEqual(bounds(m.row.buildings)[2:],
                             (comparison.after.width, comparison.after.height))
            self.assertEqual(result.plan, self.original.plan)
            self.assertEqual(result.power_kw, self.original.power_kw)
            self.assertEqual((result.rate, result.spray_rate, m.row.capacity), (24000, 1000, 12000))
            self.assertEqual(result.plan.imports, {1011: 24000, 1143: 1000})
            self.assertEqual(result.plan.surplus, {1120: 12000})
            self.assertEqual((m.array_lines, m.repeat, result.stations), (4, 1, 1))
            self.assertEqual(m.row.counts, Counter(b.item for b in m.row.buildings))
            self.assertEqual((m.count, result.counts[2317], result.counts[2313]), (100, 100, 12))
            self.assertEqual((result.counts[2101], result.counts[2107]), (1, 1))
            self.assertEqual((m.stage.spray.mode, m.stage.spray.delivery), ("speed", "box"))
            flow = result.station_flow
            self.assertEqual((flow.ports_used, flow.product_ports, flow.returned), (12, 4, 24000))
            self.assertEqual(flow.hubs[0].warpers, "ils")
        self.assertEqual((self.square.modules[0].row.width, self.square.modules[0].row.height), (84, 84))
        self.assertEqual((self.square.buildings, self.square.counts[2201]), (3277, 44))
        self.assertEqual(self.square.compaction[0].after.imbalance, 0)
        self.assertEqual(self.square.compaction[0].after.empty, 1534)
        self.assertEqual(self.dense.compaction[0].after.empty, 847)

    def test_decode_passes_and_station_connections(self):
        bs = decode(self.square.modules[0].row)
        hub = bs[0]
        self.assertEqual(hub.item, 2104)
        self.assertEqual(hub.params[328], 4)
        self.assertIn(1210, hub.params[:30:6])
        poles = [b for b in bs if b.item == 2201]
        belts = {i for i, b in enumerate(bs) if b.item == 2003}
        locations = {(bs[i].x, bs[i].y, bs[i].z): i for i in belts}
        self.assertEqual(len(locations), len(belts))
        uses = defaultdict(list)
        painted = set()
        for b in bs:
            if b.item not in (2201, 2003):
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)
            if b.item == 2313:
                painted.add(locations[b.x, b.y, 0])
                self.assertIn((b.x - 1, b.y, 1), locations)
            if b.item != 2014:
                continue
            arm_in = b.input in belts
            machine, link = (b.output, b.input) if arm_in else (b.input, b.output)
            if bs[machine].recipe:
                self.assertIn(bs[link].yaw, (90, 270))  # never on a corner
                uses[link].append((machine, arm_in, b.filter_id))

        incoming = Counter(bs[i].output for i in belts if bs[i].output in belts)
        self.assertTrue(all(n == 1 for n in incoming.values()))
        items, seen = {}, set()
        for start in belts - incoming.keys():
            path = []
            i = start
            while i in belts:
                self.assertNotIn(i, seen)
                seen.add(i)
                path.append(i)
                i = bs[i].output
            demand = bs[start].input == 0
            if not demand and i != 0:
                self.assertEqual(bs[start].params, (1143, 0))
                continue
            edge = bs[start if demand else path[-1]]
            item = edge.params[0]
            port = edge.input_from_slot if demand else edge.output_to_slot
            self.assertNotIn(port, items)
            items[port] = item
            self.assertEqual(hub.params[192 + 4 * port], 1 if demand else 2)
            self.assertEqual(demand, item == 1011)
            taps = [k for k, j in enumerate(path) if j in painted]
            self.assertEqual(len(taps), 1)
            plants = set()
            for k, j in enumerate(path):
                for plant, arm_in, filter_id in uses[j]:
                    self.assertEqual((arm_in, filter_id), (demand, 0 if demand else item))
                    self.assertTrue(k > taps[0] if demand else k < taps[0])
                    plants.add(plant)
            self.assertEqual(len(plants), 25)
            heights = Counter(bs[j].y for j in plants)
            self.assertEqual(sorted(heights.values()), [8, 8, 9])
        self.assertEqual(seen, belts)
        self.assertEqual(Counter(items.values()), {1011: 4, 1123: 4, 1120: 4})
        self.assertEqual(len(painted), 12)

    def test_cli_combination_and_budget_fallbacks(self):
        args = ("Graphene --optimize throughput --station ils --max-stations 1 "
                "--research all-no-fog-machines --compact --warpers auto --proliferator 3 "
                "--spray-mode auto --spray-delivery auto --recipe Graphene=32 --combine")
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args.split()), 0)
        self.assertEqual(out.getvalue().strip(), self.square.combined_blueprint())
        self.assertIn("Graphene 24000/min", err.getvalue())
        self.assertIn("84 x 84", err.getvalue())

        # The three-pass alternative costs more than this cap. A cheaper
        # fold is possible at the original throughput; don't silently exceed it.
        limited = generate(**self.options, budget=self.original.buildings, compact=True)
        self.assertEqual(limited.rate, self.original.rate)
        self.assertLessEqual(limited.buildings, self.original.buildings)
        self.assertNotEqual(limited.compaction[0].after, self.square.compaction[0].after)
        capped = generate(**self.options, mass_construction=3, compact=True)
        control = generate(**self.options, mass_construction=3)
        self.assertEqual(capped.rate, control.rate)
        self.assertTrue(all(len(m.row.buildings) <= 900 for m in capped.modules))
        self.assertFalse(capped.compaction[0].changed)  # not an array at this limit

    def test_service_roles_and_other_chemical_recipes(self):
        for source, rate, exposed in (("box", 24000, 0), ("belt", 24000, 1), ("ils", 18000, 0)):
            r = generate(**(self.options | dict(spray_delivery=source)), compact=True)
            self.assertEqual(r.rate, rate)
            self.assertEqual(r.modules[0].stage.spray.delivery, source)
            self.assertEqual(len(r.modules[0].row.ports), exposed)
            self.assertTrue(r.compaction[0].changed)
        # Target either co-product, and cover both two- and three-lane arrays.
        for product, recipe in ((1120, 32), (1115, 23), (1123, 31), (1124, 33), (1124, 35)):
            with self.subTest(product=product, recipe=recipe):
                opts = self.options | dict(product=product, recipes={product: recipe})
                old = generate(**opts)
                new = generate(**opts, compact=True)
                self.assertTrue(new.compaction[0].changed)
                self.assertEqual(new.plan, old.plan)
                self.assertEqual(new.station_flow.returned, old.rate)
                self.assertEqual(new.modules[0].array_lines, 6 if recipe == 35 else 4)
                if product == 1120:
                    self.assertEqual((new.rate, new.plan.surplus), (12000, {1123: 24000}))
