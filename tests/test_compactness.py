"""A refinement must change real geometry, not the production optimum."""

from collections import Counter
from dataclasses import replace
from fractions import Fraction
import unittest
from unittest.mock import patch

from dsp import RESEARCH, generate
from dsp.cli import report
from dsp.codec import Building, bounds
from dsp.compactness import measure
from dsp.layout import Row


class CompactTests(unittest.TestCase):
    options = dict(optimize="throughput", station="ils", max_stations=1,
                   research="all-no-fog-machines", proliferator=3, spray_delivery="belt", warpers="auto")

    @classmethod
    def setUpClass(cls):
        cls.base = generate(1126, **cls.options)
        cls.square = generate(1126, **cls.options, compact=True)
        cls.dense = generate(1126, **cls.options, compact="dense")

    def test_casimir_folds_preserve_rates_and_change_real_belt_paths(self):
        self.assertEqual(self.base.compaction, ())
        old, = self.base.modules
        self.assertEqual((old.row.width, old.row.height), (248, 43))
        comparison, = self.square.compaction
        self.assertEqual((comparison.before.width, comparison.before.height), (245, 41))
        self.assertEqual((comparison.before.empty, comparison.before.imbalance), (7735, 204))
        self.assertEqual((comparison.after.width, comparison.after.height), (63, 63))
        self.assertEqual((comparison.after.empty, comparison.after.imbalance), (1260, 0))
        for result in (self.square, self.dense):
            module, = result.modules
            self.assertEqual(result.plan, self.base.plan)
            self.assertEqual(result.power_kw, self.base.power_kw)
            self.assertEqual(result.spray_rate, Fraction(975, 2))
            self.assertEqual((result.rate, result.station_flow.returned), (2250, 2250))
            self.assertEqual((result.stations, result.station_flow.ports_used), (1, 12))
            self.assertEqual((result.counts[2305], result.counts[2313]), (81, 12))
            self.assertEqual(module.row.capacity, old.row.capacity)
            self.assertEqual(module.row.counts, Counter(b.item for b in module.row.buildings))
            self.assertNotEqual(module.blueprint, old.blueprint)
            self.assertTrue(result.combined_blueprint().startswith("BLUEPRINT:"))
            width, height = bounds(module.row.buildings)[2:]
            self.assertEqual((width, height), (result.compaction[0].after.width, result.compaction[0].after.height))
            self.assertLess(result.footprint, self.base.footprint)
        self.assertLess(self.dense.compaction[0].after.empty, comparison.after.empty)
        self.assertGreater(self.dense.compaction[0].after.imbalance, comparison.after.imbalance)
        self.assertIn("Compact pass (dense)", report(self.dense))

    def test_other_coating_targets_have_their_own_preserved_rates(self):
        for target, expected_rate, coaters, cans in (
            ("inputs", 2250, 9, 450), ("outputs", 1800, 3, 30), ("none", 1800, 0, 0),
        ):
            with self.subTest(target=target):
                result = generate(1126, **self.options, spray_target=target, compact=True)
                self.assertTrue(result.compaction[0].changed)
                self.assertEqual((result.rate, result.counts[2313], result.spray_rate),
                                 (expected_rate, coaters, cans))

    def test_budget_research_and_unsupported_fallback(self):
        for limits in (dict(budget=self.base.buildings),
                       dict(research=replace(self.base.research, limit=self.base.buildings))):
            result = generate(1126, **(self.options | limits), compact=True)
            self.assertFalse(result.compaction[0].changed)
            self.assertEqual(result.modules[0].blueprint, self.base.modules[0].blueprint)
            self.assertEqual(result.rate, self.base.rate)
        normal = generate("Gear", compact=True)
        self.assertFalse(normal.compaction[0].changed)
        self.assertIn("not a parallel array", report(normal))
        with self.assertRaisesRegex(ValueError, "compact"):
            generate("Gear", compact="wide")

    def test_wrong_capacity_and_pitch_only_changes_are_rejected(self):
        old = self.base.modules[0].row
        folded = self.square.modules[0].row
        fakes = [replace(folded, capacity=folded.capacity - 1),
                 replace(old, width=old.width - 1, height=old.height - 1),
                 replace(folded, ports=())]  # no hook for the external spray belt
        with patch("dsp.compact_arrays.candidates", return_value=fakes):
            result = generate(1126, **self.options, compact=True)
        self.assertFalse(result.compaction[0].changed)
        self.assertEqual(result.modules, self.base.modules)

    def test_overlap_and_elevated_layers_do_not_earn_occupancy(self):
        # Selection anchors at opposite corners. The station's two crossing
        # rectangles cover 45 distinct cells, including the overlapping belt.
        records = [Building(2001, 35, 0, 0), Building(2001, 35, 8, 8),
                   Building(2104, 50, 4, 4), Building(2001, 35, 4, 4),
                   Building(2001, 35, 1, 8, z=1)]
        sample = Row(99, 99, Fraction(1), {}, records, ())
        self.assertEqual(measure(sample).occupied, 47)
        self.assertEqual(measure(sample).empty, 34)
        flat = replace(sample, buildings=records[:2] + [Building(2901, 70, 4, 4)])
        tower = replace(flat, buildings=flat.buildings + [Building(2901, 70, 4, 4, z=3, input=2)])
        self.assertEqual(measure(flat).occupied, 27)
        self.assertEqual(measure(tower), measure(flat))
