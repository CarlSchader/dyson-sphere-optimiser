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
            self.assertEqual(settings, (2, mode, 150000, 1) + (0,) * 124)
            p, l, filters = records[depot]
            self.assertEqual((l[0], links[5], pos[2:5]), (2101, 13, (*p[2:4], p[4] + 1.875)))
            self.assertEqual(30 - filters[0], 4 if mode == 2 else 10)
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

    def test_icarus_opt_out_only_changes_the_player_mode(self):
        args = dict(station='box', proliferator=3, inputs='raw', latitude=0)
        default = generate('Circuit Board', 120, **args)
        original = default.combined_blueprint()
        off = generate('Circuit Board', 120, icarus_delivery=False, **args)
        self.assertTrue(default.icarus_delivery)
        self.assertFalse(off.icarus_delivery)
        self.assertEqual((off.counts, off.plan, off.power_kw), (default.counts, default.plan, default.power_kw))
        self.assertEqual(default.combined_blueprint(), original)
        self.assertEqual(generate('Circuit Board', 120, **args).combined_blueprint(), original)
        before = read_slice(original)[2]
        after = read_slice(off.combined_blueprint())[2]
        roles = set()
        for record, actual in zip(before, after, strict=True):
            pose, links, params = record
            if links[0] == 2107:
                self.assertEqual(params[0], 2)  # Provide to and collect from Icarus
                roles.add(params[1])
                record = pose, links, (0, *params[1:])
            self.assertEqual(actual, record)
        self.assertEqual(roles, {1, 2})
        for module in off.modules:
            self.assertEqual({p[0] for _, l, p in read_slice(module.blueprint)[2] if l[0] == 2107}, {0})

    def test_icarus_opt_out_on_auxiliary_boxes_and_placements(self):
        for product, options in ((1101, dict(pizza=True)), (1208, dict(polar=True)),
                                 (1101, dict(compact='dense', max_stations=1, proliferator=3,
                                             spray_delivery='box'))):
            with self.subTest(options=options):
                result = generate(product, 60, station='ils', warpers='box', icarus_delivery=False, **options)
                records = read_slice(result.combined_blueprint())[2]
                boxes = {l[11]: p[:4] for _, l, p in records if l[0] == 2107}
                self.assertIn(1210, boxes)
                if options.get('proliferator'):
                    self.assertIn(1143, boxes)
                self.assertEqual(set(boxes.values()), {(0, 2, 150_000, 1)})

    def test_icarus_cli_for_production_and_science(self):
        for target in (['Gear'], ['--science', '--matrix', 'blue']):
            for flag in ([], ['--no-icarus']):
                with self.subTest(target=target, flag=flag):
                    out, err = StringIO(), StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        self.assertEqual(main([*target, '--station', 'box', '--proliferator', '3', *flag]), 0)
                    records = read_slice(out.getvalue().strip())[2]
                    self.assertEqual({p[0] for _, l, p in records if l[0] == 2107}, {0 if flag else 2})
                    self.assertIn('Icarus delivery disabled' if flag else 'provide to and collect from Icarus',
                                  err.getvalue())
        for fn, product in ((generate, 'Gear'), (generate_science, 'blue')):
            with self.assertRaisesRegex(ValueError, 'icarus_delivery'):
                fn(product, icarus_delivery=0)

    def test_collection_separates_coproducts_and_repeated_item_roles(self):
        both = generate('Graphene', 240, recipes={1123: 32}, station='box', proliferator=3)
        self.assertEqual(both.plan.surplus, {1120: 120})
        self.check_boxes(both.combined_blueprint(), [1011, 1143], [1123, 1120])
        spray = generate(1143, 60, station='box', proliferator=3)
        self.check_boxes(spray.combined_blueprint(), [1142, 1124, 1143], [1143])
        warpers = generate('Space Warper', 1, station='box')
        self.assertNotIn('Space Warper provider', report(warpers))

    def test_raw_intermediate_transfers_and_combined_rebasing(self):
        r = generate('Circuit Board', 120, inputs='raw', station='box', proliferator=3, intermediates='box')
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
        result = generate('Titanium Ingot', 90, search='rows', **opts)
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
        opts = dict(station='box', use='sorter1', search='rows',
                    research=RESEARCH['all'].without_technologies(1602))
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

    def test_steel_shares_a_single_output_and_splits_only_the_input_feeds(self):
        options = dict(station='box', optimize='footprint', proliferator=3, spray_mode='extra',
                       caps=['belt2', 'sorter2', 'Arc Smelter'])
        rows = generate('Steel', 720, search='rows', **options)
        straight = generate('Steel', 720, **options)
        dense = generate('Steel', 720, compact='dense', **options)
        self.assertEqual(dense.plan, straight.plan)
        self.assertEqual(dense.plan.imports, {1101: 1728, 1143: Fraction(204, 5)})
        self.assertLess(dense.footprint, straight.footprint)
        self.assertLess(dense.footprint, rows.footprint // 2)
        self.assertLess(dense.buildings, rows.buildings)
        self.assertEqual(dense.power_kw, straight.power_kw)
        for result in (straight, dense):
            module, = result.modules
            self.assertEqual((module.design, module.array_lines, module.count, module.repeat), ('array', 2, 29, 1))
            self.assertEqual(module.row.capacity, 576)
            records = self.check_boxes(module.blueprint, [1101] * 4 + [1143], [1103], split=True)
            self.assertEqual(Counter(l[0] for _, l, _ in records), result.counts)
            self.assertEqual(sorted(Counter(p[3] for p, l, _ in records if l[0] == 2302).values()), [14, 15])
            feed_arms = {l[3]: l[2] for _, l, _ in records if l[0] == 2012 and records[l[2]][1][0] == 2302}
            outputs = {l[2]: l[3] for _, l, _ in records if l[0] == 2012 and records[l[3]][1][0] == 2302}
            self.assertEqual(len(outputs), 29)  # no two arms unload at the same belt node
            self.assertCountEqual(outputs.values(), feed_arms.values())
            for node, smelter in feed_arms.items():
                self.assertEqual(abs(records[node][0][3] - records[smelter][0][3]), 2)
            previous = {l[2]: p[0] for p, l, _ in records if l[0] == 2002 and l[2] >= 0}
            coats = {(p[2], p[3]) for p, l, _ in records if l[0] == 2313}
            upper = {p[2:4] for p, l, _ in records if l[0] == 2002 and p[4] == 1}
            for p, l, _ in records:
                if l[0] == 2313:
                    self.assertIn((p[2] - (1 if p[8] == 90 else -1), p[3]), upper)
            served = []
            for p, l, params in records:
                if l[0] != 2002 or not params or params[0] not in (1101, 1103):
                    continue
                incoming = params[0] == 1101
                node, taps, crossings = p[0], [], 0
                while node >= 0:
                    pose, wire, _ = records[node]
                    crossings += pose[2:4] in coats
                    if node in (feed_arms if incoming else outputs):
                        self.assertEqual(crossings, 1)  # before pickup / after final deposit
                        taps.append(node)
                    node = wire[2] if incoming else previous.get(node, -1)
                if incoming:
                    served.append(len(taps))
                    self.assertLessEqual(len(taps) * 60, 720)
                else:
                    self.assertCountEqual(taps, outputs.keys())
                    self.assertEqual(len({records[j][0][3] for j in taps}), 1)
            self.assertEqual(sorted(served), [7, 7, 7, 8])

    def test_single_feed_per_bank_at_the_belt_limit_and_without_splitters(self):
        r = generate('Steel', 600, station='box', optimize='footprint', proliferator=3,
                     caps=['belt2', 'sorter2', 'Arc Smelter'])
        module, = r.modules
        self.assertEqual((module.count, module.repeat, module.array_lines), (24, 1, 2))
        self.check_boxes(module.blueprint, [1101, 1101, 1143], [1103], split=True)
        # Two independent 90/min ore extraction arms now support one shared
        # 90/min product arm, even without Splitter research.
        locked = RESEARCH['all'].without_technologies(1602)
        r = generate('Titanium Ingot', 90, station='box', use='sorter1', research=locked)
        self.assertEqual((r.modules[0].repeat, r.modules[0].row.capacity), (1, 90))
        self.check_boxes(r.combined_blueprint(), [1004, 1004], [1106])

    def test_paired_capacity_follows_independent_limits_and_paste_budgets(self):
        opts = dict(station='box', proliferator=3, caps=['belt2', 'sorter2', 'Arc Smelter'])
        bounded = generate('Steel', optimize='throughput', budget=300, **opts)
        self.assertEqual(bounded.rate, 600)
        self.assertLessEqual(bounded.buildings, 300)
        self.assertGreater(bounded.rate, generate('Steel', optimize='throughput', budget=300,
                                                  search='rows', **opts).rate)
        # With one additional feed the longer row can serve a thirteenth smelter.
        uneven = generate('Steel', 620, optimize='footprint', compact='dense', **opts)
        self.assertEqual((uneven.counts[2302], uneven.modules[0].row.capacity), (25, 500))
        self.check_boxes(uneven.combined_blueprint(), [1101] * 3 + [1143], [1103], split=True)
        # One shared output must not be credited twice.
        extra = generate('Steel', 721, optimize='footprint', **opts)
        self.assertGreater(extra.modules[0].repeat, 1)
        limited = generate('Steel', 720, optimize='footprint', mass_construction=2, compact='dense', **opts)
        self.assertGreater(limited.modules[0].repeat, 1)
        self.assertLessEqual(len(limited.modules[0].row.buildings), 300)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            limited.combined_blueprint()

    def test_paired_box_routes_with_pile_sorters_and_latitude(self):
        opts = dict(station='box', proliferator=3, optimize='footprint', compact='dense',
                    use=['belt2', 'Pile Sorter', 'Arc Smelter'])
        piled = generate('Steel', 720, **opts)
        self.assertEqual((piled.modules[0].array_lines, piled.modules[0].repeat), (2, 1))
        self.assertEqual(piled.modules[0].row.capacity, 580)
        # An upgraded extractor piles enough cargo to serve all 29 machines.
        self.assertEqual(piled.counts[2313], 2)
        self.check_boxes(piled.combined_blueprint(), [1101, 1143], [1103])
        for angle in (-60, 60):
            target = generate('Steel', 720, latitude=angle, pile_sorter_level=0, **opts)
            self.assertEqual((target.modules[0].count, target.modules[0].repeat), (29, 1))
            self.assertEqual(target.modules[0].row.capacity, 576)
            _, areas, records = read_slice(target.combined_blueprint())
            self.assertEqual(areas[0][3], target.latitude.segments)
            self.assertEqual(Counter(l[0] for _, l, _ in records), target.counts)
            self.assertEqual((target.counts[2107], target.counts[2020]), (6, 0))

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
