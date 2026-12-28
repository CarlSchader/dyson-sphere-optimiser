"""Decode operational sail arrays and check feeds, station roles and placement."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
from itertools import combinations
from math import asin, atan2, cos, dist, sin, tau
import unittest

from dsp import RESEARCH, generate, generate_launch
from dsp.catalog import MACHINES
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


class LaunchTests(unittest.TestCase):
    def check_export(self, result, text):
        header, areas, records = read_slice(text)
        self.assertEqual(Counter(l[0] for _, l, _ in records), result.counts)
        self.assertEqual(result.station_flow.delivered, result.rate)
        self.assertEqual((result.station_flow.returned, result.station_flow.product_ports), (0, 0))
        self.assertEqual(result.plan.imports[1501], result.rate)
        self.assertFalse(result.plan.surplus)
        self.assertEqual(sum(m.stage.cycles for m in result.modules), result.rate)
        self.assertEqual(sum(m.row.capacity * m.repeat for m in result.modules), result.launch.capacity)
        self.assertGreaterEqual(result.launch.capacity, result.rate)
        if result.polar:
            spec = result.polar
            north = spec.hemisphere == 'north'
            ordered = spec.bands if north else tuple(reversed(spec.bands))
            self.assertEqual([a[3] for a in areas], [b.segments for b in ordered])
            origins = [b.min_row for b in ordered]
            self.assertEqual(header[3], 0 if north else len(areas) - 1)
        else:
            origins = [(result.latitude.row if result.latitude else 0) - header[2]]
            self.assertEqual(areas[0][3], result.latitude.segments if result.latitude else 200)

        def world(pose, second=False):
            band = pose[1]
            x, y = pose[5:7] if second else pose[2:4]
            self.assertTrue(0 <= x < areas[band][6] and 0 <= y < areas[band][7])
            lon = tau * x / (areas[band][3] * 5)
            lat = tau * (y + origins[band]) / 1000
            return 200 * cos(lat) * cos(lon), 200 * cos(lat) * sin(lon), 200 * sin(lat)

        hubs, poles, guns = [], [], []
        belts = {p[0] for p, l, _ in records if l[0] in (2001, 2002, 2003)}
        pickups = {}
        sources = {}
        coated = set()
        for p, l, params in records:
            i = p[0]
            if l[0] in (2103, 2104):
                hubs.append(world(p))
                self.assertEqual(params[:3], (1501, 2, 2 if l[0] == 2104 else 0))
                self.assertEqual(params[326:329], (10, 20 if l[0] == 2104 else 100,
                                                  result.research.upgrades.station_stack))
                if result.warpers == 'auto' and l[0] == 2104:
                    self.assertIn(1210, params[:30:6])
            elif l[0] == 2311:
                guns.append(world(p))
                self.assertEqual((l[1], l[2], l[3], l[10], l[11]), (72, -1, -1, 0, 0))
                self.assertEqual(params, (0, 0, 1) if result.launch.orbit == 'auto'
                                 else (result.launch.orbit, 0, 0))
            elif l[0] == 2201:
                poles.append(world(p))
            elif l[0] == 2313:
                coated.add((p[1], p[2], p[3]))
            elif i in belts and l[3] >= 0:
                hub, h, settings = records[l[3]]
                self.assertIn(h[0], (2103, 2104))
                port = 192 + 4 * l[5]
                self.assertEqual(settings[port], 1)
                item = settings[6 * (settings[port + 1] - 1)]
                self.assertEqual(params, (item, 0))
                sources[i] = item
                # Convert rigid mouth positions back into station-local angles.
                # A second mouth on a narrow parallel is not at x +/- 3.02.
                if result.polar:
                    rad = tau / 1000
                    center = (hub[3] + origins[hub[1]]) * rad
                    for pose, offset in ((p, 2.1464), (records[l[2]][0], 3.0207)):
                        lat = (pose[3] + origins[hub[1]]) * rad
                        lon = (pose[2] - hub[2]) * tau / areas[hub[1]][6]
                        east = sin(lon) * cos(lat)
                        up = sin(center) * sin(lat) + cos(center) * cos(lat) * cos(lon)
                        dy = asin(cos(center) * sin(lat) - sin(center) * cos(lat) * cos(lon))
                        self.assertAlmostEqual(abs(atan2(east, up)) / rad, offset, places=4)
                        self.assertAlmostEqual(dy / rad, -.9985 if item == 1501 else 0, places=4)
            elif l[0] in (2011, 2012, 2013, 2014) and records[l[2]][1][0] == 2311:
                gun, _, _ = records[l[2]]
                self.assertIn(l[3], belts)
                self.assertEqual(p[1:4], records[l[3]][0][1:4])
                self.assertEqual(p[1], gun[1])
                self.assertEqual((l[5], l[7], params), (-1, 1, (1,)))
                side = 1 if p[3] > gun[3] else -1
                self.assertEqual((l[4], p[3] - gun[3]), (2 if side == 1 else 3, 3 * side))
                self.assertAlmostEqual(p[6] - gun[3], 2.25 * side / 1.257894, places=4)
                self.assertNotIn(l[3], pickups)
                pickups[l[3]] = l[2]
        self.assertEqual(len(guns), result.launch.ejectors)
        self.assertCountEqual(pickups.values(), [p[0] for p, l, _ in records if l[0] == 2311])
        self.assertEqual(len(hubs), result.stations)
        self.assertEqual(sum(i == 1501 for i in sources.values()), result.station_flow.feed_ports)
        served, upper = set(), set()
        for first, item in sources.items():
            node, seen, painted = first, set(), False
            while node >= 0:
                self.assertIn(node, belts)
                self.assertNotIn(node, seen)
                seen.add(node)
                p, l, _ = records[node]
                self.assertEqual(p[1], records[first][0][1])
                painted |= p[1:4] in coated
                if node in pickups:
                    self.assertEqual(item, 1501)
                    self.assertEqual(painted, bool(result.spray_rate))
                    served.add(node)
                if item != 1501 and p[4] == 1:
                    upper.add(p[1:4])
                node = l[2]
        self.assertEqual(served, pickups.keys())
        if result.spray_rate and not result.policy.self_spray:
            for p, l, _ in records:
                if l[0] == 2313:
                    self.assertIn((p[1], p[2] - (1 if p[8] == 90 else -1), p[3]), upper)
        for a, b in combinations(guns, 2):
            self.assertGreaterEqual(dist(a, b), 10.6)
        for gun in guns:
            self.assertGreater(min(dist(gun, pole) for pole in poles), 7.624)
            self.assertGreater(min(dist(gun, hub) for hub in hubs), 14.27)
        for a, b in combinations(hubs, 2):
            self.assertGreaterEqual(dist(a, b), 29 if result.station == 'ils' else 15)
        for p, l, _ in records:
            if l[0] not in (2001, 2002, 2003, 2201):
                self.assertTrue(any(max(dist(world(p), pole), dist(world(p, True), pole)) <= 10.5 for pole in poles))

    def test_launches_are_not_crafting_and_fixed_orbit_is_encoded(self):
        for product, recipe in [('Solar Sail', 70), ('EM-Rail Ejector', 71)]:
            r = generate(product, 60)
            self.assertIsNone(r.launch)
            self.assertEqual(r.plan.recipe_ids, (recipe,))
            self.assertNotIn(2311, r.counts)
        r = generate_launch(60)
        self.assertEqual((r.launch.orbit, r.launch.ejectors, r.rate), (1, 3, 60))
        self.assertEqual(r.plan.imports, {1501: 60})
        self.check_export(r, r.modules[0].blueprint)
        self.assertEqual(r, generate('Solar Sail', 60, launch_orbit=1))
        mid = generate_launch('121/2', research='mid', orbit=20)
        self.assertEqual((mid.station, mid.launch.ejectors), ('pls', 4))
        self.check_export(mid, mid.combined_blueprint())

    def test_proliferation_rates_and_power(self):
        for tier, rate, kw, uses in [(1, 25, 2340, 12), (2, 30, 3060, 24), (3, 40, 4500, 60)]:
            r = generate_launch(rate * 4, orbit='auto', proliferator=tier)
            self.assertEqual(r.launch.rate_per_ejector, rate)
            self.assertEqual(r.launch.ejectors, 4)
            self.assertEqual(r.spray_rate, Fraction(rate * 4, uses))
            self.assertEqual(r.plan.imports, {1501: rate * 4, 1140 + tier: r.spray_rate})
            draw = sum(MACHINES[i].kw * n for i, n in r.counts.items() if i in MACHINES)
            self.assertEqual(r.power_kw, draw + kw * 4 + r.counts[2313] * 360)
            self.check_export(r, r.combined_blueprint())
        self.assertEqual(generate_launch(100, proliferator=3, self_spray=True).spray_rate, Fraction(100, 74))
        self.assertFalse(generate_launch(60, proliferator=3, spray_target='auto', optimize='power').spray_rate)

    def test_throughput_station_supply_belt_and_building_limits(self):
        opts = dict(orbit=3, optimize='throughput', max_stations=1, proliferator=3, warpers='auto')
        full = generate_launch(**opts)
        self.assertEqual((full.rate, full.launch.ejectors, full.stations), (3680, 92, 1))
        self.check_export(full, full.combined_blueprint())
        self.assertEqual(generate_launch(**opts, search='rows').rate, 1840)
        self.assertEqual(generate_launch(**opts, budget=100).rate, 240)
        self.assertEqual(generate_launch(**opts, supply={1143: '3/2'}).rate, 90)
        self.assertEqual(generate_launch(**opts, supply={1501: 521}).rate, 521)
        slow = generate_launch(**opts, use=[2001, 2011], station_stacking=0)
        self.assertEqual(slow.rate, 720)
        self.assertEqual(slow.station_flow.feed_capacity, 720)
        repeated = generate_launch(**(opts | dict(max_stations=2)))
        self.assertEqual(repeated.rate, 2 * full.rate)
        self.check_export(repeated, repeated.combined_blueprint())

    def test_latitude_and_polar_caps_in_both_hemispheres(self):
        for side, sign in [('north', 1), ('south', -1)]:
            r = generate_launch(600, orbit=4, latitude=sign * 60, proliferator=3, self_spray=True)
            self.assertEqual(r.latitude.row, sign * 167)
            self.check_export(r, r.combined_blueprint())
            opts = dict(orbit='auto', polar=True, hemisphere=side, proliferator=3, warpers='auto')
            cap = generate_launch(**opts, optimize='throughput')
            self.assertEqual((cap.rate, cap.launch.ejectors, cap.stations), (2640, 66, 4))
            self.assertEqual(cap.spray_rate, 44)
            self.assertEqual(cap.polar.cursor_row, sign * 181)
            self.check_export(cap, cap.combined_blueprint())
            with self.assertRaisesRegex(ValueError, 'full paste'):
                _ = cap.modules[0].blueprint
            small = generate_launch(**opts, rate='125/2', self_spray=True, station='pls')
            self.assertEqual((small.rate, small.stations), (Fraction(125, 2), 1))
            self.check_export(small, small.combined_blueprint())
        one = generate_launch(polar=True, optimize='throughput', max_stations=1, proliferator=3)
        self.assertEqual((one.rate, one.stations), (1080, 1))
        limited = generate_launch(polar=True, optimize='throughput', mass_construction=1, supply={1501: 81})
        self.assertLessEqual(limited.buildings, 150)
        self.assertEqual(limited.rate, 81)
        self.check_export(limited, limited.combined_blueprint())

    def test_cli_and_invalid_settings(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(['--launch', '--rate', '600', '--orbit', '5', '--proliferator', '3']), 0)
        r = generate_launch(600, orbit=5, proliferator=3)
        self.assertEqual(out.getvalue().strip(), r.modules[0].blueprint)
        self.assertEqual(err.getvalue().strip(), report(r))
        for phrase in ('swarm orbit 5', 'nominal', 'visibility', 'Solar Sail delivered', 'speedup'):
            self.assertIn(phrase, err.getvalue())
        for phrase in ('extra hashes', 'returned to stations', 'Surplus to remove'):
            self.assertNotIn(phrase, err.getvalue())
        for args in [('--launch', '--science'), ('--launch', '--orbit', '21'), ('--orbit', 'auto'),
                     ('--launch', '--export-research'), ('--launch', 'EM-Rail Ejector')]:
            out = StringIO()
            with self.subTest(args=args), redirect_stdout(out), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertFalse(out.getvalue())
        for options in [dict(orbit=x) for x in (None, False, 0, 21, 1.0, '1')] + [
            dict(inputs='raw'), dict(research=RESEARCH['all'].without_technologies(1503)), dict(station='none'),
            dict(proliferator=3, spray_target='outputs'), dict(proliferator=3, spray_mode='extra'),
            dict(supply={1501: 10}), dict(supply={1001: 40}), dict(budget=2), dict(optimize='throughput'),
            dict(polar=True, latitude=45), dict(polar=True, budget=2), dict(polar=True, rate=5000),
            dict(proliferator=2, spray_delivery='box'), dict(warpers='belt'), dict(pizza=True), dict(compact=True),
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                generate_launch(**options)
