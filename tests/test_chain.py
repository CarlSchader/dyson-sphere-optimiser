import unittest
from collections import defaultdict
from dataclasses import replace
from fractions import Fraction
from unittest.mock import patch

from dsp.catalog import RECIPES, RESEARCH
from dsp.chain import RAW, plan


ALL = RESEARCH["all"]


def cycles(p):
    return {stage.recipe.id: stage.cycles for stage in p.stages}


class ChainTests(unittest.TestCase):
    def test_direct_and_exact_fractional_output(self):
        p = plan(1301, Fraction(13, 7), ALL)
        self.assertEqual(p, plan(1301, Fraction(13, 7), ALL, inputs=1))
        self.assertEqual(cycles(p), {50: Fraction(13, 14)})
        self.assertEqual(p.imports, {1101: Fraction(13, 7), 1104: Fraction(13, 14)})
        self.assertEqual(p.surplus, {})

    def test_processor_depth_and_shared_copper(self):
        direct = plan(1303, 60, ALL)
        self.assertEqual(direct.imports, {1301: 120, 1302: 120})
        partial = plan(1303, 60, ALL, inputs=2)
        self.assertEqual(cycles(partial), {50: 60, 53: 120, 51: 60})
        self.assertEqual(partial.imports, {1101: 120, 1104: 180, 1105: 240})
        raw = plan(1303, 60, ALL, inputs="raw")
        self.assertEqual(cycles(raw), {1: 120, 3: 180, 59: 240, 50: 60, 53: 120, 51: 60})
        self.assertEqual(raw.imports, {1001: 120, 1002: 180, 1003: 480})
        self.assertEqual(raw, plan(1303, 60, ALL, inputs=3))
        self.assertEqual(len(raw.stages), 6)
        self.assertEqual(raw.stages[-1].recipe.id, 51)

    def test_shortest_distance_frontier_supplies_all_consumers(self):
        # Iron ingots are both direct motor inputs and nested gear inputs.
        p = plan(1203, 60, RESEARCH["early"], inputs=2)
        self.assertEqual(cycles(p), {1: 180, 5: 60, 6: 30, 97: 60})
        self.assertEqual(p.imports, {1001: 180, 1102: 60, 1104: 30})
        external = plan(1203, 60, ALL, inputs="raw", imports=frozenset({1101}))
        self.assertEqual(external.imports, {1101: 180, 1001: 60, 1002: 30})
        turbine = plan(1204, 1, ALL, inputs="raw")
        self.assertEqual(turbine.imports, {1001: 10, 1002: 2})

    def test_alternate_recipe_and_mineable_frontier(self):
        stone = plan(1303, 1, ALL, inputs="raw", recipes={1003: 34})
        self.assertEqual(stone.imports, {1001: 2, 1002: 3, 1005: 80})
        self.assertEqual(plan(1003, 1, ALL).imports, {1005: 10})
        self.assertEqual(plan(1210, 8, ALL, recipes={1210: 79}).imports, {6005: 1})
        alternative = plan(1206, 1, ALL, inputs="raw", recipes={1206: 100})
        self.assertEqual(alternative.imports, {1016: 10, 1002: 2})

    def test_net_byproducts_and_never_double_count_split_cycles(self):
        oil = plan(1114, 60, ALL)
        self.assertEqual(oil.imports, {1007: 60})
        self.assertEqual(oil.surplus, {1120: 30})
        red = plan(6002, 1, ALL, inputs="raw")
        self.assertEqual(red.imports, {1006: 4, 1007: 4})
        self.assertEqual(red.surplus, {1114: 4})
        # One refinery supplies both hydrogen and all refined oil in this chain.
        casimir = plan(1126, 1, ALL, inputs="raw")
        self.assertEqual(cycles(casimir)[16], 12)
        self.assertEqual(casimir.surplus, {1114: Fraction(35, 2)})
        # Fire ice is needed for graphene. Its hydrogen offsets refinery demand.
        ice = plan(1126, 1, ALL, inputs="raw", recipes={1123: 32})
        self.assertEqual(cycles(ice)[16], 11)
        self.assertEqual(ice.imports[1011], 2)
        self.assertEqual(ice.surplus, {1114: 17})
        # When fire ice is chosen *for hydrogen*, use its graphene too.
        hydrogen = plan(1126, 1, ALL, inputs="raw", recipes={1120: 32})
        self.assertEqual(cycles(hydrogen)[16], Fraction(5, 2))
        self.assertEqual(hydrogen.imports[1011], 19)
        self.assertEqual(hydrogen.surplus, {1123: 17})

    def test_balanced_coproduct_eliminates_unnecessary_refinery(self):
        # The collider already makes all the hydrogen for antimatter rods.
        p = plan(1803, 2, ALL, inputs=2)
        self.assertNotIn(16, cycles(p))
        self.assertEqual(cycles(p)[74], 6)
        self.assertEqual(p.imports[1208], 12)
        self.assertNotIn(1120, p.imports)
        self.assertEqual(p.surplus, {})

    def test_raw_is_not_a_fallback_for_unavailable_production(self):
        with self.assertRaisesRegex(ValueError, "locked"):
            plan(1303, 1, RESEARCH["early"])
        mid = RESEARCH["mid"]
        self.assertEqual(plan(1406, 1, mid).imports, {1107: 5, 1204: 5})
        with self.assertRaisesRegex(ValueError, "Titanium Alloy.*locked"):
            plan(1406, 1, mid, inputs="raw")
        result = plan(1406, 1, mid, inputs="raw", imports=frozenset({1107}))
        self.assertEqual(result.imports, {1107: 5, 1001: 50, 1002: 10})
        with self.assertRaisesRegex(ValueError, "smelter"):
            plan(1301, 1, replace(mid, machines=mid.machines - {2302}), inputs="raw")
        without_charging = ALL.without_technologies(1512)
        with self.assertRaisesRegex(ValueError, 'Accumulator.*locked'):
            plan(2105, 1, without_charging, inputs='raw')
        imported = plan(2105, 1, without_charging, inputs='raw', imports={2207})
        self.assertEqual(imported.imports[2207], 20)
        with self.assertRaisesRegex(ValueError, "No supported recipe"):
            plan(1001, 1, ALL)

    def test_accept_positive_seeded_loop_but_reject_cross_module_cycles(self):
        for item, rid in ((1120, 58), (1109, 58), (1114, 121)):
            with self.subTest(recipe=rid):
                stage, = plan(item, 1, ALL, recipes={item: rid}).stages
                self.assertEqual(stage.outputs[item], 1)
                self.assertEqual(stage.feedback.seed, 2)
        with self.assertRaisesRegex(ValueError, 'cycle across modules'):
            plan(1120, 1, ALL, inputs='raw', recipes={1120: 58, 1114: 121})
        # A cycle across distinct recipes is unsafe even without a self-loop.
        with patch.dict(RECIPES, {1: replace(RECIPES[1], inputs={1201: 1})}):
            with self.assertRaisesRegex(ValueError, "cycle"):
                plan(1201, 1, ALL, inputs="raw")

    def test_reject_bad_constraints(self):
        for inputs in (-1, 0, True, 1.0, "everything"):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                plan(1301, 10, ALL, inputs=inputs)
        for rate in (0, -1, True, float("nan"), "1e99999"):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                plan(1301, rate, ALL)
        for constraints in (
            {"imports": {1301}}, {"imports": {99999}}, {"imports": {1001}},
            {"recipes": {1301: 51}}, {"recipes": {1301: 999}}, {"recipes": {1101: 1}},
            {"inputs": "raw", "recipes": {1101: 1}, "imports": {1101}},
        ):
            with self.subTest(constraints=constraints), self.assertRaises(ValueError):
                plan(1301, 1, ALL, **constraints)
        with self.assertRaisesRegex(ValueError, "locked"):
            plan(1210, 8, ALL.without_technologies(1705), recipes={1210: 79})

    def test_every_standard_chain_is_balanced_suppliers_first(self):
        rate = Fraction(11, 13)
        products = {i for r in RECIPES.values() for i in r.outputs} | {2207}
        for item in products:
            with self.subTest(item=item):
                p = plan(item, rate, ALL, inputs='raw')
                self.assertLessEqual(p.imports.keys(), RAW)
                self.assertEqual(len(p.stages), len(cycles(p)))
                inventory = defaultdict(Fraction, p.imports)
                for stage in p.stages:
                    self.assertGreater(stage.cycles, 0)
                    self.assertIsInstance(stage.cycles, Fraction)
                    for i, n in stage.inputs.items():
                        inventory[i] -= stage.cycles * n
                        self.assertGreaterEqual(inventory[i], 0)
                    for i, n in stage.outputs.items():
                        inventory[i] += stage.cycles * n
                inventory[item] -= rate
                self.assertEqual({i: n for i, n in inventory.items() if n}, p.surplus)
