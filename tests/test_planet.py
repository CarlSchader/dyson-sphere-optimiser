import math
import unittest
from fractions import Fraction as F

from dsp.planet import (BANDS, CELL_METRES, DEGREES_PER_ROW, MAX_LATITUDE, SUPPORTED_SLICES,
                        band_at_row, latitude, pizza_spec, scale_range, scale_x)


class PlanetTests(unittest.TestCase):
    def test_all_native_rings_and_signed_boundary_inclusivity(self):
        # Independent published per-hemisphere layout: (height excluding
        # the separate common equator, small cells around the parallel).
        measured = [(80, 1000), (50, 800), (25, 600), (25, 500), (15, 400), (15, 300),
                    (10, 200), (10, 160), (5, 100), (5, 80), (5, 40)]
        edge = 0
        self.assertEqual(len(BANDS), len(measured))
        for i, (height, cells) in enumerate(measured):
            q = BANDS[i]
            self.assertEqual((q.index, q.first_row, q.last_row, q.cells, q.segments),
                             (i, edge + 1 if i else 0, edge + height, cells, cells // 5))
            for r in range(edge + 1, edge + height + 1):
                for sign in (-1, 1):
                    self.assertEqual(band_at_row(sign * r), q)
                    loc = latitude(sign * r * F(9, 25))
                    self.assertEqual((loc.band, loc.row, loc.segments), (q, sign * r, q.segments))
                    self.assertLessEqual(loc.min_row, sign * r)
                    self.assertLessEqual(sign * r, loc.max_row)
            if i:
                for sign in (-1, 1):
                    self.assertEqual(band_at_row(sign * edge), BANDS[i - 1])
                    self.assertEqual(band_at_row(sign * (edge + F(1, 10))), q)
            edge += height
        self.assertEqual(edge, 245)
        self.assertEqual(band_at_row(0).segments, 200)
        self.assertEqual(DEGREES_PER_ROW, F(9, 25))
        self.assertEqual(MAX_LATITUDE, F(441, 5))

    def test_paste_cursor_rounds_symmetrically_and_preserves_request(self):
        self.assertEqual(latitude('-0'), latitude(0))
        self.assertEqual((latitude(0).min_row, latitude(0).max_row), (-80, 80))
        for value, row in (('44.82', 125), (45, 125), ('801/20', 111), (40, 111),
                           ('.1800000', 1), ('.179999999', 0), ('28.8', 80), ('28.9799', 80),
                           ('28.98', 81), ('46.8', 130), ('55.8', 155), ('64.8', 180), ('88.2', 245)):
            angle = F(value)
            for sign in (-1, 1):
                with self.subTest(value=value, sign=sign):
                    loc = latitude(sign * angle)
                    self.assertEqual(loc.row, sign * row)
                    self.assertEqual(loc.requested, sign * angle)
                    self.assertEqual(loc.degrees, sign * row * DEGREES_PER_ROW)
                    self.assertEqual(loc.requested_row * DEGREES_PER_ROW, loc.requested)
                    self.assertLessEqual(abs(loc.degrees - loc.requested), F(9, 50))
        self.assertEqual((latitude('-40').min_row, latitude('-40').max_row), (-130, -81))
        self.assertEqual((latitude(40.0).min_row, latitude(40.0).max_row), (81, 130))

    def test_cell_metric_both_wider_and_narrower_not_cumulative(self):
        # Radius-200 ideal sphere: north/south cell subtends the same angle
        # everywhere. Circumference of a parallel divided by its *actual* small
        # cell count gives the E/W cell size on that ring (not the shorter chord).
        self.assertAlmostEqual(CELL_METRES, 1.2566370614359172)
        for r, cells in ((0, 1000), (80, 1000), (81, 800), (130, 800),
                         (131, 600), (155, 600), (156, 500), (180, 500), (241, 40)):
            phi = math.radians(r * .36)
            m = math.tau * (200 * math.cos(phi)) / cells
            self.assertAlmostEqual(scale_x(r) * CELL_METRES, m)
            self.assertEqual(scale_x(r), scale_x(-r))
        self.assertGreater(scale_x(81), 1)  # critical for stretched sorter contacts
        self.assertLess(scale_x(80), 1)
        self.assertLess(scale_x(180), .852)
        wider = scale_x(80, 160)  # poleward one-sided edge, NOT the default band of row 80
        self.assertAlmostEqual(wider / scale_x(80), 1.25)
        self.assertEqual(scale_range(-80, 80, 200), (scale_x(80), 1))
        self.assertEqual(scale_range(81, 130, 160), scale_range(-130, -81, 160))
        self.assertEqual(scale_range(F(163, 2), 125, 160), (scale_x(125), scale_x(F(163, 2))))

    def test_native_slice_pitches_and_unoccupied_seams(self):
        expected = [(1, 80, 50), (81, 130, 40), (131, 155, 30), (156, 180, 25)]
        n, s = pizza_spec(), pizza_spec(hemisphere='south')
        self.assertEqual(n.max_latitude, F(324, 5))
        self.assertEqual(n.angle, 18)
        self.assertEqual([(b.min_row, b.max_row, b.width) for b in n.bands], expected)
        self.assertEqual([(b.min_row, b.max_row, b.width) for b in s.bands], [(-b, -a, w) for a, b, w in expected])
        self.assertEqual(n.bands[-1].center_x, F(25, 2))  # don't independently round the middle of each area
        for sector in (s, n):
            visited = [b.min_row + local for b in sector.bands for local in range(b.height)]
            self.assertEqual(len(visited), len(set(visited)))
            self.assertEqual(set(visited), set(range(-180, 0) if sector is s else range(1, 181)))
            self.assertTrue(all(band_at_row(b.min_row + y).segments == b.segments
                                for b in sector.bands for y in range(b.height)))
        for count in SUPPORTED_SLICES:
            sector = pizza_spec(count)
            for b in sector.bands:
                # Every wedge shifts by an exact number of *major* segments;
                # the common western meridian at any rotation is identical in all bands.
                self.assertEqual(b.width % 5, 0)
                self.assertEqual(b.width * count, b.cells)
                for k in range(count + 1):
                    self.assertEqual(F(360 * k * b.width, b.cells), k * sector.angle)
        other = pizza_spec(40)
        self.assertEqual((other.angle, other.max_latitude), (9, F(279, 5)))
        self.assertEqual([b.width for b in other.bands], [25, 20, 15])
        self.assertEqual([b.width for b in pizza_spec(10).bands], [100, 80, 60, 50])

    def test_bad_targets_and_impossible_sector_counts(self):
        for value in (None, True, '', 'nan', float('nan'), float('inf'), -90, '88.200001',
                      '12N', '4/0', '0e100000', F(1, 2 ** 400), '1' * 1000):
            with self.subTest(value=value), self.assertRaises(ValueError):
                latitude(value)
        for count in (False, 0, -4, 3, 25, 50, 20.0, '20'):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, 'slices'):
                pizza_spec(count)
        with self.assertRaisesRegex(ValueError, 'hemisphere'):
            pizza_spec(20, 'east')
        for row in (True, float('nan'), float('inf'), 246, -250, None):
            with self.subTest(row=row), self.assertRaises(ValueError):
                band_at_row(row)
        with self.assertRaisesRegex(ValueError, 'segment'):
            scale_x(40, 1000)  # parameter is major segments, not cells
        with self.assertRaises(ValueError):
            scale_range(100, 81, 160)
