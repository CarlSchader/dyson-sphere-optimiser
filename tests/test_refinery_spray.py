"""Supply routing shared by single, multi-line and folded feedback heads."""

from collections import Counter
from itertools import product
from math import hypot
import unittest

from dsp.catalog import MACHINES
from dsp.codec import Building
from dsp.proliferation import Spray
from dsp.refinery_spray import delivery
from dsp.stations import station_params
from dsp.upgrades import Upgrades


class RefinerySprayTests(unittest.TestCase):
    def test_external_recycle_and_both_crossings(self):
        for station, mode, source, prime in product(("none", "pls", "ils"), (1, 2, 3),
                                                    ("belt", "box", "pls", "ils"), (False, True)):
            with self.subTest(station=station, mode=mode, source=source, prime=prime):
                loose = station == "none"
                x, inner = (2, 15) if loose else (11, 25)
                poles = ((8, 0),) if loose else ((7, 11), (18, 11))
                offset = 0 if loose else 11
                outer_bus = (x, -offset - 3, offset + 5)
                return_bus = (inner, 2 - offset, 2 + offset)
                # Exercise independent lanes, including an already-coated
                # fresh supply where only the recirculation needs painting.
                buses = tuple(bus for flag, bus in ((2, return_bus), (1, outer_bus)) if mode & flag)
                paint = Spray(3, "speed", source, prime)
                port = 1 if source == station else None
                supply = delivery(paint, MACHINES[2003], MACHINES[2014], station=station,
                                  buses=buses, towers=poles, reuse_port=port, bottom=-offset - 4,
                                  clear_y=offset + 6, upgrades=Upgrades(5, 2))
                bs = []
                if not loose:
                    hub = MACHINES[2104 if station == "ils" else 2103]
                    settings = station_params(station, [1143] if port else [], [], {1: 1143} if port else {})
                    bs.append(Building(hub.id, hub.model, 0, 0, params=settings))
                first = len(bs)
                supply.append_to(bs)
                added = bs[first:]
                self.assertEqual(Counter(b.item for b in added), supply.counts)
                self.assertTrue(all(supply.left <= b.x < supply.right and supply.bottom <= b.y < supply.top
                                    for b in added))
                entry, = [b for b in added if b.params == (1143, 0)]
                self.assertEqual(bool(supply.ports(supply.left, supply.bottom)), source == "belt")
                if source in ("ils", "pls"):
                    self.assertEqual(bs[entry.input].item, 2104 if source == "ils" else 2103)
                visited = set()
                b = entry
                while True:
                    pos = (b.x, b.y, b.z)
                    self.assertNotIn(pos, visited)
                    visited.add(pos)
                    if b.output == -1:
                        break
                    b = bs[b.output]
                for u, low, high in buses:
                    self.assertTrue(all((u, v, 1) in visited for v in range(low, high + 1)))
                if mode == 3:
                    self.assertTrue(all((u, -offset - 5, 1) in visited for u in range(x, inner + 1)))
                if prime:
                    loop, = [b for b in added if b.item == 2313]
                    self.assertEqual(loop.yaw, 90)  # also when the loop lies west of the origin
                    self.assertIn((loop.x, loop.y, 0), visited)
                    self.assertTrue(any((b.x, b.y, b.z) == (loop.x - 1, loop.y, 1) for b in added))
                for b in added:
                    if b.item not in (2003, 2201):
                        self.assertLessEqual(min(hypot(b.x - u, b.y - v)
                                                 for u, v in (*poles, *supply.towers)), 8.34)

    def test_two_buses_share_one_real_source_limit(self):
        for source, rate in (("belt", 360), ("box", 90), ("ils", 1440)):
            kwargs = dict(station="ils", reuse_port=None, towers=((7, 0), (18, 0)),
                          bottom=-4, clear_y=6, upgrades=Upgrades(station_stacking=3))
            args = Spray(3, "speed", source), MACHINES[2001], MACHINES[2011]
            for buses in (((11, -3, 5),), ((25, 2, 2),), ((11, -3, 5), (25, 2, 2))):
                self.assertEqual(delivery(*args, buses=buses, **kwargs).max_rate, rate)
            with self.assertRaises(ValueError):
                delivery(*args, buses=((11, -3, 5), (11, 2, 2)), **kwargs)
