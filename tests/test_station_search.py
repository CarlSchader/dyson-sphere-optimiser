"""Station constraints, routing and gross return throughput through the public API."""

from fractions import Fraction
import unittest

from dsp import RESEARCH, generate
from dsp.cli import report


class StationSearchTests(unittest.TestCase):
    def test_single_processor_hub_chooses_true_return_rate(self):
        result = generate("Processor", optimize="throughput", station="ils", max_stations=1,
                          proliferator=3, spray_target="inputs", warpers="auto")
        module, = result.modules
        self.assertEqual((result.rate, result.stations), (18000, 1))
        self.assertEqual((module.design, module.repeat, module.array_lines), ("array", 1, 4))
        self.assertEqual((module.stage.spray.mode, module.stage.spray.delivery), ("extra", "box"))
        self.assertFalse(module.row.ports)
        self.assertEqual(result.plan.imports, {1301: 28800, 1302: 28800, 1143: 960})
        flow = result.station_flow
        self.assertEqual((flow.returned, flow.capacity, flow.belt_equivalents), (18000, 28800, Fraction(5, 2)))
        self.assertEqual(flow.hubs[0].warpers, "ils")
        self.assertTrue(result.combined_blueprint().startswith("BLUEPRINT:"))

    def test_explicit_spray_sources_obey_station_and_port_constraints(self):
        args = dict(proliferator=3, spray_mode="extra", max_stations=1, optimize="throughput", warpers="auto")
        for source, rate, outputs in [("ils", 13500, 3), ("belt", 18000, 4), ("box", 18000, 4)]:
            with self.subTest(source=source):
                result = generate("Processor", spray_delivery=source, **args)
                self.assertEqual(result.rate, rate)
                self.assertEqual(result.station_flow.product_ports, outputs)
                self.assertEqual(result.modules[0].stage.spray.delivery, source)
                self.assertEqual(bool(result.counts[2107]), source == "box")
                self.assertEqual(bool(result.modules[0].row.ports), source == "belt")
        with self.assertRaisesRegex(ValueError, "station"):
            generate("Processor", spray_delivery="pls", **args)

    def test_auto_delivery_is_selected_and_reported_per_module(self):
        # The smelters can reuse spare station ports. All twelve production
        # ports are busy on the final assembly stamp, so it needs a box.
        result = generate("Circuit Board", inputs="raw", optimize="throughput", max_stations=3,
                          proliferator=1, spray_mode="extra", spray_target="inputs", warpers="auto")
        self.assertEqual(result.stations, 3)
        self.assertEqual(result.rate, 28800)
        self.assertEqual({s.spray.delivery for s in result.plan.stages}, {"ils", "box"})
        self.assertEqual((result.auto_feeds.reused, result.auto_feeds.boxes), (2, 1))
        self.assertEqual(result.plan.imports[1141], result.spray_rate)
        for module in result.modules:
            stage = module.stage
            self.assertEqual(stage.spray, result.search.selected_modes[stage.recipe.id])
            self.assertEqual(bool(module.row.counts.get(2107)), stage.spray.delivery == "box")
        summary = report(result)
        self.assertIn("via mixed sources", summary)
        self.assertIn("proliferator/min via ils", summary)
        self.assertIn("proliferator/min via box", summary)

    def test_warpers_use_real_port_capacity_or_existing_storage(self):
        args = dict(max_stations=1, optimize="throughput")
        regular = generate("Iron Ingot", warpers="ils", **args)
        self.assertEqual(regular.rate, 43200)
        self.assertEqual(regular.station_flow.product_ports, 6)
        for source in ("belt", "box"):
            result = generate("Iron Ingot", warpers=source, **args)
            self.assertEqual((result.rate, result.station_flow.product_ports), (36000, 5))
            self.assertEqual(result.station_flow.hubs[0].warpers, source)
            self.assertEqual(bool(result.counts[2107]), source == "box")
        with self.assertRaisesRegex(ValueError, "storage"):
            generate("Matrix Lab", warpers="ils", **args)
        full = generate("Matrix Lab", warpers="auto", **args)
        self.assertEqual(full.station_flow.hubs[0].warpers, "belt")

    def test_repeated_auxiliary_stations_count_against_the_same_cap(self):
        args = dict(search="rows", station="pls", proliferator=3, spray_mode="extra",
                    spray_delivery="ils", warpers="auto", optimize="throughput")
        with self.assertRaisesRegex(ValueError, "station"):
            generate("Iron Ingot", max_stations=1, **args)
        single = generate("Iron Ingot", max_stations=3, **args)
        double = generate("Iron Ingot", max_stations=4, **args)
        self.assertEqual((single.stations, double.stations), (2, 4))
        self.assertEqual(double.rate, 2 * single.rate)
        self.assertEqual((double.counts[2103], double.counts[2104]), (2, 2))
        self.assertEqual(double.modules[0].repeat, 2)
        self.assertEqual([h.warpers for h in double.station_flow.hubs], ["none", "ils"])
        self.assertEqual(double.search.arrays, 0)

    def test_station_bounded_throughput_prefers_area_then_buildings(self):
        # At the input-limited rate a smaller stamp is worth more buildings,
        # unless the independently binding construction budget rules it out.
        compact = generate("Iron Ingot", 2750, max_stations=1)
        args = dict(optimize="throughput", max_stations=1, supply={"Iron Ore": 2750})
        area = generate("Iron Ingot", **args)
        limited = generate("Iron Ingot", **args, budget=compact.buildings)
        self.assertEqual((area.rate, limited.rate), (2750, 2750))
        self.assertLess(area.footprint, compact.footprint)
        self.assertGreater(area.buildings, compact.buildings)
        self.assertEqual((limited.footprint, limited.buildings), (compact.footprint, compact.buildings))
        with self.assertRaisesRegex(ValueError, "budget"):
            generate("Iron Ingot", 2750, max_stations=1, budget=compact.buildings - 1)

    def test_required_stations_can_be_shared_not_replaced_with_manual_belts(self):
        one = generate("Circuit Board", 120, max_stations=1, inputs="raw")
        self.assertEqual(one.stations, 1)
        self.assertEqual(one.modules[0].design, "shared")
        with self.assertRaisesRegex(ValueError, "station"):
            generate("Circuit Board", 120, max_stations=1, inputs="raw", search="rows")
        for args in [dict(station="none"), dict(research="early"), dict(station="none", proliferator=3,
                     spray_mode="speed", spray_delivery="ils")]:
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "station"):
                generate("Gear", max_stations=1, **args)

    def test_unchanged_unconstrained_search_and_invalid_options(self):
        old = generate("Processor", 60)
        self.assertEqual(old, generate("Processor", 60, max_stations=None, warpers="none"))
        self.assertEqual(old.search.arrays, 0)
        pls = generate("Processor", station="pls")
        self.assertEqual(pls.modules[0].blueprint,
                         generate("Processor", station="pls", warpers="auto").modules[0].blueprint)
        for args in [dict(max_stations=n) for n in (0, -1, 1.5, True)] + [
            dict(warpers="wrong"), dict(warpers="belt", station="pls"),
            dict(warpers="box", research=RESEARCH["all"].without_technologies("Distribution Logistics System")),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                generate("Gear", **args)
