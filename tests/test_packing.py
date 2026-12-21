from dataclasses import replace
from itertools import combinations
from math import hypot
from types import SimpleNamespace
import unittest

from dsp import generate
from dsp.catalog import MACHINES, RECIPES
from dsp.codec import bounds
from dsp.layout import row
from dsp.packing import MAX_HEIGHT, MAX_WIDTH, pack, packed_ports
from dsp.proliferation import Spray


def module(recipe=1, count=1, station='ils', repeat=1, *, spray=None):
    machine = MACHINES[2302 if recipe == 1 else 2303]
    layout = row(RECIPES[recipe], machine, MACHINES[2003], MACHINES[2013], station, count, spray=spray)
    return SimpleNamespace(row=layout, repeat=repeat)


class PackingTests(unittest.TestCase):
    def test_copies_both_poses_rebases_links_and_keeps_module_order(self):
        modules = [module(repeat=2), module(recipe=39, count=3, repeat=3)]
        expected = [m.row for m in modules for _ in range(m.repeat)]
        total = sum(len(t.buildings) for t in expected)
        placed = pack(modules, total)
        self.assertEqual(len(placed), total)
        self.assertEqual(placed, pack(modules, None))
        base = 0
        for tile in expected:
            anchor = tile.buildings[0]
            dx = placed[base].x - anchor.x
            dy = placed[base].y - anchor.y
            for i, b in enumerate(tile.buildings):
                copy = placed[base + i]
                self.assertIsNot(b, copy)
                self.assertEqual(copy.item, b.item)
                self.assertEqual(copy.params, b.params)
                self.assertEqual(copy.input, (base + b.input if b.input >= 0 else -1))
                self.assertEqual(copy.output, (base + b.output if b.output >= 0 else -1))
                self.assertAlmostEqual(copy.x - b.x, dx)
                self.assertAlmostEqual(copy.y - b.y, dy)
                if b.x2 is not None:
                    self.assertAlmostEqual(copy.x2 - b.x2, dx)
                    self.assertAlmostEqual(copy.y2 - b.y2, dy)
            base += len(tile.buildings)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            pack(modules, total - 1)

    def test_station_clearance_in_both_axes_including_dual_hubs(self):
        for kind, item, pitch in [('ils', 2104, 27), ('pls', 2103, 14)]:
            with self.subTest(kind=kind):
                combined = pack([module(39, 1, kind, 8), module(1, 2, kind, 8)], None)
                hubs = [b for b in combined if b.item == item]
                self.assertEqual(len(hubs), 24)
                self.assertGreater(len({s.y for s in hubs}), 1)
                self.assertGreater(len({s.x for s in hubs}), 1)
                for a, b in combinations(hubs, 2):
                    self.assertGreaterEqual(hypot(b.x - a.x, b.y - a.y), pitch)
                self.assertTrue(all(0 <= b.x < MAX_WIDTH and 0 <= b.y < MAX_HEIGHT for b in combined))

    def test_auxiliary_station_mixed_with_smaller_production_hubs(self):
        modules = [module(station='pls', repeat=3),
                   module(station='pls', repeat=3, spray=Spray(3, 'extra', 'ils'))]
        hubs = [b for b in pack(modules, None) if b.item in (2103, 2104)]
        self.assertEqual(len(hubs), 9)
        for a, b in combinations(hubs, 2):
            pitch = 27 if 2104 in (a.item, b.item) else 14
            self.assertGreaterEqual(hypot(b.x - a.x, b.y - a.y), pitch)
        only_spray_hub = module(station='none', spray=Spray(3, 'extra', 'ils'))
        with self.assertRaisesRegex(ValueError, 'production rows'):
            pack([only_spray_hub], None)

    def test_packed_inlets_follow_the_selection_not_reserved_tile_offsets(self):
        modules = [module(spray=Spray(2, 'speed', 'box')),
                   module(repeat=3, spray=Spray(3, 'extra', 'belt', True)),
                   module(spray=Spray(1, 'speed', 'belt'))]
        bs = pack(modules, None)
        x0, y0, _, _ = bounds(bs)
        ports = packed_ports(modules, None)
        self.assertEqual(len(ports), 4)
        self.assertEqual(len(set(ports)), 4)
        for note in ports:
            x, y = map(int, note.split('(')[1].split(')')[0].split(','))
            inlet, = [b for b in bs if b.item == 2003 and (b.x, b.y, b.z) == (x + x0, y + y0, 0)]
            self.assertEqual(inlet.yaw, 180)
            self.assertIn(f'[{inlet.params[0]}]', note)
            self.assertNotIn('[1142]', note)  # no manual hookup for the box
            self.assertFalse(any(b.x == inlet.x and inlet.y < b.y <= inlet.y + 3
                                 and b.z == 0 for b in bs))

    def test_seed_inlets_trace_to_mergers_not_internal_discharge_markers(self):
        options = dict(search='rows', proliferator=3, spray_delivery='belt', warpers='belt')
        for item, recipe in ((1120, 58), (1114, 121)):
            for startup in ('manual', 'station', 'belt'):
                result = generate(item, 60, recipes={item: recipe}, startup=startup, **options)
                modules = [replace(result.modules[0], repeat=2)]
                bs = pack(modules, None)
                x0, y0, _, _ = bounds(bs)
                labels = packed_ports(modules, None)
                for kind in ('spray', 'warper'):
                    self.assertEqual(sum(s.startswith(kind + ' belt input ') for s in labels), 2)
                seeds = [s for s in labels if s.startswith('startup belt input ')]
                self.assertEqual(len(seeds), 2 if startup == 'belt' else 0)
                self.assertEqual(len(labels), len(set(labels)))
                for text in seeds:
                    x, y = map(int, text.split('(')[1].split(')')[0].split(','))
                    inlet, = [b for b in bs if b.item == 2003 and (b.x, b.y, b.z) == (x0 + x, y0 + y, 0)]
                    self.assertEqual((inlet.input, inlet.params), (-1, (item, 0)))
                    self.assertIn('from west', text)
                    for _ in range(len(bs)):
                        self.assertGreaterEqual(inlet.output, 0)
                        if bs[inlet.output].item != 2003:
                            break
                        inlet = bs[inlet.output]
                    junction = bs[inlet.output]
                    self.assertEqual(junction.item, 2020)
                    self.assertEqual(junction.params[inlet.output_to_slot], 0)
                    self.assertTrue(any(b.output == inlet.output and junction.params[b.output_to_slot]
                                        for b in bs))

    def test_rejects_too_close_station_pair(self):
        dual = module(recipe=39)
        first, second = [b for b in dual.row.buildings if b.item == 2104]
        second.x = first.x + 1
        with self.assertRaisesRegex(ValueError, 'station clearance'):
            pack([dual], None)

    def test_rejects_unsupported_or_oversized_pastes(self):
        m = module()
        wide = SimpleNamespace(row=replace(m.row, width=MAX_WIDTH + 1), repeat=1)
        tall = SimpleNamespace(row=replace(m.row, height=MAX_HEIGHT + 1), repeat=1)
        for modules in [[], [module(station='none')], [m, module(station='pls')],
                        [module(repeat=10**80)], [module(repeat=0)], [wide], [tall]]:
            with self.subTest(size=len(modules)), self.assertRaises(ValueError):
                pack(modules, None)
        # Rebasing must not turn a malformed module link into a cross-module link.
        m.row.buildings[0].output = len(m.row.buildings)
        with self.assertRaisesRegex(ValueError, 'link'):
            pack([m, m], None)
