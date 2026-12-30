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

    def test_box_reuses_power_and_steps_past_blocked_cells(self):
        def feed(towers, occupied=frozenset(), self_spray=False):
            return delivery(Spray(3, 'extra', 'box', self_spray), MACHINES[2003], MACHINES[2014],
                            station='ils', reuse_port=None, buses=((11, -1, 1),),
                            towers=towers, occupied=occupied)

        short = feed(((7, 2),))
        self.assertEqual(short._box, (11, 7))
        self.assertFalse(short.towers)  # host pole covers distributor and extractor
        self.assertEqual(short.counts[2003], 7)
        moved = feed(((7, 2), (12, 7)))  # host tower at the closest depot site
        self.assertEqual(moved._box, (11, 10))
        high = feed(((7, 2),), frozenset({(11, 5)}))  # unpainted cargo above the bus
        self.assertEqual(high._box, (11, 11))
        self.assertTrue(high.towers)
        self.assertEqual(high.max_rate, short.max_rate)
        # Self-spray crosses the station. Reserve a north-facing warper bay.
        loop = feed(((7, 2),), frozenset({(0, 8)}), self_spray=True)
        self.assertEqual(loop._box, (-1, 11))
        self.assertTrue(all(y > 8 for _, y, z in loop._path + loop._loop if z < 1))

    def test_two_banks_start_on_the_short_side_and_clear_the_lower_turn(self):
        supply = delivery(Spray(3, 'extra', 'box'), MACHINES[2003], MACHINES[2014],
                          station='ils', reuse_port=None, buses=((11, -13, 13), (-11, -1, 1)),
                          towers=((7, 2), (7, 14), (7, -10), (-7, -2)))
        self.assertEqual(supply._box, (-11, 7))
        self.assertEqual(min(y for _, y, _ in supply._path), -15)
        self.assertEqual(supply._path[-1], (11, 13, 1))
        self.assertLess(supply.top - supply.bottom, 46)

    def test_off_axis_reuse_leaves_clearance_for_a_warper_depot(self):
        supply = delivery(Spray(3, "extra", "ils", True), MACHINES[2003], MACHINES[2014],
                          station="ils", reuse_port=2, buses=((11, -1, 1),), towers=((7, 2),))
        bs = [Building(2104, 50, 0, 0, params=station_params("ils", [1143], [], {2: 1143}))]
        supply.append_to(bs)
        self.assertFalse(any(abs(b.x) <= 1 and 5 <= b.y <= 7 for b in bs))
        edge, = [b for b in bs if b.input == 0]
        self.assertEqual(edge.input_from_slot, 2)
        self.assertTrue(all(any(b.x == -2 and b.y == y for b in bs) for y in range(4, 19)))

    def test_variable_height_compact_bus_preserves_source_and_rates(self):
        for delivery_kind, feedback, top in product(("ils", "pls", "box", "belt", "reuse"),
                                                     (False, True), (3, 24, 35)):
            kind = "ils" if delivery_kind == "reuse" else delivery_kind
            port = 1 if delivery_kind == "reuse" else None
            spray = Spray(3, "extra", kind, feedback)
            with self.subTest(kind=delivery_kind, self_feed=feedback, high=top):
                poles = ((7, top - 3),)
                kwargs = dict(station="ils", reuse_port=port, towers=poles, upgrades=Upgrades(5, 3))
                standard = delivery(spray, MACHINES[2003], MACHINES[2014], buses=((11, -3, 3),), **kwargs)
                feed = delivery(spray, MACHINES[2003], MACHINES[2014], buses=((11, -24, top),),
                                compact=True, clear_y=top, **kwargs)
                self.assertEqual(feed.max_rate, standard.max_rate)
                params = station_params("ils", [1143] if port else [], [], {1: 1143} if port else {})
                bs = [Building(2104, 50, 0, 0, params=params)]
                feed.append_to(bs)
                self.assertEqual(Counter(b.item for b in bs[1:]), feed.counts)
                self.assertTrue(all(feed.left <= b.x < feed.right and feed.bottom <= b.y < feed.top
                                    for b in bs[1:]))
                # The approach stays clear for ground-level cargo and all
                # machine turns are east of x=15. The optional reuse port is
                # the one vertical ground path explicitly reserved by the host.
                self.assertTrue(all(b.x < 15 and (b.y > top or b.z == 1 or port and b.x == 0)
                                    for b in bs[1:]))
                bus = {b.y for b in bs if b.item == 2003 and b.x == 11 and b.z == 1}
                self.assertTrue(set(range(-24, top + 2)) <= bus)
                terminal, = [b for b in bs if b.item == 2003 and b.x == 11 and b.output == -1]
                self.assertEqual((terminal.y, terminal.z, terminal.yaw), (-24, 1, 180))
                if feed.source:
                    self.assertGreaterEqual(feed.source[1], 27)
                    self.assertGreaterEqual(feed.top - feed.bottom, feed.source[1] + 27)
                reached = set(poles)
                for site in reversed(feed.towers):
                    self.assertTrue(any(3 <= hypot(site[0] - x, site[1] - y) <= 17 for x, y in reached))
                    reached.add(site)
                for b in bs[1:]:
                    if b.item not in (2003, 2201):
                        self.assertTrue(any(hypot(b.x - x, b.y - y) < 8.34 for x, y in reached))

    def test_compact_rejects_obstructed_or_unpowered_services(self):
        args = Spray(3, "extra", "box"), MACHINES[2003], MACHINES[2014]
        kwargs = dict(station="ils", reuse_port=None, buses=((11, -24, 24),), towers=((7, 21),))
        with self.assertRaisesRegex(ValueError, "bus"):
            delivery(*args, **kwargs)  # regular arrays still have the old bounds
        with self.assertRaisesRegex(ValueError, "compact"):
            delivery(*args, compact=True, clear_y=23, **kwargs)
        kwargs["towers"] = ((7, -21),)
        with self.assertRaisesRegex(ValueError, "tower"):
            delivery(*args, compact=True, clear_y=24, **kwargs)

    def test_source_limits_are_per_array_not_per_arm(self):
        # Yellow belts carry 360 unstacked per minute or 1440 from a maxed
        # station. A Mk.I box arm still extracts only 90.
        for kind, expected in (("belt", 360), ("box", 90), ("ils", 1440), ("pls", 1440)):
            supply = delivery(Spray(3, "speed", kind, True), MACHINES[2001], MACHINES[2011],
                              station="pls", reuse_port=None,
                              buses=((11, -13, 1), (-11, -1, 15)), towers=((7, 0),),
                              upgrades=Upgrades(station_stacking=3))
            self.assertEqual(supply.max_rate, expected)
