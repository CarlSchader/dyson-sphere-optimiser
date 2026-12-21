"""Net production, coupled upstream rates and spray accounting for seeded refineries."""

import unittest
from dataclasses import replace
from fractions import Fraction as F
from itertools import product
from unittest.mock import patch

from dsp.catalog import RECIPES, RESEARCH
from dsp.chain import Stage, plan
from dsp.feedback import Feedback, external_inputs, feedback, net_outputs
from dsp.proliferation import Spray


ALL = RESEARCH['all-no-fog-machines']
SPEED = Spray(3, 'speed', 'belt')
EXTRA = replace(SPEED, mode='extra')


class FeedbackTests(unittest.TestCase):
    def test_positive_return_is_structural_not_an_id_or_name(self):
        self.assertEqual({r.id for r in RECIPES.values() if feedback(r)}, {58, 121})
        # A differently numbered refinery with this structure must use the
        # same net, gross, and seed arithmetic; an arbitrary cycle is not such a loop.
        r = replace(RECIPES[58], id=999, name='Different', inputs={1101: 4, 1001: 7}, outputs={1101: 11, 1005: 2})
        self.assertEqual(feedback(r), Feedback(1101, 4, 11))
        st = Stage(r, F(1, 3))
        self.assertIs(st.gross_inputs, r.inputs)
        self.assertEqual(st.gross_outputs, {1101: 11, 1005: 2})
        self.assertEqual(st.inputs, {1001: 7})
        self.assertEqual(st.outputs, {1101: 7, 1005: 2})
        self.assertEqual((st.feedback.net, st.feedback.seed), (7, 4))
        for recipe in (replace(r, kind='assembler'), replace(r, outputs={1101: 4}),
                       replace(r, outputs={1101: 2}), replace(r, outputs={1101: 11, 1001: 9})):
            with self.subTest(recipe=recipe):
                self.assertIsNone(feedback(recipe))
        self.assertEqual(external_inputs(RECIPES[16]), RECIPES[16].inputs)
        self.assertEqual(net_outputs(RECIPES[16]), RECIPES[16].outputs)

    def test_direct_external_and_internal_quantities(self):
        for item, rid, expected_imports, surplus, recycle in (
            (1120, 58, {1114: 60}, {1109: 60}, 1120),
            (1109, 58, {1114: 60}, {1120: 60}, 1120),
            (1114, 121, {1120: 60, 1006: 60}, {}, 1114),
        ):
            with self.subTest(item=item):
                p = plan(item, 60, ALL, recipes={item: rid})
                st, = p.stages
                self.assertIs(st.recipe, RECIPES[rid])
                self.assertEqual(st.cycles, 60)
                self.assertEqual(p.imports, expected_imports)
                self.assertEqual(p.surplus, surplus)
                self.assertEqual(st.feedback.item, recycle)
                self.assertEqual(st.gross_inputs[recycle] * st.cycles, 120)
                self.assertEqual(st.gross_outputs[recycle] * st.cycles, 180)
                self.assertEqual(st.outputs[recycle] * st.cycles, 60)
                self.assertNotIn(recycle, st.inputs)
                self.assertEqual(st.feedback.seed, 2)  # one craft per active machine, not per minute

    def test_raw_plasma_coproduct_flows_to_requested_export(self):
        for depth in (2, 'raw'):
            for item, rid, counters, external, spare in (
                (1120, 58, {16: 20, 58: 40}, {1007: 40}, {1109: 40}),
                (1109, 58, {16: 30, 58: 60}, {1007: 60}, {1120: 90}),
                (1114, 121, {16: 20, 121: 20}, {1007: 40, 1006: 20}, {}),
            ):
                p = plan(item, 60, ALL, inputs=depth, recipes={item: rid})
                with self.subTest(depth=depth, item=item):
                    self.assertEqual(tuple(st.recipe.id for st in p.stages), (16, rid))
                    self.assertEqual({st.recipe.id: st.cycles for st in p.stages}, counters)
                    self.assertEqual(p.imports, external)
                    self.assertEqual(p.surplus, spare)
                    self.assertEqual(sum(st.outputs.get(item, 0) * st.cycles for st in p.stages), 60)
        # A genuine named fresh feed stops expansion. A startup-only ingredient
        # is not a steady import, even if the final target is the other co-product.
        self.assertEqual(plan(1120, 60, ALL, inputs='raw', imports={1114}, recipes={1120: 58}).imports, {1114: 60})
        with self.assertRaisesRegex(ValueError, 'not an input'):
            plan(1109, 60, ALL, imports={1120}, recipes={1109: 58})
        reform = plan(1114, 60, ALL, inputs='raw', recipes={1114: 121}, imports={1120})
        self.assertEqual(reform.imports, {1120: 60, 1006: 60})

    def test_two_primary_constraints_and_idle_stage_match_closed_form_oracle(self):
        # Vary physical consumers of all shared products. This oracle derives rates
        # from each recipe's native stoichiometry, independently of matrix solving.
        requested = F(13, 7)
        for h, oil, graphite in product((1, 4, 13), (1, 3, 11), (0, 2, 8)):
            cargo = {1120: h, 1114: oil} | ({1109: graphite} if graphite else {})
            consumer = replace(RECIPES[50], inputs=cargo, outputs={1301: 1})
            with self.subTest(h=h, oil=oil, graphite=graphite), patch.dict(RECIPES, {50: consumer}):
                for q, coatings in ((F(1), {}), (F(5, 4), {16: EXTRA})):
                    p = plan(1301, requested, ALL, inputs='raw', recipes={1120: 58}, sprays=coatings)
                    cracking = max(0, F(2 * h - oil, 3), graphite) * requested
                    refining = (oil * requested + cracking) / (2 * q)
                    counts = {st.recipe.id: st.cycles for st in p.stages}
                    self.assertEqual(counts[16], refining)
                    self.assertEqual(counts.get(58, 0), cracking)
                    self.assertEqual(p.imports[1007], 2 * refining)
                    self.assertEqual(p.surplus.get(1120, 0), q * refining + cracking - h * requested)
                    self.assertEqual(p.surplus.get(1109, 0), cracking - graphite * requested)
                    if not graphite:
                        reform = plan(1301, requested, ALL, inputs='raw', recipes={1114: 121}, sprays=coatings)
                        reformed = max(0, F(oil - 2 * h, 3)) * requested
                        plasma = (h * requested + reformed) / q
                        runs = {st.recipe.id: st.cycles for st in reform.stages}
                        self.assertEqual(runs[16], plasma)
                        self.assertEqual(runs.get(121, 0), reformed)
                        self.assertEqual(reform.imports[1007], plasma * 2)
                        self.assertEqual(reform.surplus.get(1114, 0), 2 * q * plasma + reformed - oil * requested)

    def test_spray_directions_charge_return_and_overflow_independently(self):
        for target, rid, loads in ((1120, 58, (180, 120, 300)), (1114, 121, (240, 60, 300))):
            for which, total in zip(('inputs', 'outputs', 'both'), loads):
                for self_feed in (False, True):
                    with self.subTest(target=target, which=which, self_feed=self_feed):
                        policy = replace(SPEED, self_spray=self_feed)
                        p = plan(target, 60, ALL, recipes={target: rid}, sprays={rid: policy}, spray_target=which)
                        st, = p.stages
                        s, r = st.spray, st.recipe
                        self.assertEqual(p.imports[1143], F(total, 74 if self_feed else 60))
                        self.assertEqual(s.mode, 'off' if which == 'outputs' else 'speed')
                        self.assertEqual(s.coats(r, st.feedback.item, demand=True), which != 'outputs')
                        self.assertEqual(s.coats(r, st.feedback.item, demand=False), which != 'inputs')
                        self.assertEqual(st.outputs, net_outputs(r))  # speed never multiplies output per batch
            with self.assertRaisesRegex(ValueError, 'speedup only'):
                plan(target, 60, ALL, recipes={target: rid}, sprays={rid: EXTRA}, spray_target='both')
        # Even an explicit all-painted external-oil annotation can't pre-paint the return belt.
        credited = replace(SPEED, target='inputs', precoated=((1114, F(1)), (1120, F(1))))
        self.assertTrue(credited.coats(RECIPES[58], 1120, demand=True))
        self.assertEqual(credited.per_cycle(RECIPES[58]), F(2, 60))

    def test_painted_plasma_shared_credits_and_unpainted_return(self):
        for item, rid, pool, charges, local, imported in (
            (1120, 58, 1114, 252, 160, {1007: 32}), (1114, 121, 1120, 172, 80, {1007: 32, 1006: 20})
        ):
            opts = dict(inputs='raw', recipes={item: rid}, sprays={16: EXTRA, rid: SPEED})
            p = plan(item, 60, ALL, **opts, spray_target='both')
            plasma, terminal = p.stages
            self.assertEqual(plasma.cycles, 16)
            self.assertEqual(p.imports, imported | {1143: F(charges, 60)})
            self.assertEqual(terminal.spray_rate * 60, local)
            self.assertEqual(dict(terminal.spray.precoated), {pool: 1})
            self.assertFalse(terminal.spray.coats(terminal.recipe, pool, demand=True))
            self.assertTrue(terminal.spray.coats(terminal.recipe, terminal.feedback.item, demand=True))
            output_only = plan(item, 60, ALL, **opts, spray_target='outputs')
            self.assertEqual(output_only.stages[-1].spray.mode, 'off')
            if rid == 58:  # fully pre-coated fresh oil still can't boost a refinery with an uncoated return
                self.assertIsNone(plan(item, 60, ALL, inputs='raw', recipes={item: rid},
                                       sprays={16: EXTRA}, spray_target='outputs').stages[-1].spray)

    def test_research_and_nonpositive_feedback_gates(self):
        for state, message in ((replace(ALL, recipes=ALL.recipes - {58}), 'locked'),
                               (replace(ALL, recipes=ALL.recipes - {87}), 'Splitter'),
                               (replace(ALL, machines=ALL.machines - {2308}), 'refinery')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                plan(1120, 60, state, recipes={1120: 58})
        with patch.dict(RECIPES, {58: replace(RECIPES[58], outputs={1120: 2, 1109: 1})}):
            with self.assertRaisesRegex(ValueError, 'feedback cycle'):
                plan(1109, 60, ALL, recipes={1109: 58})
