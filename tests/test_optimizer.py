import unittest
from collections import Counter
from dataclasses import replace
from fractions import Fraction

from dsp import RESEARCH, generate
from dsp.catalog import MACHINES


class GenerationTests(unittest.TestCase):
    def test_default_direct_ils(self):
        result = generate("circuit boards", 120)
        self.assertEqual(result.product, 1301)
        self.assertEqual(result.station, "ils")
        self.assertEqual(result.plan.imports, {1101: 120, 1104: 60})
        module, = result.modules
        self.assertEqual(module.repeat, 1)
        self.assertEqual(module.stage.cycles, 60)
        self.assertGreaterEqual(module.row.capacity, 60)
        self.assertEqual(result.counts[2104], 1)
        self.assertTrue(module.blueprint.startswith("BLUEPRINT:"))

    def test_expansion_overrides_and_surplus(self):
        result = generate(1303, inputs=2, imports=["Microcrystalline Component"])
        self.assertEqual(result.plan.imports, {1101: 120, 1104: 60, 1302: 120})
        self.assertEqual([stage.recipe.id for stage in result.plan.stages], [50, 51])
        raw = generate("Circuit Board", 120, inputs="raw", imports="Iron ingot")
        self.assertEqual(raw.plan.imports, {1101: 120, 1002: 60})
        alternate = generate("Graphene", "12.5", recipes={"Graphene": 32})
        self.assertEqual(alternate.plan.imports, {1011: Fraction(25, 2)})
        self.assertEqual(alternate.plan.surplus, {1120: Fraction(25, 4)})

    def test_coproduct_blueprint_icon_is_the_requested_item(self):
        for result in (generate("Refined Oil", 1), generate("Hydrogen", 1, recipes={"Hydrogen": 32})):
            icon = str(result.product)
            self.assertEqual(result.modules[-1].blueprint.split(",", 3)[2], icon)
            self.assertEqual(result.combined_blueprint().split(",", 3)[2], icon)

    def test_research_station_and_gear(self):
        for preset, station in [("early", "none"), ("mid", "pls"), ("late", "ils"), ("all", "ils")]:
            with self.subTest(research=preset):
                result = generate("Circuit Board", research=preset)
                self.assertEqual(result.station, station)
                self.assertLessEqual(set(result.counts), result.research.machines)
                self.assertEqual(bool(result.modules[0].row.ports), station == "none")
        tech = RESEARCH["mid"].with_technologies("Interstellar Logistics System")
        result = generate("Circuit Board", 180, research=tech,
                          use=["assembler 1", 2012], caps=["belt 1"])
        self.assertEqual(result.station, "ils")
        self.assertEqual(result.counts[2303], 2)
        self.assertIn(2012, result.counts)
        self.assertIn(2001, result.counts)
        with self.assertRaisesRegex(ValueError, "locked"):
            generate("Circuit Board", research="mid", station="ils")
        with self.assertRaisesRegex(ValueError, "locked"):
            generate("Circuit Board", research="early", use=["assembler 2"])
        with self.assertRaisesRegex(ValueError, "restrictions"):
            generate("Circuit Board", use=[2011], caps=[2012])

    def test_repetitions_and_hard_per_paste_limit(self):
        result = generate("Processor", 2000, inputs="raw", mass_construction=1)
        self.assertGreater(result.buildings, 150)
        self.assertTrue(any(m.repeat > 1 for m in result.modules))
        counts = Counter()
        for m in result.modules:
            self.assertLessEqual(len(m.row.buildings), 150)
            self.assertGreaterEqual(m.row.capacity * m.repeat, m.stage.cycles)
            for b in m.row.buildings:
                counts[b.item] += m.repeat
        self.assertEqual(result.counts, counts)
        self.assertEqual(result.power_kw, sum(MACHINES[i].kw * n for i, n in counts.items()))
        self.assertEqual(result.buildings, counts.total())
        with self.assertRaisesRegex(ValueError, "limit"):
            generate("Gear", research=replace(RESEARCH["all"], limit=1))

    def test_white_science_repeats_small_specialized_rows(self):
        result = generate("Universe Matrix", 60, research="all", max_lab_height=1)
        module, = result.modules
        self.assertEqual((module.count, module.repeat), (2, 3))
        self.assertGreaterEqual(module.row.capacity * module.repeat, module.stage.cycles)
        self.assertEqual(result.counts[2104], 2 * module.repeat)

    def test_invalid_requests(self):
        for rate in (True, float("inf"), 0, -1, "1e999999", "nan", "1/0", "1/2/3"):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                generate("Gear", rate)
        for kwargs in (dict(inputs=0), dict(optimize="money"), dict(budget=0),
                       dict(budget=1.5), dict(mass_construction=0), dict(research="unknown"),
                       dict(station="pls2"), dict(use="Iron ore"), dict(supply={"Stone": 10}),
                       dict(caps="unknown machine"), dict(imports=None), dict(supply=["Iron Ingot"])):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                generate("Gear", **kwargs)
        with self.assertRaisesRegex(ValueError, 'Accumulator.*locked'):
            generate('Accumulator (full)', research='mid')

    def test_combined_stamp_respects_limits(self):
        small = generate("Circuit Board", 120, inputs="raw")
        self.assertTrue(small.combined_blueprint().startswith("BLUEPRINT:"))
        large = generate("Processor", 120, inputs="raw", mass_construction=1)
        with self.assertRaisesRegex(ValueError, "limit"):
            large.combined_blueprint()
        with self.assertRaises(ValueError):
            generate("Gear", station="none").combined_blueprint()


class OptimizationTests(unittest.TestCase):
    def test_power_can_prefer_more_low_tier_equipment(self):
        compact = generate("Iron Ingot", 120)
        efficient = generate("Iron Ingot", 120, optimize="power")
        self.assertEqual(compact.counts[2315], 1)  # one Plane Smelter
        self.assertEqual(efficient.counts[2302], 2)  # two Arc Smelters
        self.assertEqual(efficient.counts[2011], 4)  # short Mk.I sorters
        self.assertGreater(efficient.buildings, compact.buildings)
        self.assertLess(efficient.power_kw, compact.power_kw)

    def test_footprint_can_trade_buildings_for_fewer_stamps(self):
        compact = generate("Circuit Board", 5000, research="late")
        small = generate("Circuit Board", 5000, research="late", optimize="footprint")
        self.assertLess(small.footprint, compact.footprint)
        self.assertLess(small.modules[0].repeat, compact.modules[0].repeat)
        self.assertGreater(small.buildings, compact.buildings)
        limited = generate("Circuit Board", 5000, research="late", optimize="footprint", budget=compact.buildings)
        self.assertEqual(limited.footprint, compact.footprint)

    def test_binding_budget_allocated_across_stages(self):
        # Exercise allocation across independent stages, not one joined factory.
        args = dict(inputs='raw', intermediates='native')
        fewest = generate("Circuit Board", 200, **args).buildings
        unconstrained = generate("Circuit Board", 200, optimize="power", **args)
        budget = (fewest + unconstrained.buildings) // 2
        limited = generate("Circuit Board", 200, optimize="power", budget=budget, **args)
        tight = generate("Circuit Board", 200, optimize="power", budget=fewest, **args)
        self.assertLessEqual(limited.buildings, budget)
        self.assertLess(unconstrained.power_kw, limited.power_kw)
        self.assertLess(limited.power_kw, tight.power_kw)
        with self.assertRaisesRegex(ValueError, "budget"):
            generate("Circuit Board", 200, budget=fewest - 1, **args)

    def test_throughput_exact_input_limit_or_infeasible_target(self):
        supplies = {"Iron Ingot": 100, "Copper Ore": "17/4"}
        result = generate("Circuit Board", inputs="raw", optimize="throughput", supply=supplies)
        self.assertEqual(result.rate, Fraction(17, 2))
        self.assertEqual(result.plan.imports, {1101: Fraction(17, 2), 1002: Fraction(17, 4)})
        both = generate("Circuit Board", inputs="raw", optimize="throughput",
                        supply=supplies, budget=result.buildings)
        self.assertEqual(both.rate, result.rate)
        with self.assertRaisesRegex(ValueError, "Copper Ore"):
            generate("Circuit Board", 9, inputs="raw", supply=supplies)

    def test_throughput_fractional_machine_capacity(self):
        args = dict(use="Assembler 1")
        budget = generate("Reinforced Thruster", 1, **args).buildings
        result = generate("Reinforced Thruster", optimize="throughput", budget=budget, **args)
        self.assertEqual(result.rate, Fraction(15, 2))

    def test_throughput_under_factory_budget(self):
        result = generate("Processor", optimize="throughput", inputs="raw", budget=1000,
                          supply={"Silicon Ore": 10000})
        self.assertLessEqual(result.buildings, 1000)
        for m in result.modules:
            self.assertGreaterEqual(m.row.capacity * m.repeat, m.stage.cycles)
        with self.assertRaisesRegex(ValueError, "budget"):
            generate("Processor", result.rate + Fraction(1, 1000), inputs="raw", budget=1000)
        for kwargs in ({}, {"budget": 1}, {"rate": 10, "budget": 1000}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                generate("Gear", optimize="throughput", **kwargs)
