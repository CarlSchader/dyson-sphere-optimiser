"""End-to-end coating scope, effect eligibility, physical pricing and controls."""

from fractions import Fraction
import unittest

from dsp import generate
from dsp.catalog import AUX_MACHINES, MACHINES
from dsp.cli import report


class TargetSearchTests(unittest.TestCase):
    def test_default_both_credits_intermediates_and_paints_bonus_products(self):
        args = dict(inputs="raw", proliferator=3)
        default = generate("Circuit Board", 500, **args)
        explicit = generate("Circuit Board", 500, **args, spray_target="both", spray_mode="prefer-extra")
        self.assertEqual(default, explicit)
        self.assertEqual(default.search.evaluated, 1)
        self.assertTrue(all(s.spray.mode == "extra" for s in default.plan.stages))
        self.assertEqual(default.plan.imports, {1001: 320, 1002: 160, 1143: Fraction(79, 3)})
        self.assertEqual(default.counts[2313], 5)  # two ores, two ingots and final boards
        self.assertEqual(sum(m.row.output_coaters for m in default.modules), 3)
        stage = default.plan.stages[-1]
        self.assertEqual(stage.spray_rate, Fraction(500, 60))
        self.assertTrue(all(not stage.spray.coats(stage.recipe, i) for i in stage.recipe.inputs))
        self.assertTrue(stage.spray.coats(stage.recipe, 1301))
        # Coated products require belts, never a slot-to-slot sorter bypass.
        self.assertEqual(default.modules[0].belt_items, (1101, 1104))
        with self.assertRaisesRegex(ValueError, "Proliferator"):
            generate("Circuit Board", 500, **args, supply={1143: 26})

    def test_outputs_only_does_not_boost_producer_but_can_boost_consumer(self):
        args = dict(proliferator=3, spray_target="outputs")
        direct = generate("Circuit Board", 500, **args, spray_mode="auto")
        self.assertEqual(direct.search.evaluated, 1)  # no ineffective speed vs extra choice
        self.assertEqual(direct.plan.imports, {1101: 500, 1104: 250, 1143: Fraction(25, 3)})
        self.assertEqual(direct.modules[0].stage.spray.mode, "off")
        self.assertIn("no machine boost", report(direct))
        self.assertIn("coat outputs: Circuit Board", report(direct))
        full = generate("Circuit Board", 500, **args, inputs="raw", spray_mode="extra")
        self.assertEqual(full.plan.imports, {1001: 400, 1002: 200, 1143: Fraction(55, 3)})
        self.assertEqual(full.counts[2313], 3)
        only_producers = generate("Circuit Board", 500, **args, inputs="raw", spray_recipes=[1, 3])
        self.assertEqual(only_producers.spray_rate, 10)
        board = only_producers.modules[-1]
        self.assertEqual((board.stage.spray.mode, board.stage.spray_rate), ("extra", 0))
        self.assertFalse(board.stage.spray.needs_supply(board.stage.recipe))
        self.assertEqual(only_producers.counts[2313], 2)
        self.assertIn("inherited extra", report(only_producers))
        partial = generate("Circuit Board", 500, **args, inputs="raw", spray_recipes=[1])
        self.assertEqual(partial.plan.stages[-1].cycles, 250)
        self.assertEqual(partial.plan.imports[1001], 500)

    def test_outputs_all_coproducts_and_speed_only_neutral_producer(self):
        hydrogen = generate("Hydrogen", 500, recipes={1120: 16}, proliferator=3, spray_target="outputs")
        self.assertEqual(hydrogen.plan.surplus, {1114: 1000})
        self.assertEqual(hydrogen.spray_rate, 25)
        self.assertEqual(hydrogen.modules[0].row.output_coaters, 2)
        neutral = generate("Deuterium", 60, proliferator=3, spray_target="outputs", spray_mode="extra")
        self.assertEqual(neutral.modules[0].stage.spray.mode, "off")
        self.assertEqual(neutral.spray_rate, 1)
        with self.assertRaisesRegex(ValueError, "speedup only"):
            generate("Deuterium", 60, proliferator=3, spray_target="both", spray_mode="extra")

    def test_output_coater_power_uses_actual_output_stack(self):
        result = generate("Iron Ingot", 60, use=2011, station_stacking=3, proliferator=3,
                          spray_target="outputs", search="rows")
        gear = MACHINES | AUX_MACHINES
        self.assertEqual(result.counts[2313], 1)
        # Unboosted smelter, single-height output and no four-high ingredient coater.
        self.assertEqual(result.power_kw, sum(gear[i].kw * count for i, count in result.counts.items()))
        self.assertEqual(result.modules[0].row.output_coaters, 1)

    def test_required_vs_optional_and_disabled_targets(self):
        for mode, count in (("prefer-extra", 1), ("auto", 2)):
            with self.subTest(mode=mode):
                args = dict(proliferator=3, spray_mode=mode, optimize="power")
                required = generate("Gear", 60, spray_target="inputs", **args)
                self.assertGreater(required.spray_rate, 0)
                self.assertEqual(required.search.evaluated, count)
                optional = generate("Gear", 60, spray_target="auto", **args)
                self.assertEqual(optional.spray_rate, 0)
                self.assertEqual(optional.search.evaluated, count + 1)
        self.assertEqual(generate("Gear", 60), generate("Gear", 60, proliferator=3, spray_target="none"))
        with self.assertRaisesRegex(ValueError, "target"):
            generate("Gear", 60, proliferator=3, spray_target="sometimes")

    def test_spray_only_cap_bounds_required_modes_including_output_yield(self):
        result = generate("Circuit Board", optimize="throughput", supply={1143: 55}, proliferator=3)
        self.assertEqual(result.rate, 1500)
        self.assertEqual(result.spray_rate, 55)
        self.assertEqual(result.modules[0].stage.spray.mode, "extra")
