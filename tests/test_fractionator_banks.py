"""Opposed Fractionator banks: physical routing, not just a nominal stack bonus."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, generate, lat_layout
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


CAPPED = dict(rate=720, station='box', optimize='footprint', caps=['belt2', 'sorter2'],
              proliferator=3, compact=True, spray_mode='speed', spray_delivery='box',
              warpers='auto', recipes={1121: 115}, spray_target='inputs')


class OpposedTests(unittest.TestCase):
    def test_exact_capped_command_chooses_one_resizable_bank(self):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(['deuterium', '--optimize', 'footprint', '--rate', '720', '--research', 'all',
                           '--station', 'none', '--warpers', 'auto', '--proliferator', '3', '--compact',
                           '--spray-mode', 'speed', '--spray-delivery', 'box', '--cap', 'belt2',
                           '--cap', 'sorter2', '--cap', 'assembler1', '--cap', 'arc smelter',
                           '--cap', 'chemical plant', '--station', 'box', '--recipe', 'deuterium=115',
                           '--spray-target', 'inputs'])
        self.assertEqual(status, 0)
        text, = stdout.getvalue().splitlines()
        r = generate('Deuterium', **CAPPED)
        m, = r.modules
        self.assertEqual(text, m.blueprint)
        self.assertEqual((m.fractionation.loop, m.count, m.repeat), ('opposed', 13, 1))
        self.assertEqual((r.rate, m.row.capacity, r.plan.imports), (720, Fraction(3744, 5), {1120: 720, 1143: 12}))
        self.assertEqual((m.fractionation.passes, m.fractionation.machine_kw), (2880, 3420))
        self.assertFalse(r.counts.keys() & {2001, 2003, 2011, 2012, 2013, 2014, 2103, 2104})
        self.assertEqual((r.counts[2040], r.counts[2020], r.counts[2313]), (16, 19, 2))
        self.assertEqual(r.power_kw, 13 * 3420 + 16 * 144 + 2 * 90 + 5 * 18)
        self.assertTrue(r.compaction[0].changed)
        line = generate(1121, **CAPPED, fractionator_loop='shared')
        self.assertLess(3 * r.footprint, line.footprint)
        self.assertLess(2 * r.buildings, line.buildings)
        self.assertLess(r.power_kw, line.power_kw)
        for phrase in ('7 north, 6 south', 'no sorters', '3 on fresh supply, 13 on returns',
                       'fresh Hydrogen 1, loop target 4', 'Splitters under depots'):
            self.assertIn(phrase, stderr.getvalue())
        self.assertNotIn('Sorter Mk.II', stderr.getvalue())
        self.check_box_routes(text)

    def check_box_routes(self, text):
        header, _, records = read_slice(text)
        self.assertLess(header[4], 80)
        sites = {p[0]: p for p, _, _ in records}
        links = {p[0]: l for p, l, _ in records}
        belts = {i for i, l in links.items() if l[0] == 2002}
        self.assertEqual(len({sites[i][2:5] for i in belts}), len(belts))
        sources = {(links[i][3], links[i][5]): i for i in belts if links[i][3] >= 0}
        self.assertEqual(len(sources), sum(links[i][3] >= 0 for i in belts))
        boxes = {}
        for _, l, settings in records:
            if l[0] == 2107:
                depot = links[l[3]]
                self.assertEqual(depot[0], 2101)
                self.assertEqual(links[depot[3]][:2], (2020, 38))
                boxes[depot[3]] = l[11], settings[1]
        self.assertCountEqual(boxes.values(), [(1120, 2)] * 2 + [(1121, 1)] * 2 + [(1143, 2)])

        def trace(key):
            node = sources[key]
            path = []
            while node in belts:
                self.assertNotIn(node, path)
                path.append(node)
                node = links[node][2]
            return node, links[path[-1]][4], path

        # Both raw feeds are physically coated, piled and merged before
        # the final piler raises the makeup to four. Only then does it climb.
        painted = {p[2:4] for p, l, _ in records if l[0] == 2313}
        makeup, merges = set(), set()
        for i, tag in boxes.items():
            if tag != (1120, 2):
                continue
            piler, inlet, feed = trace((i, 1))
            self.assertEqual((links[piler][:2], inlet), ((2040, 257), 1))
            self.assertEqual(len({sites[j][2:4] for j in feed} & painted), 1)
            makeup.add(piler)
            merge, port, _ = trace((piler, 0))
            merges.add((merge, port))
        self.assertEqual(len(makeup), 2)
        merge, = {i for i, _ in merges}
        self.assertEqual(merges, {(merge, 0), (merge, 2)})
        self.assertEqual(links[merge][:2], (2020, 38))
        last, slot, _ = trace((merge, 1))
        self.assertEqual((links[last][:2], slot), ((2040, 257), 1))
        makeup.add(last)
        junction, slot, ramp = trace((last, 0))
        self.assertEqual(slot, 3)
        self.assertIn(.5, {sites[i][4] for i in ramp})
        self.assertEqual(sites[ramp[-1]][4], 1)

        # Walk the single raised trunk through both rows and the east bend.
        # Every lower circuit must lead back to that same priority input.
        visited, machines, returns, products = set(), set(), set(), Counter()
        while True:
            self.assertNotIn(junction, visited)
            visited.add(junction)
            self.assertEqual(links[junction][:2], (2020, 39))
            self.assertEqual(records[junction][2][:4], (1, 0, 1, 0))
            machine, slot, intake = trace((junction, 2))
            self.assertEqual((links[machine][:2], links[machine][10:], slot), ((2314, 119), (0, 0), 2))
            machines.add(machine)
            piler, slot, rejected = trace((machine, 1))
            self.assertEqual((links[piler][:2], slot), ((2040, 257), 1))
            returns.add(piler)
            back, slot, recycle = trace((piler, 0))
            self.assertEqual((back, slot), (junction, 0))
            for i in intake + rejected + recycle:
                self.assertLess(sites[i][4], .05)
                self.assertNotIn(sites[i][2:4], painted)
            destination, _, output = trace((machine, 0))
            self.assertEqual(boxes[destination], (1121, 1))
            self.assertEqual(links[output[1]][4], 2 if sites[machine][8] == 0 else 3)
            products[destination] += 1
            if (junction, 1) not in sources:
                break
            junction, slot, crossing = trace((junction, 1))
            self.assertEqual(slot, 3)
            self.assertTrue(all(sites[i][4] == 1 for i in crossing))
        self.assertCountEqual(products.values(), (7, 6))
        self.assertEqual((len(visited), len(machines), len(returns)), (13, 13, 13))
        self.assertFalse(returns & makeup)
        self.assertEqual(returns | makeup, {i for i, l in links.items() if l[0] == 2040})

    def test_station_stacking_changes_only_the_required_conditioning(self):
        for level, feeds, extra in [(0, 2, 3), (1, 1, 1), (2, 1, 1), (3, 1, 0)]:
            with self.subTest(level=level):
                args = CAPPED | dict(station='pls', spray_delivery='pls', station_stacking=level,
                                     max_stations=1, fractionator_loop='opposed')
                r = generate(1121, **args)
                m, = r.modules
                self.assertEqual((m.count, r.counts[2040], r.counts[2313]), (13, 13 + extra, feeds))
                self.assertEqual((r.station_flow.returned, r.station_flow.product_ports), (720, 2))
                self.assertEqual((r.stations, r.counts[2104], r.station_flow.capacity), (1, 0, 1440))
                hub, = r.station_flow.hubs
                self.assertCountEqual([(p.role, p.stack) for p in hub.ports],
                                      [('ingredient', level + 1)] * feeds + [('product', 1)] * 2 + [('spray', level + 1)])
        # The 25th machine cannot borrow room on the other collector.
        self.assertEqual(m.fractionation.capacity(25), Fraction(7056, 5))
        self.assertEqual(m.fractionation.capacity(26), 1440)

    def test_equipment_locks_and_limits(self):
        locked = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {120})
        r = generate(1121, **(CAPPED | dict(research=locked, fractionator_loop='opposed', rate=144)))
        self.assertEqual((r.counts[2040], r.counts[2314], r.modules[0].fractionation.loop_stack), (0, 10, 1))
        no_split = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {87})
        with self.assertRaisesRegex(ValueError, 'Splitter research'):
            generate(1121, **CAPPED, research=no_split, fractionator_loop='opposed')
        fallback = generate(1121, **CAPPED, research=no_split)
        self.assertEqual((fallback.counts[2040], fallback.counts[2020]), (0, 0))
        limited = generate(1121, **CAPPED, mass_construction=2, fractionator_loop='opposed')
        self.assertGreater(limited.modules[0].repeat, 1)
        self.assertLessEqual(len(limited.modules[0].row.buildings), 300)
        self.assertIn('Box transfers: Sorter Mk.II', report(limited))
        throughput = generate(1121, **(CAPPED | dict(rate=None, optimize='throughput', budget=700)))
        self.assertLessEqual(throughput.buildings, 700)
        self.assertGreater(throughput.rate, 720)

    def test_exposed_feeds_and_projected_stamps(self):
        opts = CAPPED | dict(fractionator_loop='opposed')
        exposed = generate(1121, **(opts | dict(station='none', spray_delivery='belt', self_spray=True)))
        m, = exposed.modules
        self.assertEqual((exposed.stations, len(m.row.ports), exposed.spray_rate), (0, 5, Fraction(720, 74)))
        self.assertEqual(sum('west input' in s for s in m.row.ports), 2)
        self.assertEqual(sum('west output' in s for s in m.row.ports), 2)
        self.assertEqual(exposed.counts[2012], 1)  # self-coating only
        for settings in (dict(latitude=60), dict(station='ils', max_stations=1, warpers='box'),
                         dict(station='pls', pizza=True, compact=False)):
            with self.subTest(settings=settings):
                r = generate(1121, **(opts | settings))
                if r.latitude:
                    m, = r.modules
                    self.assertEqual(m.row, lat_layout.fit_centered(m.original_row, r.latitude))
                _, _, records = read_slice(r.combined_blueprint())
                self.assertEqual(Counter(l[0] for _, l, _ in records), r.counts)
                self.assertEqual(sum(l[:2] == (2020, 39) for _, l, _ in records), r.counts[2314])
