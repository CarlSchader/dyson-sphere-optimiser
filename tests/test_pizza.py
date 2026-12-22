"""Physical wedge checks on the actual exported records, not just tile pitches."""

from collections import Counter
from fractions import Fraction
from itertools import combinations
from math import cos, dist, sin, tau
import unittest

from dsp import generate
from tests.test_slice_codec import read_slice


def hub_positions(result, areas, header, records):
    """Independent Cartesian reconstruction through native parent areas."""
    hubs = []
    for pose, links, _ in records:
        kind = links[0]
        if kind not in (2103, 2104):
            continue
        _, area, x, y = pose[:4]
        width = 5 * areas[area][3]
        y -= header[2]
        while areas[area][1] >= 0:
            y += areas[area][5]
            area = areas[area][1]
        phi = tau * y / 1000
        for copy in range(result.pizza.slices):
            theta = tau * (x / width + copy / result.pizza.slices)
            xyz = (200 * cos(phi) * cos(theta), 200 * cos(phi) * sin(theta), 200 * sin(phi))
            hubs.append((kind, xyz))
    return hubs


class PizzaPlacementTests(unittest.TestCase):
    def check_export(self, result):
        header, areas, records = read_slice(result.combined_blueprint())
        self.assertEqual(len(areas), len(result.pizza.bands))
        self.assertEqual(result.counts, Counter(links[0] for _, links, _ in records))
        self.assertEqual(len(records), result.buildings)
        self.assertEqual(sum(m.repeat for m in result.modules), len(result.placements))
        offset = 0
        for i, p in enumerate(result.placements):
            band = result.pizza.bands[p.band]
            left, bottom, right, top = p.bounds
            self.assertTrue(0 < left < right <= band.width and 0 < bottom < top < band.height)
            self.assertFalse(p.row.ports)
            for q in result.placements[:i]:
                l, b, r, t = q.bounds
                self.assertFalse(q.band == p.band and left < r and l < right and bottom < t and b < top)
            end = offset + len(p.row.buildings)
            chunk = records[offset:end]
            self.assertTrue(all(areas[pose[1]][3] == band.segments for pose, _, _ in chunk))
            # No sorter, belt, stacked building or station port can acquire a
            # link into its neighbour's records (even within the same band).
            self.assertTrue(all(j == -1 or offset <= j < end for _, links, _ in chunk for j in links[2:4]))
            offset = end
        self.assertEqual(offset, len(records))
        return hub_positions(result, areas, header, records)

    def test_residual_arrays_and_every_neighbor_on_both_hemispheres(self):
        hubs = []
        for side in ("north", "south"):
            with self.subTest(side=side):
                r = generate("Circuit Board", pizza=True, hemisphere=side, optimize="throughput")
                self.assertEqual({p.band for p in r.placements}, {0, 1, 2, 3})
                self.assertGreater(r.rate, 51840)  # homogeneous 3-hub design leaves two bands unused
                self.assertEqual(sum(m.stage.cycles for m in r.modules) * 2, r.rate)
                self.assertEqual(r.hemisphere_rate, 20 * r.rate)
                self.assertEqual(r.station_flow.returned, r.rate)
                hubs.extend(self.check_export(r))
        # Includes inter-band, last/first meridian and opposite-side equator neighbours.
        for (a, one), (b, two) in combinations(hubs, 2):
            self.assertGreater(dist(one, two), 29 if 2104 in (a, b) else 15)

    def test_partial_top_up_preserves_fractional_supply_and_module_balance(self):
        cap = Fraction(110001, 2)
        r = generate(1301, pizza=True, optimize="throughput", supply={1101: cap},
                     max_stations=5, budget=2216)
        self.assertEqual(r.plan.imports, {1101: cap, 1104: cap / 2})
        self.assertEqual(r.rate, r.station_flow.returned)
        self.assertEqual(r.rate, cap)
        self.assertLessEqual(r.buildings, 2216)
        self.assertLessEqual(r.stations, 5)
        cycles = sum(m.stage.cycles for m in r.modules)
        self.assertEqual(cycles, cap / 2)
        self.assertTrue(all(m.stage.cycles <= m.repeat * m.row.capacity for m in r.modules))

    def test_raw_processor_with_exclusive_groups_and_global_bill(self):
        r = generate("Processor", 60, inputs="raw", pizza=True, max_stations=4, budget=101)
        self.assertEqual(r.plan.imports, {1001: 120, 1002: 180, 1003: 480})
        self.assertFalse(r.plan.surplus)
        self.assertTrue(any(m.parts for m in r.modules))
        covered = [s.recipe.id for m in r.modules for s in m.stages]
        self.assertCountEqual(covered, [s.recipe.id for s in r.plan.stages])
        self.assertLessEqual(r.buildings, 101)
        self.assertLessEqual(r.stations, 4)
        self.assertEqual(r.station_flow.returned, 60)
        self.check_export(r)

    def test_narrow_pls_research_limit_is_one_paste_not_per_stamp(self):
        r = generate("Iron Ingot", pizza=True, slices=40, station="pls", mass_construction=1,
                     optimize="throughput")
        self.assertEqual([b.segments for b in r.pizza.bands], [200, 160, 120])
        self.assertLessEqual(r.buildings, 150)
        self.assertEqual(r.counts[2103], r.stations)
        self.assertGreater(r.rate, 0)
        self.assertEqual(r.rate, r.plan.imports[1001])
        hubs = self.check_export(r)
        for (_, a), (_, b) in combinations(hubs, 2):
            self.assertGreater(dist(a, b), 15)
