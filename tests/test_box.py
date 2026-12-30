"""End-to-end checks of bot-fed production belts and output collection."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
from math import hypot
import unittest

from dsp import RESEARCH, generate, generate_science
from dsp.catalog import AUX_MACHINES, MACHINES
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


class BoxTests(unittest.TestCase):
    def check_boxes(self, text, demand, supply, *, split=False):
        _, _, records = read_slice(text)
        counts = Counter(l[0] for _, l, _ in records)
        self.assertFalse(counts.keys() & {2103, 2104})
        self.assertEqual(counts[2020], counts[2101] if split else 0)
        self.assertEqual(counts[2101], len(demand) + len(supply))
        self.assertEqual(counts[2107], counts[2101])
        belts = {p[0] for p, l, _ in records if l[0] in (2001, 2002, 2003)}
        previous = {l[2]: p[0] for p, l, _ in records if p[0] in belts and l[2] in belts}
        sorters = [(p, l, t) for p, l, t in records if l[0] in (2011, 2012, 2013, 2014)]
        towers = [(p[2], p[3]) for p, l, _ in records if l[0] == 2201]
        modes = {1: [], 2: []}
        boxes = set()
        for pos, links, settings in records:
            if links[0] != 2107:
                continue
            item, mode, depot = links[11], settings[1], links[3]
            self.assertNotIn(depot, boxes)
            boxes.add(depot)
            modes[mode].append(item)
            self.assertEqual(settings, (0, mode, 150000, 1) + (0,) * 124)
            p, l, filters = records[depot]
            self.assertEqual((l[0], links[5], pos[2:5]), (2101, 13, (*p[2:4], p[4] + 1.875)))
            self.assertEqual(filters[10:40], (item,) * 30)
            arms = [s for s in sorters if depot in s[1][2:4]]
            if split:
                self.assertFalse(arms)
                self.assertEqual((p[4], l[5], l[7]), (2, 15, 14))
                base = l[3]
                foot, kind, flags = records[base]
                self.assertEqual((foot[2:5], kind[:2], flags), ((*p[2:4], 0), (2020, 38), (0,) * 6))
                node, = [j for j in belts if base in records[j][1][2:4]]
                edge = records[node][1]
                self.assertEqual(edge[3 if mode == 2 else 2], base)
                port = edge[5 if mode == 2 else 4]
                dx, dy = ((0, 1), (1, 0), (0, -1), (-1, 0))[port]
                neighbor = edge[2] if mode == 2 else previous[node]
                for j, distance in ((node, .19875), (neighbor, 1.0732)):
                    self.assertAlmostEqual(records[j][0][2], p[2] + distance * dx, places=4)
                    self.assertAlmostEqual(records[j][0][3], p[3] + distance * dy, places=4)
            else:
                self.assertEqual((p[4], l[3]), (0, -1))
                (arm, wire, params), = arms
                self.assertEqual((wire[11], params), (item, (1,)))
                self.assertTrue(any(max(hypot(x - q[0], y - q[1]) for q in (p[2:4], arm[2:4], arm[5:7])) < 8.34
                                    for x, y in towers))
                if mode == 2:
                    self.assertEqual((wire[3], wire[4]), (depot, -1))
                    slot, node, socket = wire[5], wire[2], arm[2:4]
                    self.assertNotIn(node, previous)
                    self.assertEqual(arm[5:7], records[node][0][2:4])
                else:
                    self.assertEqual((wire[2], wire[5]), (depot, -1))
                    slot, node, socket = wire[4], wire[3], arm[5:7]
                    self.assertEqual(records[node][1][2], -1)
                    self.assertEqual(arm[2:4], records[node][0][2:4])
                self.assertIn(slot, (1, 4, 7, 10))
                self.assertAlmostEqual(hypot(socket[0] - p[2], socket[1] - p[3]), 1 / 1.257894, places=4)
            self.assertEqual(records[node][2], (item, 0))
            # Follow the actual belt toward the production machines. A box
            # with the right label but attached to the wrong lane must fail.
            path = set()
            while node >= 0:
                self.assertIn(node, belts)
                self.assertNotIn(node, path)
                path.add(node)
                node = records[node][1][2] if mode == 2 else previous.get(node, -1)
            if mode == 1:
                unloaders = [s for _, s, _ in sorters if s[2] in path]
                self.assertTrue(unloaders)
                self.assertTrue(all(s[11] == item and records[s[3]][1][10] for s in unloaders))
            else:
                pickups = [s for _, s, _ in sorters if s[3] in path]
                if all(s[2] in belts for s in pickups):  # only a possible self-spray return arm
                    self.assertIn(item, (1141, 1142, 1143))
                    self.assertTrue(any(records[i][0][4] == 1 for i in path))
                else:
                    self.assertTrue(all(records[s[2]][1][10] or records[s[2]][1][0] in (2901, 2902)
                                        for s in pickups))
        self.assertCountEqual(modes[2], demand)
        self.assertCountEqual(modes[1], supply)
        return records

    def test_processor_requests_ingredients_and_supplies_product(self):
        r = generate('Processor', 120, station='box', proliferator=3)
        m, = r.modules
        self.assertEqual((r.station, r.stations, m.repeat, m.row.ports), ('box', 0, 1, ()))
        self.assertEqual(r.plan.imports, {1301: 192, 1302: 192, 1143: Fraction(42, 5)})
        self.assertEqual(r.station_flow.hubs, ())
        self.assertEqual(m.stage.spray.delivery, 'box')
        records = self.check_boxes(m.blueprint, [1301, 1302, 1143], [1303])
        self.assertEqual(Counter(l[0] for _, l, _ in records), r.counts)
        self.assertEqual(r.counts[m.sorter.id], m.count * 3 + 4)
        gear = MACHINES | AUX_MACHINES
        kw = sum(gear[i].kw * n for i, n in r.counts.items())
        self.assertEqual(r.power_kw, kw + m.count * m.machine.kw * Fraction(3, 2) + 3 * 3 * 90)
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(['Processor', '--rate', '120', '--station', 'box', '--proliferator', '3']), 0)
        self.assertEqual(out.getvalue().strip(), m.blueprint)
        self.assertIn('Request boxes: Circuit Board, Microcrystalline Component, Proliferator Mk.III', err.getvalue())
        self.assertIn('Supply boxes: Processor', err.getvalue())
        self.assertIn('bot range', err.getvalue())
        self.assertNotIn('Manually route', err.getvalue())

    def test_collection_separates_coproducts_and_repeated_item_roles(self):
        both = generate('Graphene', 240, recipes={1123: 32}, station='box', proliferator=3)
        self.assertEqual(both.plan.surplus, {1120: 120})
        self.check_boxes(both.combined_blueprint(), [1011, 1143], [1123, 1120])
        spray = generate(1143, 60, station='box', proliferator=3)
        self.check_boxes(spray.combined_blueprint(), [1142, 1124, 1143], [1143])
        warpers = generate('Space Warper', 1, station='box')
        self.assertNotIn('Space Warper provider', report(warpers))

    def test_raw_intermediate_transfers_and_combined_rebasing(self):
        r = generate('Circuit Board', 120, inputs='raw', station='box', proliferator=3)
        self.assertEqual(len(r.modules), 3)
        self.assertFalse(any(m.row.ports for m in r.modules))
        self.assertEqual(r.plan.imports, {1001: Fraction(384, 5), 1002: Fraction(192, 5), 1143: Fraction(158, 25)})
        self.check_boxes(r.combined_blueprint(), [1001, 1002, 1101, 1104, 1143, 1143, 1143],
                         [1101, 1104, 1301])
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            generate('Circuit Board', 120, inputs='raw', station='box', proliferator=3,
                     mass_construction=1).combined_blueprint()

    def test_ordinary_sorters_compare_both_designs_but_pile_sorters_do_not(self):
        for tier in (2011, 2012, 2013):
            opts = dict(station='box', use=tier)
            cheap = generate('Gear', 10, **opts)
            efficient = generate('Gear', 10, optimize='power', **opts)
            self.assertLess(cheap.buildings, efficient.buildings)
            self.assertLess(efficient.power_kw, cheap.power_kw)
            self.check_boxes(cheap.combined_blueprint(), [1101], [1201])
            self.check_boxes(efficient.combined_blueprint(), [1101], [1201], split=True)
        pile = generate('Gear', 10, use=2014, station='box', optimize='power', proliferator=3)
        self.assertIn('Box transfers: Pile Sorter', report(pile))
        self.check_boxes(pile.combined_blueprint(), [1101, 1143], [1201])

    def test_splitters_lift_the_endpoint_cap_but_not_the_machine_arm_limit(self):
        opts = dict(station='box', use='sorter1')
        result = generate('Titanium Ingot', 90, **opts)
        self.assertEqual((result.modules[0].count, result.modules[0].repeat), (2, 1))
        self.assertEqual(result.modules[0].row.capacity, 90)
        self.check_boxes(result.combined_blueprint(), [1004], [1106], split=True)
        factory = generate('Processor', optimize='throughput', budget=100, **opts)
        self.assertEqual(factory.rate, 225)
        self.assertLessEqual(factory.buildings, 100)
        self.assertIn('Box transfers: Splitters under depots', report(factory))
        self.check_boxes(factory.combined_blueprint(), [1301, 1302], [1303], split=True)
        coated = generate('Processor', 120, proliferator=3, self_spray=True, **opts)
        self.check_boxes(coated.combined_blueprint(), [1301, 1302, 1143], [1303], split=True)
        labs = generate_science('blue,red', 60, optimize='power', **opts)
        self.check_boxes(labs.combined_blueprint(), [6001, 6002], [], split=True)

    def test_both_depot_arms_limit_the_whole_line(self):
        # Without Splitter research no direct belt connection is available.
        opts = dict(station='box', use='sorter1', research=RESEARCH['all'].without_technologies(1602))
        # One 90/min extractor, two ore per craft, even with max station stacking.
        titanium = generate('Titanium Ingot', 90, **opts)
        self.assertEqual((titanium.modules[0].row.capacity, titanium.modules[0].repeat), (45, 2))
        self.check_boxes(titanium.combined_blueprint(), [1004, 1004], [1106, 1106])
        # The same tier must collect the extra products too: 72 crafts yield 90/min.
        iron = generate('Iron Ingot', 180, proliferator=3, **opts)
        self.assertEqual((iron.modules[0].row.capacity, iron.modules[0].repeat), (72, 2))
        self.assertEqual(iron.counts, generate('Iron Ingot', 180, proliferator=3, station_stacking=0, **opts).counts)
        piled = generate('Iron Ingot', 1080, use=['belt1', 2014], station='box', pile_sorter_level=3)
        self.assertEqual(piled.modules[0].row.capacity, 1080)  # Mk.I belt with three-high cargo
        self.assertEqual(piled.modules[0].repeat, 1)
        single = generate('Titanium Ingot', 45, **opts)
        bounded = generate('Titanium Ingot', optimize='throughput', budget=single.buildings, **opts)
        self.assertEqual(bounded.rate, 45)
        with self.assertRaisesRegex(ValueError, 'budget'):
            generate('Titanium Ingot', 46, budget=single.buildings, **opts)

    def test_matrix_banks_and_science(self):
        white = generate(6006, 48, station='box', max_lab_height=2)
        self.check_boxes(white.combined_blueprint(), [6001, 6002, 6003, 6004, 6005, 1122], [6006, 6006])
        colored = generate_science('blue,red,yellow,purple,green', 240, station='box', proliferator=3)
        self.check_boxes(colored.combined_blueprint(), [6001, 6002, 6003, 6004, 6005, 1143], [])

    def test_spray_port_label_and_signed_latitude(self):
        r = generate('Processor', 120, station='box', proliferator=3, spray_delivery='belt')
        m, = r.modules
        label, = m.row.ports
        x, y = map(int, label.split('(')[1].split(')')[0].split(','))
        self.assertTrue(any(b.params == (1143, 0) and (b.x, b.y) == (x, y) for b in m.row.buildings))
        self.check_boxes(m.blueprint, [1301, 1302], [1303])
        for angle in (50, -50):
            target = generate('Processor', 120, station='box', latitude=angle, proliferator=3, self_spray=True)
            self.assertEqual(target.rate, 120)
            _, areas, records = read_slice(target.combined_blueprint())
            self.assertEqual(areas[0][3], target.latitude.segments)
            self.assertEqual(Counter(l[0] for _, l, _ in records), target.counts)

    def test_locks_and_incompatible_options(self):
        profile = RESEARCH['mid'].without_technologies(1604)
        self.assertEqual(generate('Gear', station='box', research=profile).stations, 0)
        for rid in (86, 122):
            locked = replace(profile, recipes=profile.recipes - {rid})
            with self.assertRaisesRegex(ValueError, 'Depot Mk.I and Logistics Distributor'):
                generate('Gear', station='box', research=locked)
        for kwargs in (dict(max_stations=1), dict(warpers='box'), dict(pizza=True),
                       dict(proliferator=1, spray_delivery='ils'), dict(startup='station')):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                generate('Gear', station='box', **kwargs)
        with self.assertRaisesRegex(ValueError, 'refinery loops'):
            generate('Hydrogen', recipes={1120: 58}, station='box')
        with self.assertRaisesRegex(ValueError, 'Ray Receiver'):
            generate('Critical Photon', station='box')
        with self.assertRaisesRegex(ValueError, 'Ejectors'):
            generate('Solar Sail', station='box', sail_orbit=1)
