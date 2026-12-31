import unittest
from dataclasses import replace
from fractions import Fraction as F

from dsp.catalog import AUX_MACHINES, RECIPES, RESEARCH
from dsp.chain import Stage, plan
from dsp.proliferation import Spray, validate_spray


ALL = RESEARCH['all']


class SprayTests(unittest.TestCase):
    def test_tier_modes_and_charge_accounting(self):
        cases = (
            (1, 12, 13, F(9, 8), F(5, 4), F(13, 10)),
            (2, 24, 28, F(6, 5), F(3, 2), F(17, 10)),
            (3, 60, 75, F(5, 4), F(2), F(5, 2)),
        )
        for tier, base, sprayed, extra, speed, power in cases:
            for mode in ('extra', 'speed'):
                for self_spray in (False, True):
                    with self.subTest(tier=tier, mode=mode, self_spray=self_spray):
                        s = Spray(tier, mode, 'belt', self_spray)
                        self.assertEqual(s.item, 1140 + tier)
                        self.assertEqual(s.gross_uses, sprayed if self_spray else base)
                        self.assertEqual(s.uses, sprayed - 1 if self_spray else base)
                        self.assertEqual(s.base_uses, base)
                        self.assertEqual(s.power_factor, power)
                        self.assertEqual(s.yield_factor, extra if mode == 'extra' else 1)
                        self.assertEqual(s.speed_factor, speed if mode == 'speed' else 1)
                        for factor in (s.power_factor, s.yield_factor, s.speed_factor):
                            self.assertIs(type(factor), F)

    def test_native_eligibility(self):
        self.assertEqual(sum(r.productive for r in RECIPES.values()), 138)
        for rid in (13, 40, 44, 46, 74, 89, 95, 115, 131, 153, 156, 160):
            with self.subTest(rid=rid):
                validate_spray(RECIPES[rid], Spray(3, 'speed', 'belt'), ALL)
                with self.assertRaisesRegex(ValueError, 'speedup only'):
                    validate_spray(RECIPES[rid], Spray(3, 'extra', 'belt'), ALL)
        for rid in (1, 6, 9, 16, 32, 42, 51, 55, 75, 93, 106, 162):
            with self.subTest(rid=rid):
                validate_spray(RECIPES[rid], Spray(3, 'extra', 'belt'), ALL)

    def test_research_and_equipment_gates(self):
        self.assertEqual({i: (m.model, m.kw) for i, m in AUX_MACHINES.items()},
                         {2020: (38, 0), 2040: (257, 144), 2101: (51, 0), 2107: (371, 18), 2313: (120, 90)})
        for tier, delivery, profile, message in (
            (1, 'belt', RESEARCH['early'], 'locked'),
            (3, 'belt', RESEARCH['mid'], 'Mk.III.*locked'),
            (2, 'ils', RESEARCH['mid'], 'Interstellar'),
            (2, 'pls', ALL.without_technologies(1604), 'Planetary'),
            (2, 'box', ALL.without_technologies(1608), 'Distributor'),
            (2, 'box', ALL.without_technologies(1601), 'Depot'),
            (2, 'belt', replace(ALL, recipes=ALL.recipes - {109}), 'Coater'),
        ):
            with self.subTest(tier=tier, delivery=delivery), self.assertRaisesRegex(ValueError, message):
                plan(1301, 1, profile, sprays={50: Spray(tier, 'extra', delivery)})
        validate_spray(RECIPES[50], Spray(2, 'extra', 'box'), RESEARCH['mid'])
        for delivery in ('ils', 'pls', 'box', 'belt'):
            validate_spray(RECIPES[50], Spray(3, 'extra', delivery), ALL)

    def test_extra_reduces_all_upstream_loads_and_external_spray(self):
        # DSP calculation: 500 boards/min, all three stages Mk.III extra products.
        s = Spray(3, 'extra', 'belt')
        p = plan(1301, 500, ALL, inputs='raw', sprays={i: s for i in (1, 3, 50)})
        self.assertEqual(p.imports, {1001: 320, 1002: 160, 1143: 18})
        self.assertEqual({a.recipe.id: a.cycles for a in p.stages}, {50: 200, 1: 320, 3: 160})
        self.assertEqual(p.stages[-1].outputs, {1301: F(5, 2)})
        self.assertEqual(p.stages[-1].spray_rate, 10)
        self.assertEqual(sum(a.spray_rate for a in p.stages), 18)
        self.assertEqual(p.surplus, {})
        # Selecting only the final stage doesn't coat ore (or save it at smelting).
        partial = plan(1301, 500, ALL, inputs='raw', sprays={50: replace(s, self_spray=True)})
        self.assertEqual(partial.imports, {1001: 400, 1002: 200, 1143: F(600, 74)})
        self.assertEqual([st.spray_rate for st in partial.stages[:-1]], [0, 0])

    def test_speedup_boosts_machine_speed_not_yield(self):
        s = Spray(3, 'speed', 'pls')
        actual = plan(1301, 120, ALL, sprays={50: s})
        self.assertEqual(actual.stages[0].outputs, {1301: 2})
        self.assertEqual(actual.stages[0].cycles, 60)
        self.assertEqual(actual.imports, {1101: 120, 1104: 60, 1143: 3})
        self.assertEqual(actual, plan(1301, 120, ALL, sprays={50: s}, imports={1143}))

    def test_coproducts_and_net_idle_stage_policy(self):
        s = Spray(3, 'extra', 'ils')
        oil = plan(1114, 60, ALL, sprays={16: s})
        self.assertEqual(oil.stages[0].cycles, 24)
        self.assertEqual(oil.stages[0].outputs, {1120: F(5, 4), 1114: F(5, 2)})
        self.assertEqual(oil.imports, {1007: 48, 1143: F(4, 5)})
        self.assertEqual(oil.surplus, {1120: 30})
        # Hydrogen is completely covered by the collider's co-product at depth 2.
        idle = plan(1803, 2, ALL, inputs=2, sprays={16: s})
        self.assertIn(16, idle.recipe_ids)
        self.assertNotIn(16, [a.recipe.id for a in idle.stages])
        self.assertNotIn(1143, idle.imports)
        self.assertNotIn(1120, idle.imports)

    def test_spray_is_an_external_stream_not_recursed_or_double_counted(self):
        s = Spray(1, 'extra', 'belt')
        # Mk.I is BOTH a normal raw ingredient of Mk.II and the spray for its row.
        p = plan(1142, 9, ALL, sprays={107: s})
        self.assertEqual(p.imports, {1141: 18, 1112: 8})  # 16 ingredient + 2 spray
        p = plan(1142, 9, ALL, inputs='raw', sprays={107: s})
        self.assertEqual(p.imports, {1141: 2, 1006: 32})  # 16 produced internally
        target = plan(1141, 9, ALL, inputs='raw', sprays={106: s})
        self.assertEqual(target.imports, {1006: 8, 1141: F(2, 3)})
        # A supply cap on this ID refers to the incoming spray stream only.
        self.assertEqual(target, plan(1141, 9, ALL, inputs='raw', sprays={106: s},
                                      optional_imports={1141}))
        self.assertNotIn(1141, plan(1141, 9, ALL, optional_imports={1141}).imports)
        with self.assertRaisesRegex(ValueError, 'requested product'):
            plan(1141, 9, ALL, sprays={106: s}, imports={1141})

    def test_invalid_policies(self):
        for args in ((True, 'extra', 'pls'), (0, 'extra', 'pls'), (2, 'auto', 'pls'),
                     (2, 'extra', 'auto'), (2, 'extra', 'belt', 'yes')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Spray(*args)
        s = Spray(2, 'speed', 'belt')
        for bad in ({99999: s}, {51: s}, {50: False}, [s]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(1301, 1, ALL, sprays=bad)
        self.assertEqual(Stage(RECIPES[1], F(10)).spray_rate, 0)
        self.assertEqual(plan(1301, 1, ALL), plan(1301, 1, ALL, sprays={}))
