"""Physical spray targets, machine eligibility and same-tier material conservation."""

import unittest
from dataclasses import replace
from fractions import Fraction as F

from dsp.catalog import RECIPES, RESEARCH
from dsp.chain import plan
from dsp.proliferation import Spray


ALL = RESEARCH['all']
EXTRA = Spray(3, 'extra', 'belt')


def painted(stage):
    return {i for i in (*stage.recipe.inputs, *stage.recipe.outputs)
            if stage.spray and stage.spray.coats(stage.recipe, i)}


class SprayTargetTests(unittest.TestCase):
    def test_raw_boards_charge_each_real_stream_once(self):
        policies = dict.fromkeys((1, 3, 50), EXTRA)
        for target, iron, copper, charges, arms, modes in (
            ('inputs', 320, 160, 1080, [{1001}, {1002}, {1101, 1104}], ['extra', 'extra', 'extra']),
            ('outputs', 400, 200, 1100, [{1101}, {1104}, {1301}], ['off', 'off', 'extra']),
            ('both', 320, 160, 1580, [{1001, 1101}, {1002, 1104}, {1301}], ['extra', 'extra', 'extra']),
        ):
            for self_feed in (False, True):
                with self.subTest(target=target, self_feed=self_feed):
                    sprays = {i: replace(s, self_spray=self_feed) for i, s in policies.items()}
                    r = plan(1301, 500, ALL, inputs='raw', sprays=sprays, spray_target=target)
                    self.assertEqual(r.imports, {1001: iron, 1002: copper, 1143: F(charges, 74 if self_feed else 60)})
                    self.assertEqual([painted(st) for st in r.stages], arms)
                    self.assertEqual([st.spray.mode for st in r.stages], modes)
                    self.assertEqual(sum(st.spray_rate for st in r.stages), r.imports[1143])
        baseline = plan(1301, 500, ALL, inputs='raw')
        self.assertEqual(plan(1301, 500, ALL, inputs='raw', sprays=policies, spray_target='none'), baseline)
        self.assertEqual(plan(1301, 500, ALL, inputs='raw', sprays=policies),
                         plan(1301, 500, ALL, inputs='raw', sprays=policies, spray_target='auto'))

    def test_output_only_does_not_boost_producer_and_direct_casimir(self):
        direct = plan(1301, 500, ALL, sprays={50: EXTRA}, spray_target='outputs')
        st, = direct.stages
        self.assertEqual(direct.imports, {1101: 500, 1104: 250, 1143: F(500, 60)})
        self.assertEqual((st.spray.mode, st.spray.power_factor, st.spray.speed_factor, st.spray.yield_factor),
                         ('off', 1, 1, 1))
        self.assertEqual(painted(st), {1301})
        for target, charges, ids in (('inputs', 27000, {1118, 1120, 1123}),
                                     ('both', 29250, {1118, 1120, 1123, 1126})):
            crystal = plan(1126, 2250, ALL, sprays={28: EXTRA}, spray_target=target)
            row, = crystal.stages
            self.assertEqual(row.cycles, 1800)
            self.assertEqual(row.spray_rate, F(charges, 60))
            self.assertEqual(painted(row), ids)

    def test_unselected_stage_gets_only_unavoidable_effect(self):
        def boards(ids, **options):
            return plan(1301, 500, ALL, inputs='raw', sprays=dict.fromkeys(ids, EXTRA),
                        spray_target='outputs', **options)

        partial = boards((1,))
        self.assertIsNone(partial.stages[-1].spray)  # wholly unsprayed copper inhibits the board bonus
        self.assertEqual(partial.imports, {1001: 500, 1002: 250, 1143: F(500, 60)})
        full = boards((1, 3))
        terminal = full.stages[-1]
        self.assertEqual(terminal.spray.mode, 'extra')
        self.assertFalse(terminal.spray.needs_supply(terminal.recipe))
        self.assertFalse(painted(terminal))
        self.assertEqual(terminal.spray_rate, 0)
        self.assertEqual(full.imports, {1001: 400, 1002: 200, 1143: 10})
        # Import boundaries do not silently manufacture, or import pre-coated cargo.
        single = boards((3, 50), imports={1101})
        self.assertEqual(single.stages[-1].spray.mode, 'off')
        self.assertEqual(single.imports, {1101: 500, 1002: 250, 1143: F(750, 60)})

    def test_incidental_hydrogen_and_external_top_up_get_proportional_credit(self):
        # Fire ice supplies all 800 graphene but only 400 of 4,800 hydrogen.
        # The shared H2 pool is 1/12 coated. Charge at the consumer only for the
        # other 4,400 hydrogen, its 400 external titanium crystals and 500 outputs.
        args = dict(inputs=2, imports={1118, 1120}, recipes={1123: 32}, sprays={32: EXTRA, 28: EXTRA})
        r = plan(1126, 500, ALL, **args, spray_target='both')
        supplier, consumer = r.stages
        self.assertEqual(r.imports, {1011: 640, 1118: 400, 1120: 4400, 1143: 119})
        self.assertEqual(dict(consumer.spray.precoated), {1123: 1, 1120: F(1, 12)})
        self.assertEqual((supplier.spray_rate, consumer.spray_rate), (F(1840, 60), F(5300, 60)))
        self.assertEqual(painted(consumer), {1118, 1120, 1126})
        output_only = plan(1126, 500, ALL, **args, spray_target='outputs')
        self.assertTrue(all(st.spray.mode == 'off' for st in output_only.stages))
        self.assertEqual(output_only.imports[1120], 5500)
        self.assertEqual(output_only.imports[1143], F(2000, 60))

    def test_surplus_counts_and_idled_source_cannot_dilute_pool(self):
        r = plan(1114, 60, ALL, sprays={16: EXTRA}, spray_target='both')
        self.assertEqual(r.surplus, {1120: 30})
        self.assertEqual(r.imports, {1007: 48, 1143: F(48 + 60 + 30, 60)})
        self.assertEqual(painted(r.stages[0]), {1007, 1114, 1120})
        # Antimatter recipe 74's hydrogen is enough; unpainted recipe 16 is idle.
        # The fuel rod's *active* suppliers deliver every ingredient fully coated.
        rods = plan(1803, 2, ALL, inputs=2, sprays=dict.fromkeys((42, 66, 74), EXTRA), spray_target='outputs')
        self.assertIn(16, rods.recipe_ids)
        self.assertNotIn(16, [st.recipe.id for st in rods.stages])
        self.assertTrue(all(st.spray.mode == 'off' for st in rods.stages[:-1]))
        terminal = rods.stages[-1]
        self.assertEqual((terminal.recipe.id, terminal.spray.mode, terminal.spray.speed_factor), (44, 'speed', 2))
        self.assertEqual(terminal.spray_rate, 0)
        with self.assertRaisesRegex(ValueError, 'speedup only'):
            plan(1803, 2, ALL, inputs=2, sprays=dict.fromkeys((42, 66, 74, 44), EXTRA), spray_target='outputs')

    def test_every_direct_output_is_charged_even_on_speed_only_recipes(self):
        for recipe in RECIPES.values():
            if not recipe.inputs.keys().isdisjoint(recipe.outputs):
                continue
            item = next(iter(recipe.outputs))
            # Pin the recipe so Hydrogen/Graphene co-production really uses this machine.
            with self.subTest(recipe=recipe.id):
                p = plan(item, 30, ALL, recipes={item: recipe.id}, sprays={recipe.id: EXTRA}, spray_target='outputs')
                st, = p.stages
                self.assertEqual(st.spray.mode, 'off')
                self.assertEqual(painted(st), set(recipe.outputs))
                self.assertEqual(st.spray_rate, st.cycles * sum(recipe.outputs.values()) / 60)
                for i, n in recipe.inputs.items():
                    self.assertEqual(p.imports[i], st.cycles * n + (st.spray_rate if i == 1143 else 0))

    def test_off_intent_cannot_disable_a_fully_sprayed_machine(self):
        off = Spray(3, 'off', 'belt')
        boards = plan(1301, 500, ALL, sprays={50: off})
        self.assertEqual(boards, plan(1301, 500, ALL, sprays={50: EXTRA}))
        deuterium = plan(1121, 60, ALL, sprays={40: off})
        row, = deuterium.stages
        self.assertEqual((row.spray.mode, row.spray.speed_factor, row.spray.power_factor), ('speed', 2, F(5, 2)))
        paint = plan(1121, 60, ALL, sprays={40: off}, spray_target='outputs')
        self.assertEqual(paint.stages[0].spray.mode, 'off')  # raw hydrogen can't trigger a machine effect

    def test_concrete_policies_are_hashable_and_preserve_distinct_effect_tier(self):
        # Optional low-level mixture; public generate uses one tier for the factory.
        policies = {1: replace(EXTRA, tier=1), 3: EXTRA, 50: EXTRA}
        r = plan(1301, 90, ALL, inputs='raw', sprays=policies, spray_target='outputs')
        board = r.stages[-1]
        self.assertEqual((board.spray.tier, board.spray.effect_tier, board.spray.yield_factor), (3, 1, F(9, 8)))
        self.assertEqual(board.spray_rate, F(90, 60))  # paint the 90 actual boards at tier III
        s = replace(EXTRA, target='both', precoated=((1104, F(1)), (1101, F(1, 4))))
        self.assertEqual(set([s, replace(s, precoated=s.precoated[::-1])]), {s})
        self.assertEqual(s.per_cycle(RECIPES[50]), F(4, 60))  # 1.5 iron + 2.5 boards
        for kwargs in ({'target': 'cargo'}, {'effect_tier': False}, {'precoated': []},
                       {'precoated': ((99999, 1),)}, {'precoated': ((1101, 5),)},
                       {'precoated': ((1104, F(1, 4)), (1104, F(1, 2)))}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(EXTRA, **kwargs)
        with self.assertRaisesRegex(ValueError, 'spray target'):
            plan(1301, 60, ALL, sprays={50: EXTRA}, spray_target='cargo')
