from collections import Counter
from itertools import product
from math import hypot
import unittest

from dsp.array_spray import delivery
from dsp.catalog import MACHINES
from dsp.codec import Building
from dsp.proliferation import Spray
from dsp.stations import station_params
from dsp.upgrades import Upgrades


class ArraySprayTests(unittest.TestCase):
    def test_sources_and_raised_buses(self):
        gear = Upgrades(pile_sorter=5, station_stacking=2)
        buses = ((-11, -15, 15), (11, -14, 13))
        for source, self_feed, banks in product(("belt", "box", "pls", "ils", "reuse"),
                                                (False, True), (buses, buses[:1], buses[1:])):
            with self.subTest(source=source, self_feed=self_feed, banks=banks):
                spray = Spray(3, "extra", "ils" if source == "reuse" else source, self_feed)
                reuse = 1 if source == "reuse" else None
                supply = delivery(spray, MACHINES[2003], MACHINES[2014], station="ils",
                                  reuse_port=reuse, buses=banks, towers=((7, 2),), upgrades=gear)
                params = station_params("ils", [1143] if reuse else [], [], {1: 1143} if reuse else {})
                bs = [Building(2104, 50, 0, 0, params=params), Building(2201, 44, 7, 2)]
                supply.append_to(bs)
                self.assertEqual(Counter(b.item for b in bs[2:]), supply.counts)
                self.assertEqual(bool(supply.source), source in ("ils", "pls"))
                self.assertEqual(bool(supply.ports(supply.left, supply.bottom)), source == "belt")
                self.assertTrue(all(supply.left <= b.x < supply.right and supply.bottom <= b.y < supply.top
                                    for b in bs[2:]))
                poles = [b for b in bs if b.item == 2201]
                for b in bs[2:]:
                    if b.item not in (2003, 2201):
                        self.assertLessEqual(min(hypot(p.x - b.x, p.y - b.y) for p in poles), 8.34)
                by_cell = {(b.x, b.y, b.z): b for b in bs if b.item == 2003}
                self.assertEqual(len(by_cell), supply.counts[2003])
                entry, = [b for b in bs if b.params == (1143, 0)]
                self.assertEqual(entry.input == 0, source == "reuse")
                if source in ("ils", "pls"):
                    self.assertEqual(bs[entry.input].params[328], 3)
                # Both banks share one directed supply, not two independent
                # belts whose ratings could mistakenly be added together.
                visited = set()
                node = entry
                while True:
                    position = node.x, node.y, node.z
                    self.assertNotIn(position, visited)
                    visited.add(position)
                    if node.output < 0:
                        break
                    node = bs[node.output]
                for x, low, high in banks:
                    for y in range(low, high + 1):
                        self.assertIn((x, y, 1), visited)
                        self.assertIn(by_cell[x, y, 1].yaw, (0, 180))
                self.assertEqual(supply.counts.get(2313, 0), int(self_feed))
                if self_feed:
                    coater, = [b for b in bs if b.item == 2313]
                    sign = 1 if coater.yaw == 90 else -1
                    upper = (coater.x - sign, coater.y, 1)
                    self.assertIn(upper, by_cell)
                    self.assertNotIn(upper, visited)
                    for dx in range(-2, 3):
                        self.assertIn((coater.x + dx, coater.y, 0), visited)
                    arm, = [b for b in bs if b.item == 2014 and bs[b.input].item == 2003]
                    self.assertEqual(arm.x, coater.x + 3 * sign)

    def test_off_axis_reuse_leaves_clearance_for_a_warper_depot(self):
        supply = delivery(Spray(3, "extra", "ils", True), MACHINES[2003], MACHINES[2014],
                          station="ils", reuse_port=2, buses=((11, -1, 1),), towers=((7, 2),))
        bs = [Building(2104, 50, 0, 0, params=station_params("ils", [1143], [], {2: 1143}))]
        supply.append_to(bs)
        self.assertFalse(any(abs(b.x) <= 1 and 5 <= b.y <= 7 for b in bs))
        edge, = [b for b in bs if b.input == 0]
        self.assertEqual(edge.input_from_slot, 2)
        self.assertTrue(all(any(b.x == -2 and b.y == y for b in bs) for y in range(4, 19)))

    def test_source_limits_are_per_array_not_per_arm(self):
        # Yellow belts carry 360 unstacked per minute or 1440 from a maxed
        # station. A Mk.I box arm still extracts only 90.
        for kind, expected in (("belt", 360), ("box", 90), ("ils", 1440), ("pls", 1440)):
            supply = delivery(Spray(3, "speed", kind, True), MACHINES[2001], MACHINES[2011],
                              station="pls", reuse_port=None,
                              buses=((11, -13, 1), (-11, -1, 15)), towers=((7, 0),),
                              upgrades=Upgrades(station_stacking=3))
            self.assertEqual(supply.max_rate, expected)
