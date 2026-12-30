"""Read back every tower, cargo lane and spray link on compact matrix arrays."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import unittest

from dsp import generate, lat_layout
from dsp.cli import main
from dsp.packing import MAX_HEIGHT
from tests.test_slice_codec import read_slice


OPTIONS = dict(optimize='throughput', station='ils', max_stations=1, research='all-no-fog-machines',
               warpers='auto', proliferator=3, spray_mode='auto', spray_delivery='auto')


class LabCompactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = generate(6001, **OPTIONS)
        cls.dense = generate(6001, **OPTIONS, compact='dense')
        cls.square = generate(6001, **OPTIONS, compact=True)

    def check_blue_export(self, result, expected_heights, *, station_spray=False):
        module, = result.modules
        header, _, records = read_slice(module.blueprint)
        lab = module.machine.id
        sprayed = module.stage.spray is not None
        lines = 3 if station_spray else 4
        self.assertEqual(module.lab_layers, expected_heights * lines)
        self.assertEqual(module.array_lines, lines)
        self.assertEqual(result.rate, lines * 7200)
        self.assertFalse(module.row.ports)
        self.assertIsNone(module.fold_center)  # no tall-collider placement exception for labs
        self.assertLessEqual(module.row.height, MAX_HEIGHT)
        shape = result.compaction[0].after
        self.assertEqual((header[4], header[5]), (shape.width, shape.height))
        self.assertEqual(Counter(links[0] for _, links, _ in records), result.counts)
        self.assertEqual(result.counts[lab], sum(module.lab_layers))
        hub, = [p[0] for p, links, _ in records if links[0] == 2104]
        settings = records[hub][2]
        self.assertEqual(settings[328], 4)
        self.assertIn((1210, 2, 2, 500), [settings[i:i + 4] for i in range(0, 30, 6)])
        belts = {p[0] for p, links, _ in records if links[0] == 2003}
        positions = {records[i][0][2:5]: i for i in belts}
        self.assertEqual(len(positions), len(belts))
        towers = defaultdict(list)
        contacts, uses = defaultdict(list), defaultdict(list)
        painted = {}
        for pose, links, params in records:
            i, _, x, y = pose[:4]
            if links[0] == lab:
                towers[x, y].append(i)
                self.assertEqual((links[10], params), (9, (1, int(sprayed))))
                self.assertEqual(links[4:8], (14, 15, 15, 14))
            elif links[0] == 2313:
                dx = -1 if pose[8] == 90 else 1
                painted[positions[x, y, 0]] = positions[x + dx, y, 1]
            elif links[0] == 2014:
                dst, src = links[2:4]
                if records[src][1][0] == 2101:  # separate depot extractor
                    continue
                inbound = src in belts
                base, tap = (dst, src) if inbound else (src, dst)
                self.assertEqual((records[base][1][0], records[base][0][4]), (lab, 0))
                self.assertIn(records[tap][0][8], (90, 270))  # straight section, never a corner
                contacts[tap].append((base, inbound, links[11]))
        heights = {}
        for column in towers.values():
            column.sort(key=lambda i: records[i][0][4])
            heights[column[0]] = len(column)
            for layer, i in enumerate(column):
                pose, links, _ = records[i]
                self.assertEqual((pose[4], pose[8]), (3 * layer, records[column[0]][0][8]))
                self.assertEqual(links[2:4], (-1, column[layer - 1] if layer else -1))
        self.assertEqual(len(heights), len(module.lab_layers))
        if result is self.square:
            self.assertEqual({records[i][0][8] for i in heights}, {0, 180})
        if result is self.dense:
            self.assertEqual({records[i][0][8] for i in heights}, {0})

        # Trace every serialized chain. Outgoing and returning contacts must
        # agree on tower order when read outwards, even after the hairpin.
        predecessors = Counter(records[i][1][2] for i in belts if records[i][1][2] in belts)
        self.assertTrue(all(n == 1 for n in predecessors.values()))
        visited, cargo, feed = set(), {}, set()
        feed_port = None
        for first in belts - predecessors.keys():
            route = []
            i = first
            while i in belts:
                self.assertNotIn(i, visited)
                route.append(i)
                visited.add(i)
                i = records[i][1][2]
            if records[first][2] == (1143, 0):
                self.assertEqual(i, -1)
                self.assertFalse(feed)  # exactly one source feeds the whole bus
                edge = records[first][1]
                self.assertEqual(edge[3], hub if station_spray else -1)
                if station_spray:
                    feed_port = edge[5]
                    self.assertIn(feed_port, range(12))
                    offset = 192 + 4 * feed_port
                    mode, slot = settings[offset:offset + 2]
                    self.assertEqual(mode, 1)  # outgoing port from a demand slot
                    self.assertIn(slot, range(1, 6))
                    start = (slot - 1) * 6
                    self.assertEqual(settings[start:start + 4], (1143, 2, 2, 2000))
                feed.update(route)
                continue
            inbound = records[first][1][3] == hub
            self.assertEqual(i, -1 if inbound else hub)
            if not inbound:
                route.reverse()
            _, edge, params = records[route[0]]
            item = params[0]
            port = edge[5] if inbound else edge[4]
            self.assertNotIn(port, cargo)
            cargo[port] = item
            direction, slot = settings[192 + port * 4:194 + port * 4]
            self.assertEqual(direction, 1 if inbound else 2)
            if inbound:
                self.assertEqual(settings[6 * (slot - 1)], item)
            arm = []
            coats = 0
            for tap in route:
                coats += tap in painted
                for base, demand, filter_id in contacts[tap]:
                    self.assertEqual((demand, filter_id), (inbound, 0 if inbound else item))
                    self.assertEqual(coats, int(sprayed))
                    arm.append(heights[base])
                    uses[base].append(item)
            self.assertEqual(coats, int(sprayed))
            self.assertEqual(tuple(arm), expected_heights)
            cycles = sum(arm) * (60 if lab == 2902 else 20) * (2 if sprayed else 1)
            self.assertEqual(cycles, 7200)  # full, single Mk.III belt at four-high stacks
        self.assertEqual(visited, belts)
        self.assertEqual(Counter(cargo.values()), {1202: lines, 1301: lines, 6001: lines})
        used = {p for p in range(12) if settings[192 + 4 * p]}
        if station_spray:
            self.assertNotIn(feed_port, cargo)
            self.assertEqual(used, set(cargo) | {feed_port})
            self.assertEqual(len(used), 10)
            self.assertEqual(set(settings[:30:6]), {1202, 1301, 6001, 1143, 1210})
            self.assertEqual((result.counts[2101], result.counts[2107]), (0, 0))
        else:
            self.assertEqual(set(cargo), set(range(12)))
            self.assertEqual(set(settings[:30:6]), {1202, 1301, 6001, 1210, 0})
        self.assertEqual(set(uses), set(heights))
        for attached in uses.values():
            self.assertCountEqual(attached, (1202, 1301, 6001))
        if sprayed:
            self.assertEqual(len(painted), 3 * lines)
            self.assertLessEqual(set(painted.values()), feed)
        else:
            self.assertFalse(feed or painted)
        if sprayed and not station_spray:
            _, requester, modes = next(r for r in records if r[1][0] == 2107)
            depot = requester[3]
            self.assertEqual((requester[11], modes[1], records[depot][1][0]), (1143, 2, 2101))
            self.assertEqual(records[depot][2][10:40], (1143,) * 30)
            self.assertTrue(any(l[0] == 2014 and l[3] == depot and l[2] in feed and l[11] == 1143
                                for _, l, _ in records))

    def test_exact_dense_cli_and_balanced_alternative(self):
        args = ['Electromagnetic Matrix', '--optimize', 'throughput', '--station', 'ils', '--max-stations', '1',
                '--research', 'all-no-fog-machines', '--dense', '--warpers', 'auto', '--proliferator', '3',
                '--spray-mode', 'auto', '--spray-delivery', 'auto']
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        self.assertEqual(out.getvalue().strip(), self.dense.modules[0].blueprint)
        self.assertIn('Compact pass (dense): 1/1 module designs folded', err.getvalue())
        self.assertIn('Electromagnetic Matrix returned to stations: 28800/min', err.getvalue())
        self.assertIn('product returns: 4', err.getvalue())
        self.assertIn('Proliferator Mk.III 1440/min via box', err.getvalue())
        for r in (self.dense, self.square):
            change, = r.compaction
            self.assertEqual((change.before.width, change.before.height, change.before.empty), (173, 30, 2858))
            self.assertTrue(change.changed)
            self.assertGreater(change.tested, 0)
            self.assertLess(change.after.empty, change.before.empty)
            self.assertEqual((r.rate, r.plan, r.power_kw), (28800, self.original.plan, self.original.power_kw))
            self.assertEqual(r.plan.imports, {1202: 28800, 1301: 28800, 1143: 1440})
            self.assertEqual((r.counts[2901], r.counts[2014]), (720, 145))
            self.assertEqual(r.power_kw, 720 * 480 * 5 // 2 + 145 * 144 + 12 * 360 + 60 + 18)
            self.assertEqual((r.station_flow.product_ports, r.station_flow.returned), (4, 28800))
            self.check_blue_export(r, (15,) * 12)
        dense, square = self.dense.compaction[0].after, self.square.compaction[0].after
        self.assertEqual((dense.width, dense.height, dense.empty, self.dense.buildings), (76, 37, 605, 1913))
        self.assertEqual((square.width, square.height, square.empty, self.square.buildings), (56, 64, 1141, 2210))
        self.assertLess(dense.empty, square.empty)
        self.assertLess(square.imbalance, dense.imbalance)
        self.assertEqual(read_slice(self.square.combined_blueprint()), read_slice(self.square.modules[0].blueprint))

    def test_partial_layers_and_advanced_labs_keep_order_and_cargo(self):
        for options, levels in ((dict(max_lab_height=8), (8,) * 19 + (7,) * 4),
                                (dict(research='all', use=[2902], max_lab_height=7), (7,) * 6 + (6,) * 3),
                                (dict(research='all', proliferator=0), (15,) * 8)):
            with self.subTest(options=options):
                r = generate(6001, **(OPTIONS | options), compact=True)
                self.assertTrue(r.compaction[0].changed)
                self.check_blue_export(r, levels)

    def test_research_and_latitude_are_not_bypassed_by_relayout(self):
        low = generate(6001, **OPTIONS, vertical_construction=0, compact=True)
        self.assertTrue(low.compaction[0].changed)
        self.assertEqual(max(low.modules[0].lab_layers), 3)
        self.assertEqual(low.rate, 15840)
        self.assertLess(low.rate, self.square.rate)
        placed = generate(6001, **OPTIONS, latitude=40, compact=True)
        module, = placed.modules
        self.assertEqual(placed.latitude.segments, 160)
        self.assertEqual(module.row, lat_layout.fit_centered(module.original_row, placed.latitude))
        self.assertEqual(placed.station_flow.returned, placed.rate)
        with self.assertRaisesRegex(ValueError, 'station'):
            generate(6006, **OPTIONS, compact=True)  # six-input white science still needs more than one hub

    def test_construction_limits_and_explicit_sources(self):
        for caps, limit in ((dict(budget=self.original.buildings), self.original.buildings),
                            (dict(mass_construction=3), 900)):
            original = generate(6001, **OPTIONS, **caps)
            altered = generate(6001, **OPTIONS, **caps, compact=True)
            self.assertEqual(altered.rate, original.rate)
            self.assertLessEqual(altered.buildings, limit)
            self.assertEqual(altered.modules[0].lab_layers, original.modules[0].lab_layers)
        for source, expected in (('belt', 28800), ('ils', 21600)):
            r = generate(6001, **(OPTIONS | dict(spray_delivery=source)), compact='dense')
            self.assertEqual(r.rate, expected)
            self.assertEqual(r.modules[0].stage.spray.delivery, source)
            self.assertEqual(bool(r.modules[0].row.ports), source == 'belt')
            self.assertEqual(r.station_flow.hubs[0].warpers, 'ils')
            if source == 'ils':
                self.assertEqual((r.spray_rate, r.counts[2901]), (1080, 540))
                self.check_blue_export(r, (15,) * 12, station_spray=True)
