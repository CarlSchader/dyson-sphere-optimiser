"""Public signed-cursor and per-slice API/CLI contracts."""

import io
import re
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from math import ceil

from dsp import RESEARCH, generate, lat_layout, layout, planet, warpers
from dsp.catalog import MACHINES, RECIPES
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


class LatitudeTests(unittest.TestCase):
    def test_signed_target_controls_native_cursor_and_fit(self):
        plain = generate("Circuit Board", 120, search="rows")
        self.assertIsNone(plain.latitude)
        self.assertIsNone(plain.pizza)
        self.assertFalse(plain.placements)
        original = plain.modules[0].row
        for sign in (1, -1):
            with self.subTest(sign=sign):
                factory = generate("Circuit Board", 120, latitude=sign * 40, search="rows")
                module, = factory.modules
                self.assertEqual(factory.latitude.row, sign * 111)
                self.assertEqual(module.row, lat_layout.fit_centered(original, factory.latitude))
                self.assertNotEqual(module.row.buildings, original.buildings)
                self.assertEqual(factory.counts, plain.counts)
                self.assertEqual(factory.plan, plain.plan)
                header, areas, records = read_slice(module.blueprint)
                self.assertEqual([a[3] for a in areas], [160])
                self.assertEqual(header[2], header[5] // 2)
                # A second projection of already adjusted arms would move the sockets again.
                self.assertEqual(read_slice(factory.combined_blueprint()), (header, areas, records))
                self.assertEqual(len(records), factory.buildings)
        self.assertIn("near the equator", report(plain))

    def test_cursor_can_be_closer_to_a_tropic_than_the_station(self):
        # The selection is asymmetric: its centre is only two cells inside
        # the 160-segment band, but the hub and all its hardware fit.
        result = generate(1101, 30, latitude="-29.88", station="ils", use=[2302, 2013])
        self.assertEqual((result.latitude.row, result.latitude.max_row), (-83, -81))
        self.assertEqual((result.buildings, result.rate), (14, 30))
        header, areas, records = read_slice(result.modules[0].blueprint)
        self.assertEqual(areas[0][3], 160)
        station, = [pose for pose, links, _ in records if links[0] == 2104]
        self.assertLess(station[3], header[2])

    def test_placement_is_part_of_selection_not_only_an_export_check(self):
        # The largest unrestricted four-arm design crosses this narrow band.
        options = dict(optimize="throughput", station="ils", max_stations=1,
                       research="all-no-fog-machines", proliferator=3, warpers="auto")
        factory = generate("Processor", latitude=60, **options)
        self.assertEqual(factory.rate, 3975)
        self.assertEqual(factory.stations, 1)
        self.assertEqual(factory.station_flow.returned, factory.rate)
        hub, = factory.station_flow.hubs
        self.assertEqual(hub.warpers, "ils")
        self.assertFalse(any(p.role == "spray" for p in hub.ports))
        self.assertEqual(factory.plan.imports[1143], Fraction(1113, 4))
        module, = factory.modules
        self.assertFalse(module.row.ports)
        self.assertEqual(module.stage.spray.delivery, 'box')
        self.assertEqual((module.count, module.array_lines), (106, 2))
        self.assertEqual(read_slice(module.blueprint)[1][0][3], 100)

    def test_fitted_prices_against_all_straight_rows_with_simultaneous_caps(self):
        # Charge the actual box service and fitted pitch before sizing repetitions.
        research = RESEARCH["all"]
        belt, sorter = MACHINES[2003], MACHINES[2014]
        budget, stations, supply = 200, 2, Fraction(5491, 2)
        site = planet.latitude(40)
        prices = []
        for count in range(1, layout.MAX_COUNT + 1):
            raw = layout.row(RECIPES[5], MACHINES[2318], belt, sorter, "ils", count,
                             upgrades=research.upgrades)
            try:
                row = lat_layout.fit_centered(warpers.fit(raw, "box", belt, sorter, research), site)
            except ValueError:
                continue
            size = len(row.buildings)
            rate = min(supply, row.capacity * min(stations, budget // size))
            if rate:
                repeat = ceil(rate / row.capacity)
                prices.append((-rate, repeat * row.width * row.height, repeat * size, repeat))
        result = generate("Gear", search="rows", latitude=40, optimize="throughput", warpers="box",
                          use=[2318, 2014], max_stations=stations, budget=budget, supply={1101: supply})
        self.assertEqual((-result.rate, result.footprint, result.buildings, result.stations), min(prices))
        self.assertEqual(result.station_flow.hubs[0].warpers, "box")

    def test_combining_rechecks_the_entire_occupied_span(self):
        options = dict(inputs="raw", search="rows")
        good = generate("Circuit Board", latitude=-40, **options)
        header, areas, records = read_slice(good.combined_blueprint())
        self.assertEqual((header[-1], areas[0][3], len(records)), (1, 160, good.buildings))
        narrow = generate("Circuit Board", latitude=60, **options)
        self.assertEqual(len(narrow.modules), 3)
        self.assertTrue(all(read_slice(m.blueprint)[1][0][3] == 100 for m in narrow.modules))
        with self.assertRaisesRegex(ValueError, "omit --combine"):
            narrow.combined_blueprint()
        with self.assertRaisesRegex(ValueError, "band boundary"):
            generate("Circuit Board", latitude="28.8", search="rows")

    def test_belt_only_and_optional_folding(self):
        bare = generate("Gear", station="none", latitude=0, search="rows")
        self.assertEqual(bare.latitude.row, 0)
        self.assertIn("west input", report(bare))
        self.assertNotIn("near the equator", report(bare))
        options = dict(recipes={"Graphene": 32}, latitude=40, station="ils",
                       max_stations=1, optimize="throughput")
        dense = generate("Graphene", compact="dense", **options)
        self.assertGreater(dense.compaction[0].tested, 0)
        self.assertEqual(dense.rate, generate("Graphene", **options).rate)
        module, = dense.modules
        self.assertEqual(module.row, lat_layout.fit_centered(module.original_row, dense.latitude))
        self.assertEqual(read_slice(dense.combined_blueprint()), read_slice(module.blueprint))


class PizzaAPITests(unittest.TestCase):
    def test_throughput_splits_production_and_spray_once_across_designs(self):
        result = generate("Graphene", recipes={"Graphene": 32}, research="all-no-fog-machines",
                          pizza=True, optimize="throughput", proliferator=3, spray_mode="auto", warpers="auto")
        self.assertEqual((result.pizza.slices, result.pizza.hemisphere), (20, "north"))
        self.assertEqual(result.hemisphere_rate, 20 * result.rate)
        self.assertEqual(result.planet_rate, 40 * result.rate)
        self.assertGreater(len(result.modules), 1)
        totals = Counter(b.item for p in result.placements for b in p.row.buildings)
        self.assertEqual(totals, result.counts)
        self.assertEqual(result.station_flow.returned, result.rate)
        self.assertTrue(all(h.warpers == "ils" for h in result.station_flow.hubs))
        self.assertFalse(any(p.row.ports for p in result.placements))
        self.assertEqual(result.plan.imports[1011], result.rate)
        self.assertEqual(result.plan.surplus, {1120: result.rate / 2})
        self.assertEqual(sum(m.stage.cycles for m in result.modules), result.plan.stages[0].cycles)
        self.assertEqual(sum(m.stage.spray_rate for m in result.modules), result.plan.imports[1143])
        for m in result.modules:
            self.assertLessEqual(m.stage.cycles, m.row.capacity * m.repeat)
            with self.assertRaisesRegex(ValueError, "combined_blueprint"):
                _ = m.blueprint

    def test_caps_and_research_apply_to_one_paste(self):
        result = generate("Circuit Board", pizza=True, search="rows", max_stations=1,
                          supply={"Copper Ingot": "301/2"}, budget=120, optimize="throughput")
        self.assertEqual(result.rate, 301)
        self.assertEqual(result.stations, 1)
        self.assertLessEqual(result.buildings, 120)
        small = generate("Gear", pizza=True, search="rows", mass_construction=1, optimize="throughput")
        self.assertLessEqual(small.buildings, small.research.limit)
        with self.assertRaisesRegex(ValueError, "pizza slice"):
            generate("Gear", 10**6, pizza=True, search="rows", mass_construction=1)

    def test_starter_stock_and_stacked_labs_are_preserved(self):
        for placement in (dict(latitude=40), dict(pizza=True)):
            with self.subTest(placement=placement):
                loop = generate("Hydrogen", 60, search="rows", recipes={"Hydrogen": 58},
                                startup="station", **placement)
                self.assertEqual(loop.seeds, {1120: 8})
                self.assertEqual(loop.station_flow.startup_ports, 1)
                self.assertEqual(loop.station_flow.returned, loop.rate)
                science = generate("Blue Matrix", 140, search="rows", research="late", station="pls",
                                   max_lab_height=5, **placement)
                self.assertEqual(science.modules[0].lab_layers, (4, 3))
                self.assertEqual(science.counts[2901], 7)

    def test_invalid_or_incompatible_placement(self):
        for options in (dict(slices=10), dict(hemisphere="south"), dict(pizza=1),
                        dict(latitude=True), dict(latitude=90), dict(latitude="nan"),
                        dict(pizza=True, latitude=0), dict(pizza=True, slices=10.0),
                        dict(pizza=True, slices=3), dict(pizza=True, hemisphere="east"),
                        dict(pizza=True, compact="dense"), dict(pizza=True, station="none"),
                        dict(pizza=True, research="early"), dict(pizza=True, warpers="belt"),
                        dict(pizza=True, startup="belt"),
                        dict(pizza=True, proliferator=2, spray_delivery="belt")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                generate("Gear", **options)


class PlacementCommandTests(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        return out.getvalue(), err.getvalue()

    def test_list_bands_and_signed_combined_cursor(self):
        data, err = self.run_cli("--list", "bands")
        self.assertFalse(err)
        self.assertIn("29.16°..46.8° | 81..130 | 160 | 800", data)
        self.assertIn("88.2°", data)
        raw, text = self.run_cli("Iron Ingot", "--search", "rows", "--latitude", "-40", "--combine",
                                 "--proliferator", "3", "--spray-delivery", "belt")
        self.assertIn("snapped to -39.96° (row -111, 160 segments", text)
        self.assertIn("cursor of the packed factory", text)
        self.assertNotIn("near the equator", text)
        _, areas, records = read_slice(raw.strip())
        self.assertEqual(areas[0][3], 160)
        x, y = map(int, re.search(r"spray belt input \((\d+),(\d+)\)", text).groups())
        self.assertTrue(any(pose[2:5] == (x, y, 0) and links[0] == 2003 and params == (1143, 0)
                            for pose, links, params in records))

    def test_one_southern_slice_with_explicit_and_implicit_combine(self):
        args = ("Circuit Board", "--pizza", "--hemisphere", "south", "--slices", "40", "--search", "rows")
        raw, text = self.run_cli(*args)
        self.assertRegex(raw, r"\ABLUEPRINT:[^\r\n]+\n\Z")
        self.assertEqual(read_slice(raw.strip())[0][-2:], (2, 3))
        self.assertEqual((raw, ""), self.run_cli(*args, "--format", "blueprints", "--combine"))
        self.assertEqual(("", text), self.run_cli(*args, "--format", "report"))
        for part in ("40 slices per hemisphere (9° each)", "per slice", "northwest cursor corner",
                     "step east 25 equatorial cells", "cells in bounding boxes", "40 copies): 2400/min",
                     "80 copies): 4800/min", "--hemisphere north", "One paste per slice"):
            self.assertIn(part, text)
        self.assertNotIn("near the equator", text)

    def test_errors_do_not_emit_partial_pastes(self):
        for args in (("Gear", "--pizza", "--latitude", "0"), ("Gear", "--slices", "20"),
                     ("Gear", "--hemisphere", "north"), ("Gear", "--pizza", "--compact"),
                     ("Gear", "--pizza", "--slices", "3"), ("Gear", "--pizza", "--station", "none"),
                     ("--list", "bands", "--pizza"), ("--export-research", "--latitude", "-40"),
                     ("Circuit Board", "--search", "rows", "--inputs", "raw", "--latitude", "60", "--combine")):
            out, err = io.StringIO(), io.StringIO()
            with self.subTest(args=args), redirect_stdout(out), redirect_stderr(err):
                with self.assertRaises(SystemExit) as failure:
                    main(args)
                self.assertEqual(failure.exception.code, 2)
                self.assertFalse(out.getvalue())
                self.assertIn("error:", err.getvalue())
