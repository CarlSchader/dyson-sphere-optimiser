"""Station constraints, routing and gross return throughput through the public API."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, generate
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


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
        self.assertEqual(full.station_flow.hubs[0].warpers, "box")
        self.assertFalse(full.modules[0].row.ports)
        self.assertIsNone(full.auto_feeds)  # a warper requester is not a spray feed
        fixed = generate("Matrix Lab", 60, warpers="auto", max_stations=1)
        self.assertEqual(fixed.station_flow.hubs[0].warpers, "belt")

    def test_matrix_lab_cli_two_real_requesters_without_a_latitude(self):
        args = ["Matrix Lab", "--optimize", "throughput", "--station", "ils", "--max-stations", "1",
                "--research", "all-no-fog-machines", "--dense", "--warpers", "auto",
                "--proliferator", "3", "--spray-delivery", "auto"]
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        text, = out.getvalue().splitlines()
        _, _, records = read_slice(text)
        counts = Counter(l[0] for _, l, _ in records)
        self.assertEqual((len(records), counts[2104], counts[2103]), (903, 1, 0))
        self.assertEqual((counts[2107], counts[2101], counts[2313]), (2, 2, 5))
        hub, = [p[0] for p, l, _ in records if l[0] == 2104]
        settings = records[hub][2]
        # Four manufacturing ingredients and the produced lab fill all slots.
        self.assertEqual(set(settings[:30:6]), {1101, 1110, 1301, 1202, 2901})
        self.assertIn((2901, 1, 1, 20000), [settings[i:i + 4] for i in range(0, 30, 6)])
        depots = set()
        for item in (1143, 1210):
            # Trace from the requesting distributor through the depot and
            # filtered extractor. A labeled inlet without an arm is not enough.
            (bot, mode), = [(l, t) for _, l, t in records if l[0] == 2107 and l[11] == item]
            self.assertEqual(mode[:4], (2, 2, 150000, 1))
            depot = bot[3]
            depots.add(depot)
            self.assertEqual(records[depot][1][0], 2101)
            self.assertEqual(records[depot][2][10:40], (item,) * 30)
            arm, = [l for _, l, _ in records if l[0] == 2014 and l[3] == depot]
            self.assertEqual(arm[11], item)
            node = arm[2]
            self.assertEqual(records[node][2], (item, 0))
            path = set()
            while node not in (-1, hub):
                pose, links, _ = records[node]
                self.assertEqual(links[0], 2003)
                self.assertNotIn(pose[2:5], path)
                path.add(pose[2:5])
                node = links[2]
            if item == 1210:
                self.assertEqual((node, len(path)), (hub, 3))
                self.assertIn(links[4], range(12))
                port = 192 + 4 * links[4]
                self.assertEqual(settings[port:port + 2], (2, 0))  # tank inlet, no regular slot
            else:
                self.assertEqual(node, -1)
                for p, l, _ in records:
                    if l[0] == 2313:
                        self.assertIn((p[2] - (1 if p[8] == 90 else -1), p[3], 1), path)
        self.assertEqual(len(depots), 2)
        summary = err.getvalue()
        for line in ("Matrix Lab returned to stations: 1125/min", "1275/4/min via box", "104784 kW",
                     "warpers via distributor + box", "in-range Space Warper provider",
                     "in-range proliferator provider",
                     "Automatic warper feeds (including repeats): regular storage 0, requester boxes 1",
                     "Automatic spray feeds (including repeats): reused production hubs 0, requester boxes 1"):
            self.assertIn(line, summary)
        self.assertNotIn("belt input (", summary)

    def test_full_ils_automatic_and_explicit_fallbacks_preserve_output(self):
        profile = RESEARCH["all-no-fog-machines"]
        args = dict(optimize="throughput", station="ils", max_stations=1, research=profile,
                    compact="dense", warpers="auto", proliferator=3, spray_delivery="auto")
        for override, spray, tank, cost in (
            (dict(budget=903), "box", "box", 903),
            (dict(budget=899), "box", "belt", 899),
            (dict(budget=898), "belt", "belt", 898),
            (dict(warpers="belt"), "box", "belt", 899),
            (dict(spray_delivery="belt"), "belt", "box", 902),
            (dict(research=profile.without_technologies(1608)), "belt", "belt", 898),
        ):
            with self.subTest(override=tuple(override), cost=cost):
                result = generate("Matrix Lab", **(args | override))
                module, = result.modules
                self.assertEqual((result.rate, result.spray_rate), (1125, Fraction(1275, 4)))
                self.assertEqual((module.stage.spray.delivery, result.station_flow.hubs[0].warpers), (spray, tank))
                self.assertEqual(result.buildings, cost)
                self.assertEqual(len(module.row.ports), (spray, tank).count("belt"))
                filters = {b.filter_id for b in module.row.buildings if b.item == 2107}
                expected = {i for i, kind in ((1143, spray), (1210, tank)) if kind == "box"}
                self.assertEqual(filters, expected)
        two = generate("Matrix Lab", **(args | dict(max_stations=2)))
        self.assertEqual((two.rate, two.buildings, two.counts[2107]), (2250, 1806, 4))
        self.assertEqual((two.auto_feeds.total, two.auto_feeds.boxes), (2, 2))
        self.assertTrue(all(h.warpers == "box" for h in two.station_flow.hubs))
        dedicated = generate("Matrix Lab", **(args | dict(search="rows", max_stations=2, spray_delivery="ils")))
        self.assertEqual([h.warpers for h in dedicated.station_flow.hubs], ["box", "ils"])
        self.assertEqual(dedicated.counts[2107], 1)
        self.assertFalse(dedicated.modules[0].row.ports)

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
