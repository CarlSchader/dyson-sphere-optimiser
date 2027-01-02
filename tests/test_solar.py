"""Verify native solar fields, spherical clearance and simultaneous generation."""

from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from itertools import product
from math import cos, dist, floor, radians, sin, tau
import unittest

from dsp import RESEARCH, generate, generate_solar
from dsp.cli import main, report
from dsp.planet import solar_band
from dsp.polar import _frame, _obb_hit
from dsp.solar_layout import SolarRing
from dsp.solar_power import panel_kw
from tests.test_slice_codec import read_slice


class SolarPlacementTests(unittest.TestCase):
    def check_wire(self, site):
        header, areas, records = read_slice(site.combined_blueprint())
        self.assertEqual(site.counts, {2205: len(records)})
        self.assertEqual(header[5], sum(a[7] for a in areas))
        self.assertEqual(header[3], header[6])
        # Reconstruct band origins independently, traversing the native
        # parent anchors from the reported placement cursor.
        origins = {header[6]: site.cursor_row - header[2]}
        for i in sorted(range(len(areas)), key=lambda i: abs(i - header[6])):
            idx, parent, tropic, segments, dx, dy, width, height = areas[i]
            self.assertEqual((idx, tropic, dx), (i, 0, 0))
            if parent >= 0:
                origins[idx] = origins[parent] + dy
            self.assertLessEqual(width, segments * 5)
            for row in range(origins[idx], origins[idx] + height):
                self.assertEqual(solar_band(row).segments, segments)
        self.assertEqual([origins[i] for i in range(len(areas))], [a.min_row for a in site.areas])

        # World-space separating axes, not the optimizer's sector envelopes.
        # Spatial buckets include both sides of the meridian and all tropics.
        buckets = defaultdict(list)
        parents = list(range(len(records)))

        def root(i):
            while i != parents[i]:
                parents[i] = parents[parents[i]]
                i = parents[i]
            return i

        actual = defaultdict(list)
        for i, (pose, links, params) in enumerate(records):
            index, area, x, y, z, u, v, w, yaw, yaw2 = pose
            self.assertEqual((index, u, v, z, w, yaw, yaw2), (i, x, y, 0, 0, 0, 0))
            self.assertEqual((links[:4], links[10:], params), ((2205, 55, -1, -1), (0, 0), ()))
            self.assertTrue(0 <= x < areas[area][6] and 0 <= y < areas[area][7])
            row = y + origins[area]
            self.assertTrue(site.south <= row <= site.north)
            actual[row].append(x)
            _, east, up, north = _frame(x, row, 5 * areas[area][3])
            point = tuple(200.2 * t for t in up)
            shape = (tuple(201.4 * t for t in up), (east, up, north), (1.75, 2, 1.75))
            cell = tuple(floor(u / 7) for u in point)
            for key in product(*(range(c - 1, c + 2) for c in cell)):
                for j, neighbor, collider in buckets[key]:
                    if dist(point, neighbor) <= 6.75:
                        self.assertFalse(_obb_hit(shape, collider), (i, j, row, x))
                        parents[root(i)] = root(j)
            buckets[cell].append((i, point, shape))
        self.assertEqual(len({root(i) for i in parents}), 1)
        self.assertEqual(dict(actual), {r.row: list(r.xs) for r in site.rings})
        return header, areas

    def test_dense_cap_through_pole_both_hemispheres(self):
        north = generate_solar(polar=True, dense=True)
        south = generate_solar(polar=True, hemisphere='south', dense=True)
        self.assertEqual(north.panels, 1727)
        self.assertGreater(north.panels, generate_solar(polar=True).panels)
        self.assertEqual(north.power, south.power)
        self.assertEqual(north.rings, tuple(replace(r, row=-r.row) for r in reversed(south.rings)))
        for site, signed in ((north, 1), (south, -1)):
            header, areas = self.check_wire(site)
            # Cursor Y is relative to the primary area. In the south it
            # must be negative or DSP rejects a click on the pole.
            self.assertEqual(header, (1, 200, 69, 0, 400, 70, 0, 8) if signed > 0 else
                             (1, 200, -55, 7, 400, 70, 7, 8))
            self.assertEqual([a[3] for a in areas[::signed]], [80, 60, 40, 32, 20, 16, 8, 4])
            self.assertEqual([r.xs for r in site.rings if abs(r.row) == 250], [(0.,)])
            self.assertEqual(site.cursor_row, signed * 250)
            self.assertIn('North Pole' if signed > 0 else 'South Pole', report(site))

    def test_inner_disk_and_single_area_anchors(self):
        for sign in (-1, 1):
            pole = generate_solar(latitude=90 * sign)
            header, areas = self.check_wire(pole)
            self.assertEqual((pole.panels, header[2], header[4:6]), (1, 5 * sign, (40, 6)))
            self.assertEqual([(a[3], a[6], a[7]) for a in areas[::sign]], [(8, 40, 1), (4, 20, 5)])
            ring = generate_solar(latitude=88.56 * sign, dense=True)
            self.assertEqual((ring.rings[0].row, ring.panels), (246 * sign, 6))
            self.check_wire(ring)
        small = generate_solar(latitude_band=(-5, 5), panels=800, dense=True)
        self.assertEqual(small.cursor_row, small.rings[0].row)
        self.assertEqual(self.check_wire(small)[0][2], 0)
        self.assertIn('southwest anchor', report(small))

    def test_equatorial_belt_and_cross_tropic_band(self):
        plain = generate_solar()
        tight = generate_solar(dense=True)
        self.assertEqual((plain.panels, tight.panels), (333, 353))
        self.assertTrue(all(float(x).is_integer() for x in plain.rings[0].xs))
        self.assertTrue(tight.rings[0].closed)
        self.assertEqual(self.check_wire(tight)[0][4:6], (1000, 1))
        r = generate_solar(latitude_band=(-74, -64), dense=True)
        _, areas = self.check_wire(r)
        self.assertEqual([a[3] for a in areas], [60, 80, 100])
        self.assertTrue(all(-74 <= line.row * .36 <= -64 for line in r.rings))
        self.assertEqual(generate_solar(polar=True, polar_edge=85).south, 237)
        self.assertEqual(generate_solar(latitude='-89.82').cursor_row, -250)

    def test_research_exact_count_and_budgets(self):
        r = generate_solar(polar=True, research='mid', dense=True)
        self.assertEqual(r.panels, 900)
        self.assertEqual(generate_solar(polar=True, budget=70, mass_construction=1).panels, 70)
        self.assertEqual(generate_solar(polar=True, panels=610).panels, 610)
        unlocked = RESEARCH['early'].with_technologies(1501)
        self.assertEqual(generate_solar(research=unlocked).panels, 150)
        with self.assertRaisesRegex(ValueError, 'Solar Collection'):
            generate_solar(research=RESEARCH['all'].without_technologies(1501))
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            generate_solar(research=replace(RESEARCH['all'], limit=0))
        for opts in (dict(latitude=90, panels=2), dict(panels=334), dict(panels=151, mass_construction=1),
                     dict(panels=10, budget=9), dict(budget=0), dict(panels=True), dict(dense=1),
                     dict(latitude=91), dict(latitude_band=(15, -15)), dict(latitude_band=(1.1, 1.2)),
                     dict(polar=True, latitude=10), dict(hemisphere='south'), dict(search_budget=0),
                     dict(polar=True, polar_edge=-.01), dict(polar=True, polar_edge=91),
                     dict(solar_efficiency='nan'), dict(solar_efficiency=0), dict(axial_tilt=181),
                     dict(day_length=-1), dict(day_length='inf'), dict(optimize='invalid')):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                generate_solar(**opts)

    def test_invalid_ring_rejected_at_export(self):
        field = generate_solar()
        for rings in [(SolarRing(0, (0, 999)),), (SolarRing(250, (0, 10)),),
                      (SolarRing(0, (0, 6)),), (SolarRing(0, (0,)), SolarRing(2, (0,))),
                      (SolarRing(-5, (0,)), SolarRing(5, (0,)))]:
            with self.subTest(rings=rings), self.assertRaises(ValueError):
                replace(field, rings=rings).combined_blueprint()


class SolarGenerationTests(unittest.TestCase):
    def test_vanilla_pv_curve_twilight_clamping_and_scaling(self):
        for angle, kw in [(-21, 0), (-20, .78), (-10, 152.28), (0, 308.58), (3, 355.68), (3.3, 360), (90, 360)]:
            self.assertAlmostEqual(panel_kw(sin(radians(angle))), kw)
        self.assertEqual(panel_kw(1, 150), 540)
        pole = generate_solar(latitude=90, solar_efficiency='150%', day_length=600)
        self.assertAlmostEqual(pole.power.minimum_kw, 462.9)
        self.assertEqual(pole.power.minimum_kw, pole.power.maximum_kw)
        self.assertAlmostEqual(pole.daily_energy_mj, 277.74)
        winter = generate_solar(latitude=-90, axial_tilt=23.5)
        self.assertEqual((winter.power.minimum_kw, winter.power.maximum_kw), (0, 360))
        self.assertIn('can go dark', report(winter))

    def test_profile_matches_independent_instantaneous_sum(self):
        r = generate_solar(polar=True, panels=22, axial_tilt=32, solar_efficiency=132, dense=True)
        normals = [(sin(radians(g.row * .36)), cos(radians(g.row * .36)), tau * x / g.cells)
                   for g in r.rings for x in g.xs]
        values = []
        for season in range(48):
            d = sin(radians(32)) * cos(tau * season / 48)
            for hour in range(144):
                values.append(sum(panel_kw(s * d + c * (1 - d*d)**.5 * cos(lon + tau * hour / 144), 132)
                                  for s, c, lon in normals))
        self.assertAlmostEqual(r.power.minimum_kw, min(values))
        self.assertAlmostEqual(r.power.maximum_kw, max(values))
        self.assertAlmostEqual(r.power.average_kw, sum(values) / len(values))
        ring = generate_solar(dense=True)
        self.assertAlmostEqual(ring.power.average_kw / ring.panels, 196.54, delta=.05)
        self.assertGreater(ring.power.minimum_kw, 69000)  # individual panels go dark, the network does not

    def test_objectives_and_seasonal_redistribution(self):
        opts = dict(polar=True, dense=True, panels=150, axial_tilt=23.5)
        tight = generate_solar(**opts)
        mean = generate_solar(**opts, optimize='power')
        steady = generate_solar(**opts, optimize='continuous', search_budget=8)
        density = generate_solar(**opts, optimize='density')
        self.assertEqual(steady.profiles, 8)
        self.assertGreater(mean.power.average_kw, tight.power.average_kw)
        self.assertGreater(steady.power.minimum_kw, mean.power.minimum_kw)
        self.assertGreater(density.density_kw_m2, mean.density_kw_m2)
        self.assertEqual(tight.rings[-1].row, 250)
        self.assertLess(steady.rings[-1].row, 250)
        self.assertGreater(generate_solar(polar=True, dense=True, optimize='density').density_kw_m2,
                           generate_solar(polar=True, dense=True).density_kw_m2)


class SolarCommandTests(unittest.TestCase):
    def run_cli(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(list(args)), 0)
        return out.getvalue(), err.getvalue()

    def test_one_paste_formats_and_manufacturing_preserved(self):
        args = ('--solar', '--polar', '--hemisphere', 'north', '--optimize', 'footprint', '--dense')
        out, err = self.run_cli(*args)
        text, = out.splitlines()
        self.assertEqual(text, generate_solar(polar=True, dense=True).blueprint)
        self.assertNotIn('BLUEPRINT:', err)
        self.assertIn('1727 Solar Panels', err)
        self.assertIn('North Pole', err)
        self.assertEqual(self.run_cli(*args, '--format', 'blueprints', '--combine'), (out, ''))
        self.assertEqual(self.run_cli(*args, '--format', 'report'), ('', err))
        self.assertEqual(self.run_cli('--solar', '--equator'), self.run_cli('--solar', '--latitude', '0'))
        result = generate('Solar Panel', 60)
        self.assertEqual(result.plan.recipe_ids, (67,))
        self.assertNotIn(2205, result.counts)
        band, info = self.run_cli('--solar', '--latitude-band', '-40', '-30', '--solar-efficiency', '110%',
                                  '--panels', '120', '--axial-tilt', '-15', '--day-length', '360')
        self.assertEqual(len(read_slice(band.strip())[2]), 120)
        self.assertIn('per 360 s solar day', info)

    def test_solar_equipment_follows_research(self):
        args = ('--research', 'early', '--list', 'equipment')
        self.assertIn('2205 Solar Panel (solar, locked)', self.run_cli(*args)[0])
        self.assertIn('2205 Solar Panel (solar, unlocked)', self.run_cli(*args, '--unlock-tech', '1501')[0])
        out, _ = self.run_cli('--solar', '--polar', '--research', 'early', '--unlock-tech', 'Solar Collection')
        self.assertEqual(len(read_slice(out.strip())[2]), 150)

    def test_invalid_modes_never_emit_partial_output(self):
        for args in [('Solar Panel', '--solar'), ('--solar', '--science'), ('--solar', '--rate', '5'),
                     ('--solar', '--sail'), ('--solar', '--station', 'ils'), ('--solar', '--pizza'),
                     ('--solar', '--proliferator', '3'), ('--solar', '--polar-edge', '72'),
                     ('--solar', '--research', 'early'), ('--solar', '--polar', '--latitude', '42'),
                     ('--solar', '--solar-efficiency', '0'), ('Gear', '--optimize', 'continuous'),
                     ('Gear', '--panels', '5'), ('Gear', '--latitude-band', '20', '30')]:
            out = StringIO()
            with self.subTest(args=args), redirect_stderr(StringIO()), redirect_stdout(out):
                with self.assertRaises(SystemExit):
                    main(list(args))
                self.assertFalse(out.getvalue())
