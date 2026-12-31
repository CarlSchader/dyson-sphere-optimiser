"""Automatic service ranking applies after net rate and before footprint."""

from collections import Counter
from dataclasses import replace
from fractions import Fraction
import unittest

from dsp import RESEARCH, generate
from dsp.allocation import Factory, Family, SprayFeeds, Tile
from dsp.catalog import MACHINES
from dsp.chain import plan


class AutomaticSprayTests(unittest.TestCase):
    graphite = dict(optimize="throughput", station="ils", max_stations=1,
                    research="all-no-fog-machines", proliferator=3, warpers="auto")

    def test_graphite_uses_box_when_full_rate_leaves_no_ports(self):
        result = generate("Energetic Graphite", **self.graphite, compact="dense")
        module, = result.modules
        hub, = result.station_flow.hubs
        self.assertEqual((result.rate, result.station_flow.returned), (28800, 28800))
        self.assertEqual((hub.unused, hub.free_storage), (0, 2))
        self.assertEqual(Counter(p.role for p in hub.ports), {"ingredient": 8, "product": 4})
        self.assertEqual(module.stage.spray.delivery, "box")
        self.assertEqual(module.row.ports, ())
        self.assertEqual(result.counts[2107], 1)
        self.assertEqual(result.auto_feeds.boxes, 1)
        for source, rate in [("ils", 22500), ("box", 28800), ("belt", 28800)]:
            with self.subTest(source=source):
                forced = generate("Energetic Graphite", **self.graphite, spray_delivery=source, compact="dense")
                self.assertEqual(forced.rate, rate)
                self.assertEqual(forced.modules[0].stage.spray.delivery, source)
                self.assertIsNone(forced.auto_feeds)

    def test_spare_port_and_slot_allow_ils_or_pls_reuse(self):
        for station in ("ils", "pls"):
            with self.subTest(station=station):
                args = self.graphite | dict(station=station, supply={"Coal": 60})
                result = generate("Energetic Graphite", **args)
                self.assertEqual(result.rate, Fraction(75, 2))
                self.assertEqual(result.stations, 1)
                self.assertEqual(result.auto_feeds.reused, 1)
                self.assertEqual(result.modules[0].stage.spray.delivery, station)
                hub, = result.station_flow.hubs
                self.assertIn((1143, "demand"), hub.storage)
                self.assertIn("spray", [p.role for p in hub.ports])
                self.assertNotIn(2107, result.counts)

    def test_short_box_beats_the_manual_inlet_under_a_tight_budget(self):
        profile = RESEARCH["all-no-fog-machines"]
        # The old 2,249-building box was dearer than an exposed inlet.
        # The shorter route now fits within both caps at 2,235 buildings.
        for overrides, source in [
            (dict(budget=2235), "box"), (dict(budget=2248), "box"),
            (dict(research=replace(profile, limit=2235)), "box"),
            (dict(research=profile.without_technologies(1608)), "belt"),
        ]:
            with self.subTest(source=source, budget=overrides.get("budget")):
                result = generate("Energetic Graphite", **(self.graphite | overrides), spray_mode="auto")
                self.assertEqual(result.rate, 28800)
                self.assertEqual(result.policy.delivery, source)
                self.assertEqual(bool(result.modules[0].row.ports), source == "belt")
        smaller = generate("Energetic Graphite", **self.graphite, spray_mode="auto", budget=2234)
        self.assertLess(smaller.rate, 28800)
        self.assertLessEqual(smaller.buildings, 2234)

    def test_dedicated_hub_is_not_reuse_and_loses_to_box(self):
        # A Proliferator Mk.III supply slot cannot also demand Mk.III spray.
        args = dict(optimize="throughput", supply={1142: 30}, proliferator=3)
        no_box = RESEARCH["all"].without_technologies(1608)
        box = generate(1143, **args, max_stations=2)
        dedicated = generate(1143, **args, max_stations=2, research=no_box)
        exposed = generate(1143, **args, max_stations=1, research=no_box)
        self.assertEqual([r.rate for r in (box, dedicated, exposed)], [Fraction(75, 4)] * 3)
        self.assertEqual((box.auto_feeds.boxes, box.stations), (1, 1))
        self.assertEqual((dedicated.auto_feeds.dedicated, dedicated.auto_feeds.reused), (1, 0))
        self.assertEqual(dedicated.stations, 2)
        self.assertEqual([p.role for p in dedicated.station_flow.hubs[1].ports], ["spray"])
        self.assertEqual(exposed.auto_feeds.exposed, 1)

    def test_dual_production_hubs_and_warper_inlet_do_not_count_as_spray_services(self):
        result = generate("Universe Matrix", optimize="throughput", max_stations=2, proliferator=3,
                          warpers="auto", supply={6001: 30})
        self.assertEqual(result.stations, 2)
        self.assertEqual(result.auto_feeds.reused, 1)
        self.assertEqual(result.auto_feeds.total, 1)
        # The full production hub uses a warper requester. The other hub
        # still has room for warpers in regular storage. Neither needs a
        # manual feed, and the warper requester isn't charged as a spray box.
        self.assertCountEqual([hub.warpers for hub in result.station_flow.hubs], ["box", "ils"])
        self.assertFalse(result.modules[0].row.ports)
        self.assertEqual(result.counts[2107], 1)
        self.assertEqual((result.auto_feeds.exposed, result.auto_feeds.boxes), (0, 0))

    def test_folded_array_honors_explicit_ils_spray_and_auto_warper_box(self):
        # The three ingredients and product leave a single slot. Explicit
        # ILS spray takes it, so the warper tank needs a *real* other source.
        result = generate(1126, **self.graphite, spray_delivery="ils", compact="dense")
        module, = result.modules
        self.assertEqual((result.rate, module.design, module.array_lines), (1500, "array", 2))
        self.assertTrue(result.compaction[0].changed)
        self.assertFalse(module.row.ports)
        self.assertIsNone(result.auto_feeds)  # spray source was explicitly chosen
        self.assertEqual(result.station_flow.hubs[0].warpers, "box")
        self.assertEqual([b.filter_id for b in module.row.buildings if b.item == 2107], [1210])

    def test_optional_unsprayed_and_fixed_target_choices_follow_the_objective(self):
        plain = generate("Deuterium", optimize="throughput", max_stations=1, supply={1120: 60},
                         proliferator=3, spray_target="auto")
        self.assertEqual((plain.plan.recipe_ids, plain.rate, plain.spray_rate), ((115,), 60, 0))
        collider = generate('Deuterium', recipes={1121: 40}, optimize='throughput', max_stations=1,
                            supply={1120: 60}, proliferator=3, spray_target='auto')
        self.assertEqual((collider.rate, collider.spray_rate), (30, 0))
        self.assertIsNone(plain.auto_feeds)
        for objective in ("buildings", "footprint", "power"):
            with self.subTest(objective=objective):
                r = generate("Energetic Graphite", 60, optimize=objective, max_stations=1,
                             search="rows", proliferator=3)
                # The shorter requester saves space and a building, but
                # the exposed feed avoids the extra powered extractor.
                self.assertEqual(r.policy.delivery, "belt" if objective == "power" else "box")
                self.assertIsNone(r.auto_feeds)

    def test_repeated_feeds_and_cached_choices_respect_dual_caps(self):
        # Use a tiny family where the same rate is reachable with two reused
        # hubs, one box, or one smaller exposed inlet. Each can be optimal.
        unit = plan(1101, 1, RESEARCH["all"])
        belt = Tile(MACHINES[2302], MACHINES[2013], 1, Fraction(2), 10, 20, 100, (1,),
                    stations=1, delivery="belt", auto_feeds=SprayFeeds(exposed=1))
        box = replace(belt, buildings=14, footprint=25, delivery="box", auto_feeds=SprayFeeds(boxes=1))
        hub = replace(belt, capacity=Fraction(1), buildings=11, footprint=30, delivery="ils",
                      auto_feeds=SprayFeeds(reused=1))
        factory = Factory(unit, [((0,), Fraction(1), Family([belt, box, hub]))])
        self.assertEqual(factory.choose(2, "throughput", 22, 2).feeds.reused, 2)
        self.assertEqual(factory.choose(2, "throughput", 21, 2).feeds.boxes, 1)
        self.assertEqual(factory.choose(2, "throughput", 13, 2).feeds.exposed, 1)
        self.assertEqual(factory.choose(2, "throughput", None, 1).feeds.boxes, 1)
        self.assertEqual(factory.choose(2, "throughput", None).buildings, 10)
        self.assertEqual(factory.choose(2, "footprint", None, 2).buildings, 10)
        self.assertEqual(factory.choose(2, "throughput", None, 2).feeds.reused, 2)
