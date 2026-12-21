from math import hypot
import unittest

from dsp.catalog import MACHINES, RECIPES
from dsp.delivery import delivery
from dsp.layout import row
from dsp.proliferation import Spray
from dsp.upgrades import Upgrades


def belts(buildings, start):
    """Walk a directed supply chain, not the spatially adjacent ingredient lanes."""
    chain = {}
    i = start
    while i != -1:
        b = buildings[i]
        if i in chain or b.item != 2003:
            raise AssertionError("cycle or non-belt in spray supply")
        chain[i] = b
        i = b.output
    return chain


class DeliveryTests(unittest.TestCase):
    def test_filtered_distributor_mount_and_box_extractor(self):
        for feedback, slot in ((False, 7), (True, 4)):
            spray = Spray(2, 'extra', 'box', feedback)
            bs = row(RECIPES[1], MACHINES[2302], MACHINES[2003], MACHINES[2011],
                     'none', 1, spray=spray).buildings
            dist, = [b for b in bs if b.item == 2107]
            depot = bs[dist.input]
            self.assertEqual((depot.item, dist.input_from_slot, dist.input_to_slot), (2101, 13, 0))
            self.assertEqual((dist.x, dist.y, dist.z), (depot.x, depot.y, 1.875))
            self.assertEqual(dist.filter_id, 1142)
            self.assertEqual(dist.params, (0, 2, 150_000, 1) + (0,) * 124)
            self.assertEqual(len(depot.params), 110)
            self.assertEqual(depot.params[1], 9)
            self.assertEqual(depot.params[10:40], (1142,) * 30)
            arm, = [b for b in bs if b.item == 2011 and b.input == dist.input]
            self.assertEqual((arm.input_from_slot, arm.output_to_slot, arm.params), (slot, -1, (1,)))
            self.assertEqual(bs[arm.output].params, (1142, 0))

    def test_self_feed_returns_sprayed_cans_and_supplies_both_banks(self):
        for kind in ('belt', 'box', 'pls', 'ils'):
            spray = Spray(3, 'speed', kind, True)
            bs = row(RECIPES[39], MACHINES[2305], MACHINES[2003], MACHINES[2013],
                     'ils', 2, spray=spray).buildings
            start, = [i for i, b in enumerate(bs) if b.item == 2003 and b.params == (1143, 0)]
            main = belts(bs, start)
            pickups = [b for b in bs if b.item == 2013 and b.input in main]
            arm, = pickups
            self.assertEqual((arm.input_from_slot, arm.output_to_slot), (-1, -1))
            branch = belts(bs, arm.output)
            upper = {(b.x, b.y) for b in main.values() if b.z == 1}
            cargo = [(b.x, b.y) for b in main.values() if b.z == 0]
            head, = [b for b in bs if b.item == 2313 and (b.x, b.y) in cargo]
            self.assertLess(cargo.index((head.x, head.y)), cargo.index((arm.x, arm.y)))
            last = next(reversed(branch.values()))
            self.assertEqual((last.x, last.y, last.z), (head.x - 1, head.y, 1))
            coaters = [b for b in bs if b.item == 2313 and b is not head]
            self.assertEqual({c.yaw for c in coaters}, {90, 270})
            for c in coaters:
                self.assertIn((c.x - 1 if c.yaw == 90 else c.x + 1, c.y), upper)

    def test_hardware_flow_limits(self):
        def maximum(tier, source, feedback):
            return delivery(Spray(tier, 'speed', source, feedback), MACHINES[2003], MACHINES[2011],
                            station='none', stations=(), reuse=False, buses=((2, -2, 2),),
                            towers=((7, 0),), width=18).max_rate

        self.assertEqual(maximum(1, 'belt', False), 1800)
        self.assertEqual(maximum(1, 'belt', True), 90 * 13)  # return sorter cycles
        self.assertEqual(maximum(3, 'pls', True), 1800)
        self.assertEqual(maximum(3, 'box', True), 90)  # one extractor, not two

    def test_stack_height_and_arm_limits_follow_the_spray_source(self):
        def feed(kind, upgrades, sorter=2011, feedback=False):
            return delivery(Spray(1, 'speed', kind, feedback), MACHINES[2003], MACHINES[sorter],
                            station='pls', stations=(5,), reuse=False, buses=((14, -2, 2),),
                            towers=((11, 0),), width=27, upgrades=upgrades)

        for level in range(4):
            upgrades = Upgrades(station_stacking=level)
            for kind in ('ils', 'pls'):
                line = feed(kind, upgrades)
                bs = []
                line.append_to(bs)
                hub, = [b for b in bs if b.item in (2103, 2104)]
                self.assertEqual(hub.params[328], level + 1)
                self.assertEqual(line.max_rate, 1800 * (level + 1))
                self.assertEqual(feed(kind, upgrades, feedback=True).max_rate,
                                 90 * (level + 1) * 13)
            self.assertEqual(feed('belt', upgrades, feedback=True).max_rate, 90 * 13)
            self.assertEqual(feed('box', upgrades).max_rate, 90)
        # Only the pile sorter creates stacks when unloading a depot; level 5
        # remains extractor-limited, even on a 4-high Mk.III belt.
        self.assertEqual(feed('box', Upgrades(pile_sorter=5), 2014).max_rate, 1600)
        self.assertEqual(feed('box', Upgrades(pile_sorter=6), 2014, True).max_rate, 7200)
        self.assertEqual(feed('belt', Upgrades(pile_sorter=6), 2014).max_rate, 1800)

    def test_dedicated_spray_hub_on_a_stationless_row(self):
        for kind, item in [('pls', 2103), ('ils', 2104)]:
            bs = row(RECIPES[1], MACHINES[2302], MACHINES[2003], MACHINES[2011],
                     'none', 1, spray=Spray(1, 'speed', kind)).buildings
            idx, = [i for i, b in enumerate(bs) if b.item == item]
            hub = bs[idx]
            self.assertEqual(hub.params[:3], (1141, 2, 2 if kind == 'ils' else 0))
            self.assertEqual(hub.params[232:234], (1, 1))
            inlet, = [b for b in bs if b.item == 2003 and b.input == idx]
            self.assertEqual(inlet.input_from_slot, 10)
            # A pole at +3,-2 collides with the station even though it powers it.
            nearest = min(hypot(p.x - hub.x, p.y - hub.y) for p in bs if p.item == 2201)
            self.assertGreaterEqual(nearest, 4)
            self.assertLessEqual(nearest, 8)
