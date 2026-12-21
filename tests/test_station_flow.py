from collections import Counter
from dataclasses import replace
from fractions import Fraction
import unittest

from dsp import generate
from dsp.station_flow import lines, summarize


class StationFlowTests(unittest.TestCase):
    def test_scheduled_returns_are_not_installed_rating_or_repeat_count(self):
        result = generate("Processor", 5000, search="rows", max_stations=6, warpers="auto")
        flow = result.station_flow
        hub, = flow.hubs
        self.assertEqual((hub.repeat, flow.stations, flow.ports_used), (3, 3, 9))
        self.assertEqual((hub.warpers, hub.unused, hub.free_storage), ("ils", 9, 1))
        self.assertEqual(flow.returned, 5000)
        self.assertEqual((flow.product_ports, flow.capacity), (3, 21600))
        self.assertEqual(flow.belt_equivalents, Fraction(25, 36))
        report = "\n".join(lines(result))
        self.assertIn("25/36 full-belt equivalents", report)
        self.assertIn("1× Circuit Board feed (stack 4)", report)
        self.assertIn("1× Microcrystalline Component feed (stack 4)", report)
        # No expansion of enormous repeat counts.
        huge = generate("Gear", 10**32, search="rows")
        self.assertEqual(len(huge.station_flow.hubs), 1)
        self.assertEqual(huge.station_flow.returned, 10**32)

    def test_parallel_return_belts_report_only_sustained_product(self):
        result = generate("Processor", optimize="throughput", max_stations=1, warpers="auto",
                          proliferator=3, spray_mode="extra", spray_delivery="belt", spray_target="inputs")
        flow = result.station_flow
        hub, = flow.hubs
        self.assertEqual((hub.unused, hub.free_storage, flow.product_ports), (0, 1, 4))
        self.assertEqual((flow.returned, flow.capacity), (18000, 28800))
        self.assertEqual(flow.belt_equivalents, Fraction(5, 2))
        self.assertEqual(Counter(p.item for p in hub.ports), {1301: 4, 1302: 4, 1303: 4})
        self.assertIn("4× Circuit Board feed (stack 4)", "\n".join(lines(result)))

    def test_returns_follow_real_links_and_emitting_stack_not_station_level(self):
        p = generate("Processor", 120, search="rows", use=[2011, 2001], station_stacking=3)
        hub, = p.station_flow.hubs
        self.assertCountEqual([(a.role, a.stack) for a in hub.ports],
                              [("product", 1), ("ingredient", 4), ("ingredient", 4)])
        self.assertEqual(p.station_flow.capacity, 360)
        self.assertEqual(p.station_flow.belt_equivalents, Fraction(1, 3))
        # Keep the marker, storage, planned rate and count, disconnect the belt.
        module, = p.modules
        bs = module.row.buildings
        buildings = [replace(b, output=-1) if b.output >= 0 and bs[b.output].item == 2104 else b
                     for b in bs]
        detached = replace(module, row=replace(module.row, buildings=buildings))
        missing = summarize(replace(p, modules=(detached,)))
        self.assertEqual((missing.returned, missing.product_ports, missing.capacity), (0, 0, 0))

    def test_multiple_hubs_and_nonproduct_returns(self):
        double = generate("Universe Matrix", 250, search="rows").station_flow
        self.assertEqual((double.stations, double.product_ports, double.capacity), (2, 2, 14400))
        self.assertEqual(double.returned, 250)
        raw = generate("Processor", 30, inputs="raw", search="rows").station_flow
        self.assertEqual((raw.stations, raw.product_ports, raw.returned), (6, 1, 30))
        for item in (1120, 1123):
            split = generate(item, 60, search="rows", recipes={item: 32}).station_flow
            self.assertEqual((split.product_ports, split.returned, split.capacity), (1, 60, 7200))
            other, = [p for p in split.hubs[0].ports if p.role == "other"]
            self.assertNotEqual(other.item, item)

    def test_service_item_as_product_or_ingredient(self):
        for source in ("auto", "belt", "box"):
            p = generate(1210, 60, search="rows", warpers=source).station_flow
            hub, = p.hubs
            self.assertEqual(hub.warpers, "ils" if source == "auto" else source)
            self.assertIn((1210, "supply"), hub.storage)
            self.assertNotIn((1210, "demand"), hub.storage)
            self.assertEqual((p.product_ports, p.returned), (1, 60))
            self.assertEqual(sum(port.role == "warper" for port in hub.ports), int(source != "auto"))
        mixed = generate(1142, 60, search="rows", proliferator=1, spray_mode="extra",
                         spray_target="inputs").station_flow
        roles = [p.role for p in mixed.hubs[0].ports if p.item == 1141]
        self.assertCountEqual(roles, ["ingredient", "spray"])

    def test_inherited_bonus_does_not_report_a_phantom_spray_source(self):
        result = generate("Gear", 60, inputs="raw", search="rows", max_stations=3,
                          proliferator=3, spray_target="outputs", spray_recipes=[1],
                          spray_delivery="pls", self_spray=True)
        iron, gear = result.modules
        self.assertEqual((iron.row.output_coaters, gear.row.output_coaters), (1, 0))
        self.assertEqual(gear.stage.spray_rate, 0)
        self.assertEqual(result.plan.imports, {1001: 48, 1143: Fraction(48, 74)})
        flow = result.station_flow
        self.assertEqual((flow.returned, flow.product_ports, flow.stations), (60, 1, 3))
        feeds = [(h.module, h.kind) for h in flow.hubs for p in h.ports if p.role == "spray"]
        self.assertEqual(feeds, [(1, "pls")])

    def test_painted_product_and_coproduct_are_separate_from_service_belts(self):
        result = generate(1123, 120, recipes={1123: 32}, search="rows", proliferator=3,
                          spray_target="outputs", spray_delivery="ils", warpers="auto")
        module, = result.modules
        self.assertEqual(module.row.output_coaters, 2)
        self.assertEqual(result.counts[2313], 2)
        self.assertEqual(result.plan.imports, {1011: 120, 1143: 3})
        flow = result.station_flow
        self.assertEqual((flow.returned, flow.product_ports, flow.capacity), (120, 1, 7200))
        self.assertEqual({p.item: p.role for p in flow.hubs[0].ports},
                         {1011: "ingredient", 1120: "other", 1123: "product", 1143: "spray"})

    def test_feedback_startup_is_not_a_continuous_ingredient_or_return(self):
        for item, rid in ((1120, 58), (1109, 58), (1114, 121)):
            result = generate(item, 2000, recipes={item: rid}, search="rows", startup="station")
            module, = result.modules
            flow = result.station_flow
            hub, = flow.hubs
            loop = module.stage.feedback
            start, = [p for p in hub.ports if p.role == "startup"]
            self.assertGreater(module.repeat, 1)
            self.assertEqual((flow.startup_ports, flow.product_ports), (module.repeat, module.repeat))
            self.assertEqual((start.item, start.stack, start.capacity), (loop.item, 4, 0))
            self.assertIn((loop.item, "supply"), hub.storage)
            self.assertNotIn(loop.item, result.plan.imports)
            self.assertEqual(flow.returned, result.rate)
            # Confirm the reported native slot is the actual outlet to disable.
            bs = module.row.buildings
            edge, = [b for b in bs if b.input == 0 and b.input_from_slot == start.slot]
            self.assertEqual(edge.params, (loop.item, 0))
            params = bs[0].params
            storage = (params[193 + start.slot * 4] - 1) * 6
            self.assertEqual(params[storage:storage + 2], (loop.item, 1))
            self.assertIn("one-time seed", "\n".join(lines(result)))

    def test_mixed_plasma_and_loop_returns_use_net_quantities_once(self):
        for item, rid, normal, surplus in ((1120, 58, 20, 40), (1114, 121, 40, 20)):
            p = generate(item, 60, recipes={item: rid}, inputs="raw", search="rows", max_stations=2)
            flow = p.station_flow
            self.assertEqual([m.stage.recipe.id for m in p.modules], [16, rid])
            self.assertEqual((flow.returned, flow.product_ports, flow.startup_ports), (60, 2, 0))
            ratings = [port.capacity for h in flow.hubs for port in h.ports if port.role == "product"]
            self.assertEqual(flow.belt_equivalents, normal / ratings[0] + surplus / ratings[1])
            self.assertEqual(p.modules[-1].stage.gross_outputs[item], 3)
            self.assertEqual(p.modules[-1].stage.outputs[item], 1)

    def test_priority_must_actually_return_cargo_before_export(self):
        p = generate(1120, 60, recipes={1120: 58}, startup="belt", search="rows")
        module, = p.modules
        self.assertEqual(p.station_flow.returned, 60)
        # Keep every item marker and arm intact. Removing either the return
        # priority or its precedence over the temporary seed breaks the loop.
        junctions = [i for i, b in enumerate(module.row.buildings) if b.item == 2020]
        self.assertEqual(len(junctions), 2)
        for i in junctions:
            bs = list(module.row.buildings)
            bs[i] = replace(bs[i], params=(0,) * 6)
            broken = replace(module, row=replace(module.row, buildings=bs))
            flow = summarize(replace(p, modules=(broken,)))
            self.assertEqual((flow.returned, flow.product_ports), (0, 0))

    def test_auxiliary_hubs_count_but_loose_belts_do_not(self):
        options = dict(search="rows", proliferator=3, spray_mode="extra", spray_delivery="ils",
                       spray_target="inputs")
        exposed = generate(1143, 60, station="none", **options).station_flow
        self.assertEqual((exposed.stations, exposed.returned, exposed.product_ports), (1, 0, 0))
        station = generate(1143, 60, station="ils", warpers="box", **options).station_flow
        self.assertEqual((station.stations, station.returned, station.product_ports), (2, 60, 1))
        self.assertTrue(all(h.warpers == "box" for h in station.hubs))
        self.assertEqual(Counter(p.role for h in station.hubs for p in h.ports),
                         {"product": 1, "ingredient": 2, "spray": 1, "warper": 2})
