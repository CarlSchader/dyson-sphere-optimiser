"""Integration checks for stage modes, bounded search and shared-subfactory sizing."""

import math
import unittest
from collections import Counter
from fractions import Fraction
from itertools import combinations, product

from dsp import RESEARCH, generate
from dsp.allocation import Factory, Family, Tile
from dsp.catalog import AUX_MACHINES, MACHINES
from dsp.chain import plan
from dsp.layout import MAX_COUNT, estimate
from dsp.proliferation import Spray


class SpraySearchTests(unittest.TestCase):
    def test_all_stages_or_selected_recipe(self):
        options = dict(inputs="raw", proliferator=3, spray_mode="extra", spray_target="inputs")
        all_stages = generate("Circuit Board", 500, **options)
        self.assertEqual(all_stages.plan.imports, {1001: 320, 1002: 160, 1143: 18})
        self.assertEqual(all_stages.counts[2313], 4)
        scoped = generate("Circuit Board", 500, **options, spray_recipes=[50])
        self.assertEqual(scoped.plan.imports, {1001: 400, 1002: 200, 1143: 10})
        self.assertEqual(scoped.counts[2313], 2)
        self.assertEqual(scoped.search.selected_modes.keys(), {50})
        with self.assertRaisesRegex(ValueError, "Proliferator"):
            generate("Circuit Board", 500, **options, supply={1143: 17})

    def test_self_feed_external_supply_and_power(self):
        result = generate("Iron Ingot", optimize="throughput", supply={1143: "3/2"}, proliferator=3,
                          self_spray=True, spray_mode="extra", spray_target="inputs",
                          spray_delivery="box", station="none")
        self.assertEqual(result.spray_rate, Fraction(3, 2))
        self.assertEqual(result.plan.imports[1001], 111)  # 74 usable charges per supplied item
        self.assertEqual(result.rate, Fraction(555, 4))
        self.assertIn(2107, result.counts)
        self.assertIn(2101, result.counts)
        self.assertEqual(result.counts[2313], 2)
        machines = MACHINES | AUX_MACHINES
        power = sum(machines[i].kw * n * (Fraction(5, 2) if machines[i].kind == "smelter" else 1)
                    for i, n in result.counts.items())
        # The late-game pile sorter unloads four-high from the box. Only the
        # self-coater sees these stacks; the ingredient is a manual belt.
        self.assertEqual(result.power_kw, power + 3 * 90)

    def test_auto_matches_all_nine_two_stage_mode_assignments(self):
        # Fix equipment, then independently exhaust spray modes and stamp lengths.
        choices = [None, Spray(3, "speed", "ils"), Spray(3, "extra", "ils")]
        totals = []
        for modes in product(choices, repeat=2):
            sprays = {i: mode for i, mode in zip((1, 5), modes) if mode}
            trial = plan(1201, 2000, RESEARCH["late"], inputs="raw", sprays=sprays)
            cost = 0
            for stage, machine in zip(trial.stages, (2315, 2305), strict=True):
                estimates = (estimate(stage.recipe, MACHINES[machine], MACHINES[2003], MACHINES[2014],
                                      "ils", n, spray=stage.spray, upgrades=RESEARCH["late"].upgrades)
                             for n in range(1, MAX_COUNT + 1))
                cost += min(math.ceil(stage.cycles / row.capacity) * sum(row.counts.values())
                            for row in estimates)
            totals.append(cost)
        result = generate("Gear", 2000, inputs="raw", search="rows", research="late",
                          proliferator=3, spray_mode="auto", spray_target="auto", use=[2315, 2305, 2003, 2014])
        self.assertEqual(result.buildings, min(totals))
        self.assertEqual(result.search.evaluated, 9)
        self.assertFalse(result.search.truncated)

    def test_mixed_seed_before_large_product_and_budget_status(self):
        args = dict(inputs="raw", proliferator=3, spray_mode="auto", spray_target="auto",
                    search="rows", research="late")
        extremes = generate("Processor", 500, **args, search_budget=3)
        mixed = generate("Processor", 500, **args, search_budget=4)
        self.assertTrue(mixed.search.truncated)
        self.assertEqual(mixed.search.evaluated, 4)
        self.assertEqual({s.spray.mode for s in mixed.plan.stages if s.spray}, {"speed", "extra"})
        self.assertLess(mixed.buildings, extremes.buildings)
        with self.assertRaisesRegex(ValueError, "within search budget"):
            generate("Circuit Board", 100, **args, search_budget=1, supply={1001: 90})
        with self.assertRaisesRegex(ValueError, "Stone"):
            generate("Circuit Board", 100, **args, search_budget=1, supply={1005: 90})
        result = generate("Circuit Board", 100, **args, supply={1001: 90})
        self.assertLessEqual(result.plan.imports[1001], 90)
        self.assertEqual(result.search.evaluated, 27)

    def test_invalid_gear_modes_and_scope_never_silently_disable_spray(self):
        for args in [dict(proliferator=True), dict(proliferator=4), dict(self_spray=True),
                     dict(proliferator=1, spray_delivery="remote"), dict(search_budget=0),
                     dict(proliferator=1, spray_mode="both"), dict(proliferator=1, spray_recipes=[3]),
                     dict(proliferator=3, research="mid"), dict(proliferator=1, research="early"),
                     dict(proliferator=2, research="mid", spray_delivery="ils")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                generate("Iron Ingot", **args)
        with self.assertRaisesRegex(ValueError, "speedup only"):
            generate("Deuterium", proliferator=2, spray_mode="extra")
        auto = generate("Deuterium", proliferator=2, spray_target="auto")
        # Both speed-only routes admit the unpainted and painted policies.
        self.assertEqual((auto.search.graphs, auto.search.evaluated), (2, 4))


class JointSearchTests(unittest.TestCase):
    def test_defaults_match_explicit_joint_and_all(self):
        for item in ("Circuit Board", "Graphene"):
            with self.subTest(item=item):
                default = generate(item, 120, inputs="raw")
                joint = generate(item, 120, inputs="raw", search="joint", research="all")
                self.assertEqual(default.search.method, "joint")
                self.assertEqual(default.research, RESEARCH["all"])
                self.assertEqual(default, joint)
                self.assertEqual(default.combined_blueprint(), joint.combined_blueprint())

    def test_spatial_placement_offers_strict_improvements(self):
        rows = generate("Iron Ingot", 900, station="pls", search="rows")
        joint = generate("Iron Ingot", 900, station="pls", search="joint")
        self.assertEqual(joint.modules[0].design, "spatial")
        self.assertLess(joint.buildings, rows.buildings)
        self.assertLess(joint.footprint, rows.footprint)
        self.assertGreater(joint.search.spatial, 0)
        self.assertTrue(joint.modules[0].blueprint.startswith("BLUEPRINT:"))

    def test_multiple_alternatives_and_recipe_pin(self):
        result = generate("Structure Matrix", 60, inputs="raw", search="joint")
        self.assertEqual(result.search.graphs, 4)
        self.assertFalse(result.search.truncated)
        self.assertTrue({54, 61}.issubset(result.plan.recipe_ids))
        alt = generate("Graphene", 60, inputs="raw", search="joint")
        pinned = generate("Graphene", 60, inputs="raw", search="joint", recipes={1123: 31})
        self.assertEqual(alt.plan.recipe_ids, (32,))
        self.assertEqual(alt.plan.imports, {1011: 60})
        self.assertEqual(alt.plan.surplus, {1120: 30})
        self.assertIn(31, pinned.plan.recipe_ids)
        self.assertLess(alt.buildings, pinned.buildings)

    def test_supply_can_be_avoided_by_an_alternative(self):
        with self.assertRaisesRegex(ValueError, "unbounded"):
            generate("Graphene", optimize="throughput", search="joint", supply={"Sulfuric Acid": 10})
        with self.assertRaisesRegex(ValueError, "unbounded"):
            generate("Gear", optimize="throughput", proliferator=1, spray_target="auto", supply={1141: 1})
        capped = generate("Graphene", optimize="throughput", search="joint", budget=500,
                          supply={"Sulfuric Acid": 10})
        self.assertNotIn(1116, capped.plan.imports)
        self.assertLessEqual(capped.buildings, 500)

    def test_multiple_shared_modules_keep_exclusive_transfers_and_topology(self):
        result = generate("Processor", 30, inputs="raw", search="joint", research="late", intermediates='native')
        self.assertGreaterEqual(sum(bool(m.parts) for m in result.modules), 2)
        self.assertEqual(result.plan.imports, {1001: 60, 1002: 90, 1003: 240})
        self.assertEqual(Counter(s.recipe.id for m in result.modules for s in m.stages),
                         Counter(s.recipe.id for s in result.plan.stages))
        available = set(result.plan.imports)
        for module in result.modules:
            local = set(available)
            for stage in module.stages:
                self.assertLessEqual(stage.recipe.inputs.keys(), local)
                local.update(stage.outputs)
            if module.parts:
                self.assertEqual(len(module.stages), len(module.parts))
                output = module.stage.cycles * next(iter(module.stage.outputs.values()))
                self.assertGreaterEqual(module.row.capacity * module.repeat, output)
                # Copper feeds two stages: it must remain externally accessible.
                self.assertNotIn(3, [s.recipe.id for s in module.stages[:-1]])
            available.update(module.stage.outputs)
        self.assertTrue(result.combined_blueprint().startswith("BLUEPRINT:"))

    def test_joint_throughput_respects_budget_and_next_tick(self):
        args = dict(inputs="raw", search="joint", budget=100)
        result = generate("Processor", optimize="throughput", **args)
        self.assertLessEqual(result.buildings, 100)
        self.assertTrue(any(m.parts for m in result.modules))
        with self.assertRaisesRegex(ValueError, "budget"):
            generate("Processor", result.rate + Fraction(1, 10000), **args)

    def test_sprayed_shared_supplier_is_costed_once(self):
        result = generate("Gear", 60, inputs="raw", search="joint", proliferator=3,
                          spray_mode="extra", spray_target="inputs", spray_recipes=[1])
        m, = result.modules
        self.assertEqual(m.design, "shared")
        self.assertEqual(result.plan.imports, {1001: 48, 1143: Fraction(4, 5)})
        self.assertEqual(result.counts[2313], 1)
        self.assertEqual(result.buildings, m.repeat * len(m.row.buildings))


class AllocationTests(unittest.TestCase):
    def test_overlapping_cuts_match_exhaustive_set_partitions(self):
        # Use real processor dependencies and small synthetic stamps to exercise
        # crossing merges, a binding Pareto trade-off, and a fractional breakpoint.
        unit = plan(1303, 1, RESEARCH["late"], inputs="raw")
        self.assertEqual(unit.recipe_ids, (1, 3, 59, 50, 53, 51))
        specs = [((i,), 10, 10, 1) for i in range(6)] + [
            ((0, 3), 11, 28, 1), ((2, 4), 12, 26, 1), ((3, 5), 17, 8, 1),
            ((4, 5), 18, 6, 1), ((0, 3, 5), 19, 24, 2), ((2, 4, 5), 20, 22, 2),
        ]
        groups = []
        for indices, size, kw, capacity in specs:
            tile = Tile(MACHINES[2304], MACHINES[2013], 1, Fraction(capacity, 2), size, 1, kw,
                        tuple(unit.recipe_ids[i] for i in indices))
            groups.append((indices, Fraction(1), Family([tile])))
        factory = Factory(unit, groups)
        partitions = [p for n in range(1, 7) for p in combinations(specs, n)
                      if sorted(i for indices, *_ in p for i in indices) == list(range(6))]
        for budget in (45, 50, 55, 60):
            costs = [(sum(g[2] for g in p), sum(g[1] for g in p)) for p in partitions]
            expected = min(pair for pair in costs if pair[1] <= budget)
            chosen = factory.choose(Fraction(1, 2), "power", budget)
            self.assertEqual((chosen.primary, chosen.buildings), expected)
        rate = factory.max_rate(130, None)
        best = max(t for t in range(1, 20) if any(
            sum(size * math.ceil(t / capacity) for _, size, _, capacity in p) <= 130 for p in partitions))
        self.assertEqual(rate, Fraction(best, 2))
