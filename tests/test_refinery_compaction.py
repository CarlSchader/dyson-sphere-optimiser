"""Ordinary Plasma Refining folds two export lanes, never a seed or return line."""

from collections import Counter
import unittest

from dsp import generate
from dsp.codec import bounds
from tests.test_collider_arrays import OPTIONS, check_routes


class PlasmaCompactionTests(unittest.TestCase):
    def test_plain_and_sprayed_folded_refineries_keep_both_returns(self):
        for tier in (0, 3):
            args = OPTIONS | dict(proliferator=tier, spray_mode='auto', recipes={1114: 16})
            base = generate('Refined Oil', **args)
            oil = 6000 if tier else 3000
            self.assertEqual(base.rate, oil)
            self.assertEqual(base.plan.imports, {1007: oil, 1143: 250} if tier else {1007: oil})
            self.assertEqual(base.plan.surplus, {1120: oil // 2})
            for goal in (True, 'dense'):
                with self.subTest(tier=tier, compact=goal):
                    result = generate('Refined Oil', **args, compact=goal)
                    stamp, = result.modules
                    delta, = result.compaction
                    self.assertTrue(delta.changed)
                    self.assertEqual((result.rate, result.plan, result.power_kw), (oil, base.plan, base.power_kw))
                    self.assertEqual((stamp.array_lines, stamp.count, result.station_flow.product_ports), (4, 100, 4))
                    self.assertEqual(result.station_flow.returned, oil)
                    self.assertFalse(result.seeds)
                    self.assertNotIn(2020, result.counts)
                    self.assertIsNone(stamp.stage.feedback)
                    self.assertLess(delta.after.empty, delta.before.empty)
                    self.assertLess(delta.after.imbalance, delta.before.imbalance)
                    self.assertEqual(bounds(stamp.row.buildings)[2:], (delta.after.width, delta.after.height))
                    bs = check_routes(self, result, 16, 2308)
                    # True hairpins change machine orientation, not the two
                    # independently filtered products or the number of crafts.
                    if goal is True:
                        self.assertEqual((delta.after.width, delta.after.height), (84, 71))
                        self.assertEqual({b.yaw for b in bs if b.item == 2308}, {90, 270})
                        rows = Counter(b.y for b in bs if b.item == 2308)
                        self.assertEqual(sorted(rows.values()), [8] * 8 + [9] * 4)
                    elif tier:
                        self.assertEqual((delta.after.width, delta.after.height), (112, 48))

    def test_hydrogen_target_counts_only_its_own_four_discharge_belts(self):
        r = generate('Hydrogen', **OPTIONS, spray_mode='auto', recipes={1120: 16}, compact=True)
        self.assertEqual((r.rate, r.spray_rate), (3000, 250))
        self.assertEqual(r.plan.surplus, {1114: 6000})
        self.assertEqual(r.station_flow.returned, 3000)
        self.assertTrue(r.compaction[0].changed)
        check_routes(self, r, 16, 2308)

    def test_feedback_pins_still_use_their_own_priority_splitter_geometry(self):
        for product, rid in ((1120, 58), (1114, 121)):
            r = generate(product, 60, recipes={product: rid}, station='ils', compact=True)
            module, = r.modules
            self.assertEqual(module.design, 'refinery')
            self.assertEqual(module.stage.feedback.item, product)
            self.assertTrue(r.seeds)
            self.assertGreater(r.counts[2020], 0)
            self.assertEqual(r.station_flow.returned, 60)
