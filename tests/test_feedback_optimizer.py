"""End-to-end steady-state accounting and one-time ignition controls."""

from collections import Counter
from dataclasses import replace
from fractions import Fraction
import unittest

from dsp import RESEARCH, generate
from dsp.catalog import AUX_MACHINES, MACHINES
from dsp.cli import report


class FeedbackOptimizerTests(unittest.TestCase):
    def test_direct_targets_export_only_overflow_with_separate_seed(self):
        for product, recipe, returned, imports, surplus in [
            (1120, 58, 1120, {1114: 60}, {1109: 60}),
            (1109, 58, 1120, {1114: 60}, {1120: 60}),
            (1114, 121, 1114, {1120: 60, 1006: 60}, {}),
        ]:
            for search in ("rows", "joint"):
                with self.subTest(product=product, search=search):
                    r = generate(product, 60, recipes={product: recipe}, search=search)
                    m, = r.modules
                    self.assertEqual(m.stage.recipe.id, recipe)
                    self.assertEqual(r.plan.imports, imports)
                    self.assertEqual(r.plan.surplus, surplus)
                    self.assertEqual(r.station_flow.returned, r.rate)
                    self.assertEqual(m.stage.cycles * m.stage.outputs[returned], 60)
                    self.assertEqual(m.stage.cycles * m.stage.gross_outputs[returned], 180)
                    self.assertEqual(m.stage.cycles * m.stage.gross_inputs[returned], 120)
                    self.assertEqual(r.seeds, {returned: 2 * r.counts[2308]})
                    self.assertEqual(m.seed, 2 * m.count)
                    self.assertEqual(r.counts[2020], m.array_lines * m.repeat)
                    self.assertEqual(m.icon, product)
                    self.assertTrue(m.blueprint.startswith("BLUEPRINT:"))

    def test_station_seed_is_temporary_and_uses_supply_slot(self):
        for station in ("ils", "pls"):
            with self.subTest(station=station):
                r = generate("Refined Oil", 60, recipes={1114: 121}, startup="station", station=station)
                m, = r.modules
                f = r.station_flow
                hub, = f.hubs
                self.assertIn((1114, "supply"), hub.storage)
                self.assertNotIn((1114, "demand"), hub.storage)
                self.assertEqual(f.startup_ports, m.array_lines * m.repeat)
                self.assertEqual(f.product_ports, m.array_lines * m.repeat)
                self.assertEqual(f.returned, 60)
                self.assertEqual(m.row.counts[2020], 2 * m.array_lines)
                slots = [p.slot for p in hub.ports if p.role == "startup"]
                self.assertEqual(len(slots), m.array_lines)
                self.assertIn(f"(numbered 0-11): {slots[0]}", report(r))
                self.assertIn("restore Supply", report(r))
                self.assertIn("clear the output filters", report(r))

    def test_belt_start_and_manual_repetitions(self):
        for station in ("none", "pls"):
            with self.subTest(station=station):
                r = generate("Energetic Graphite", 60, recipes={1109: 58}, startup="belt", station=station)
                m, = r.modules
                self.assertEqual(r.seeds, {1120: 8})
                self.assertEqual(r.station_flow.startup_ports, 0)
                self.assertEqual(sum(p.startswith("startup belt input ") for p in m.row.ports), m.array_lines)
                self.assertIn("Remove the temporary feed", report(r))
                if station != "none":
                    self.assertTrue(r.combined_blueprint().startswith("BLUEPRINT:"))
                    self.assertIn("startup belt input", report(r, combined=True))
        many = generate(1120, 3000, recipes={1120: 58}, search="rows", station="none")
        m, = many.modules
        self.assertGreater(m.repeat, 1)
        self.assertEqual(many.seeds, {1120: m.seed * m.repeat})
        self.assertEqual(many.station_flow.returned, 0)
        self.assertNotIn(1120, many.plan.imports)

    def test_raw_coproduct_supplies_part_of_target(self):
        for target, pins, imports, surplus, quantities in [
            (1120, {1120: 58}, {1007: 40}, {1109: 40}, [20, 40]),
            (1114, {1114: 121, 1120: 16}, {1007: 40, 1006: 20}, {}, [40, 20]),
        ]:
            for depth in (2, "raw"):
                with self.subTest(target=target, depth=depth):
                    result = generate(target, 60, recipes=pins, inputs=depth, startup="station", max_stations=2)
                    self.assertEqual(result.plan.imports, imports)
                    self.assertEqual(result.plan.surplus, surplus)
                    self.assertEqual([s.outputs[target] * s.cycles for s in result.plan.stages], quantities)
                    self.assertEqual(result.station_flow.returned, 60)
                    self.assertEqual(result.station_flow.product_ports, 2)
                    self.assertEqual(result.station_flow.startup_ports, 1)
                    self.assertTrue(result.combined_blueprint().startswith("BLUEPRINT:"))
        with self.assertRaisesRegex(ValueError, "station"):
            generate(1120, 60, recipes={1120: 58}, inputs="raw", max_stations=1)

    def test_upstream_credit_keeps_return_coater_and_both_station_exports(self):
        for target, pins, charges in [(1120, {1120: 58}, 252), (1114, {1114: 121, 1120: 16}, 172)]:
            with self.subTest(target=target):
                cans = Fraction(charges, 60)
                r = generate(target, optimize="throughput", recipes=pins, inputs="raw", startup="station",
                             warpers="auto", supply={1007: 32, 1143: cans}, max_stations=2, proliferator=3)
                self.assertEqual(r.rate, 60)
                self.assertEqual(r.spray_rate, cans)
                self.assertEqual(r.plan.imports[1007], 32)
                self.assertEqual(r.station_flow.returned, 60)
                self.assertTrue(all(h.warpers == "ils" for h in r.station_flow.hubs))
                self.assertEqual({h.module for h in r.station_flow.hubs
                                  if any(p.role == "product" for p in h.ports)}, {1, 2})
                self.assertEqual(r.search.selected_modes[16].mode, "extra")
                loop = r.modules[-1]
                self.assertEqual(loop.stage.spray.mode, "speed")
                self.assertEqual(loop.row.counts[2313], 3 * loop.array_lines)

    def test_physical_input_return_and_net_output_coater_costs(self):
        for target, rid, inputs, outputs, output_fed in [(1120, 58, 3, 2, 3), (1114, 121, 4, 1, 2)]:
            for side, cans in [("inputs", inputs), ("outputs", outputs), ("both", 5)]:
                with self.subTest(target=target, side=side):
                    result = generate(target, 60, recipes={target: rid}, station_stacking=3,
                                      proliferator=3, spray_target=side, use=2013, search="rows")
                    m, = result.modules
                    self.assertEqual(result.spray_rate, cans)
                    self.assertEqual(m.stage.spray.mode, "off" if side == "outputs" else "speed")
                    self.assertEqual(m.stage.cycles, 60)
                    if side == "both":
                        self.assertEqual(m.row.output_coaters, output_fed)
                        # Only the fresh incoming ingredients see 4-high cargo;
                        # the gross discharge, return and overflow use single items.
                        gear = MACHINES | AUX_MACHINES
                        base = sum(gear[i].kw * n for i, n in result.counts.items())
                        charge = (4 - output_fed) * 3 * 90
                        extra = result.counts[2308] * 960 * Fraction(3, 2)
                        self.assertEqual(result.power_kw, base + charge + extra)

    def test_constrained_rate_exact_and_no_free_startup_cargo(self):
        r = generate("Hydrogen", optimize="throughput", recipes={1120: 58}, startup="station",
                     supply={"Refined Oil": "121/2"}, max_stations=1, budget=500)
        self.assertEqual(r.rate, Fraction(121, 2))
        self.assertEqual(r.plan.imports, {1114: r.rate})
        self.assertEqual(r.station_flow.returned, r.rate)
        self.assertLessEqual(r.buildings, 500)
        self.assertLessEqual(r.stations, 1)
        with self.assertRaisesRegex(ValueError, "supply"):
            generate("Hydrogen", 61, recipes={1120: 58}, supply={1114: "121/2"})
        with self.assertRaisesRegex(ValueError, "budget"):
            generate("Hydrogen", 60, recipes={1120: 58}, budget=1)

    def test_standard_route_and_rejection_of_unused_or_locked_options(self):
        standard = generate("Hydrogen", 60)
        self.assertFalse(standard.seeds)
        self.assertNotIn(58, standard.plan.recipe_ids)
        with self.assertRaisesRegex(ValueError, "Splitter"):
            locked = replace(RESEARCH["all"], recipes=RESEARCH["all"].recipes - {87})
            generate(1120, 60, recipes={1120: 58}, research=locked)
        for opts in (dict(startup="station", station="none"), dict(startup="unknown"),
                     dict(research="early"), dict(proliferator=3, spray_mode="extra")):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                generate(1120, 60, recipes={1120: 58}, **opts)
        for startup in ("belt", "station"):
            with self.assertRaisesRegex(ValueError, "startup"):
                generate("Gear", startup=startup)
            # The standard Casimir chain makes enough oil as a co-product,
            # leaving pinned 121 idle. Don't pretend to supply a nonexistent loop.
            with self.assertRaisesRegex(ValueError, "startup"):
                generate(1126, 1, inputs="raw", recipes={1114: 121}, search="rows", startup=startup)

    def test_hydrogen_acceptance_and_dense_fallback(self):
        args = dict(recipes={1120: 58}, optimize="throughput", station="ils", max_stations=1,
                    research="all-no-fog-machines")
        normal = generate("Hydrogen", **args)
        self.assertEqual(normal.rate, 4440)
        for option in (True, "dense"):
            with self.subTest(compact=option):
                result = generate("Hydrogen", compact=option, **args)
                self.assertEqual(result.rate, normal.rate)
                self.assertEqual(result.plan, normal.plan)
                self.assertEqual(result.stations, 1)
                self.assertEqual(result.station_flow.returned, normal.rate)
                self.assertEqual(result.station_flow.product_ports, 4)
                self.assertEqual(result.rate, 15 * result.counts[2308])
                self.assertEqual(result.seeds, {1120: 2 * result.counts[2308]})
                self.assertLessEqual(result.footprint, normal.footprint)
                m, = result.modules
                self.assertEqual(Counter(b.item for b in m.row.buildings), result.counts)
                self.assertEqual(m.array_lines, 4)
