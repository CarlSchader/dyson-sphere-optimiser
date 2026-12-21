import itertools
import unittest
from dataclasses import replace

from dsp.catalog import RESEARCH
from dsp.chain import plan
from dsp.recipes import alternatives


ALL = RESEARCH['all']


class RecipeSearchTests(unittest.TestCase):
    def test_direct_default_first_and_bounded(self):
        self.assertEqual(list(alternatives(1112, ALL)), [{}, {1112: 61}])
        self.assertEqual(list(alternatives(1112, ALL, limit=1)), [{}])
        self.assertEqual(list(alternatives(1303, ALL)), [{}])
        self.assertEqual(list(alternatives(1303, ALL, inputs=2)), [{}])
        # Mining is the raw default for ore, but stone smelting is a real alternative.
        self.assertEqual(list(alternatives(1303, ALL, inputs='raw')), [{}, {1003: 34}])

    def test_exhaustive_small_independent_oracle(self):
        # For yellow science the *only* recipe choices are the two diamonds and
        # two organic crystals. Both choices must be able to change in one plan.
        expected = {
            (diamond, crystal): plan(6003, 1, ALL, inputs='raw', recipes={1112: diamond, 1117: crystal})
            for diamond, crystal in itertools.product((60, 61), (25, 54))
        }
        candidates = list(alternatives(6003, ALL, inputs='raw'))
        self.assertEqual(len(candidates), 4)
        self.assertEqual(candidates[0], {})
        for overrides in candidates:
            key = (overrides.get(1112, 60), overrides.get(1117, 25))
            result = plan(6003, 1, ALL, inputs='raw', recipes=overrides)
            self.assertEqual(result, expected.pop(key))
        self.assertFalse(expected)
        both = plan(6003, 1, ALL, inputs='raw', recipes=candidates[-1])
        self.assertEqual(both.imports, {1012: .5, 1030: 20, 1031: 30, 1000: 10, 1004: 6})

    def test_exhaustive_small_with_dynamic_branches(self):
        # Pure-silicon recipe 37 has two possible silicon sources below it;
        # alternative 62 needs only fractal silicon, not a phantom ore choice.
        candidates = list(alternatives(1113, ALL, inputs='raw'))
        self.assertCountEqual(candidates, [{}, {1003: 34}, {1113: 62}])
        self.assertEqual(candidates, list(alternatives(1113, ALL, inputs='raw')))
        for n in (1, 2, 3, 4):
            self.assertEqual(candidates[:n], list(alternatives(1113, ALL, inputs='raw', limit=n)))

    def test_pins_and_locked_candidates(self):
        self.assertEqual(list(alternatives(1113, ALL, inputs='raw', recipes={1113: 62})), [{1113: 62}])
        self.assertEqual(list(alternatives(1113, ALL, inputs='raw', recipes={1003: 34})), [{1003: 34}])
        self.assertEqual(list(alternatives(1112, ALL, recipes={1112: 60})), [{1112: 60}])
        self.assertEqual(list(alternatives(1112, replace(ALL, recipes=ALL.recipes - {60}))), [{}])
        with self.assertRaisesRegex(ValueError, 'locked'):
            list(alternatives(1112, RESEARCH['early']))
        self.assertEqual(list(alternatives(1120, ALL, recipes={1120: 58})), [{1120: 58}])
        with self.assertRaisesRegex(ValueError, 'cycle'):
            list(alternatives(1120, ALL, inputs='raw', recipes={1120: 58, 1114: 121}))
        self.assertEqual(list(alternatives(1112, RESEARCH['mid'].without_technologies(1102))),
                         [{}, {1112: 61}])
        # The unlocked standard recipe's immediate ingredient can be locked,
        # while a feasible alternate recipe for the target avoids that ingredient.
        no_silicon = replace(ALL, recipes=ALL.recipes - {59})
        self.assertEqual(list(alternatives(1113, no_silicon, inputs='raw')), [{1113: 62}])

    def test_feedback_is_opt_in_and_alternatives_still_respect_inputs(self):
        for item in (1120, 1109, 1114, 6002, 1126):
            for policy in alternatives(item, ALL, inputs='raw'):
                self.assertTrue({58, 121}.isdisjoint(plan(item, 1, ALL, inputs='raw', recipes=policy).recipe_ids))
        self.assertEqual(list(alternatives(1114, ALL, inputs='raw', recipes={1114: 121})),
                         [{1114: 121}, {1114: 121, 1120: 32}, {1114: 121, 1120: 74}])
        self.assertEqual(list(alternatives(1114, ALL, inputs='raw', recipes={1114: 121}, imports={1120})),
                         [{1114: 121}])
        with self.assertRaisesRegex(ValueError, 'Splitter'):
            list(alternatives(1120, replace(ALL, recipes=ALL.recipes - {87}), recipes={1120: 58}))

    def test_supply_optional_vs_required_at_depth(self):
        args = dict(product=1112, research=ALL, inputs='raw')
        self.assertEqual(list(alternatives(**args, imports={1012})), [{1112: 61}])
        self.assertEqual(list(alternatives(**args, optional_imports={1012})), [{}, {1112: 61}])
        self.assertNotIn(1012, plan(**args, rate=1, optional_imports={1012}).imports)
        for name in ('imports', 'optional_imports'):
            with self.assertRaisesRegex(ValueError, 'requested product'):
                list(alternatives(**args, **{name: {1112}}))
        with self.assertRaisesRegex(ValueError, 'not an input'):
            list(alternatives(**args, imports={5002}))
        for bad in (0, True, 1.5):
            with self.assertRaisesRegex(ValueError, 'limit'):
                list(alternatives(**args, limit=bad))

    def test_coproduct_recipes_deduplicated_and_acyclic(self):
        candidates = list(alternatives(1126, ALL, inputs='raw', limit=100))
        self.assertIn({1120: 32}, candidates)
        self.assertIn({1123: 32}, candidates)
        self.assertIn({1120: 74, 1123: 32}, candidates)
        policies = {tuple(sorted(r.items())) for r in candidates}
        self.assertEqual(len(policies), len(candidates))
        for p in candidates:
            result = plan(1126, 1, ALL, inputs='raw', recipes=p)
            self.assertGreaterEqual(len(result.stages), 1)
            self.assertEqual(len(set(result.recipe_ids)), len(result.recipe_ids))
