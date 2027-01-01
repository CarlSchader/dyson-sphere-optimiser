"""Packing closed distributor factories, including the actual combined wire."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import unittest

from dsp import generate, lat_layout
from dsp.cli import main, report
from dsp.codec import bounds
from dsp.layout import Row
from dsp.packing import MAX_HEIGHT, MAX_WIDTH, pack
from tests.test_slice_codec import read_slice


WARPER = dict(optimize='footprint', research='all', warpers='auto', proliferator=3,
              spray_mode='extra', spray_delivery='auto', station='box', rate=60, inputs=4,
              caps=['belt3', 'pile sorter', 'assembler2', 'arc smelter', 'chemical plant'],
              recipes={1210: 79}, search_budget=256, intermediates='box')


class BoxPackingTests(unittest.TestCase):
    def check_copies(self, result, text):
        """Each stamp may turn, but nothing within it may move or change owner."""
        header, _, records = read_slice(text)
        self.assertEqual(Counter(links[0] for _, links, _ in records), result.counts)
        belts = [pose[2:5] for pose, links, _ in records if links[0] in (2001, 2002, 2003)]
        self.assertEqual(len(belts), len(set(belts)))
        start = 0
        for m in result.modules:
            for _ in range(m.repeat):
                source = m.row.buildings
                anchor = records[start][0]
                turn = round((anchor[8] - source[0].yaw) / 90) % 4

                def rotate(x, y):
                    return ((x, y), (y, -x), (-x, -y), (-y, x))[turn]

                x0, y0 = rotate(source[0].x, source[0].y)
                dx, dy = round(anchor[2] - x0), round(anchor[3] - y0)
                for i, b in enumerate(source, start):
                    pose, links, params = records[i]
                    self.assertEqual(pose[0], i)
                    self.assertEqual(links[:2], (b.item, b.model))
                    self.assertEqual(links[2:4], tuple(j + start if j >= 0 else -1 for j in (b.output, b.input)))
                    self.assertEqual(links[4:], (b.output_to_slot, b.input_from_slot, b.output_from_slot,
                                                b.input_to_slot, b.output_offset, b.input_offset, b.recipe, b.filter_id))
                    self.assertEqual(params, b.params)
                    for x, y, yaw, xy, angle in ((b.x, b.y, b.yaw, 2, 8), (b.x2, b.y2, b.yaw2, 5, 9)):
                        if x is None:
                            continue
                        u, v = rotate(x, y)
                        self.assertAlmostEqual(pose[xy], u + dx, places=4)
                        self.assertAlmostEqual(pose[xy + 1], v + dy, places=4)
                        self.assertAlmostEqual(pose[angle], (yaw + 90 * turn) % 360, places=4)
                start += len(source)
        self.assertEqual(start, len(records))
        bs = result._packed_buildings()
        self.assertEqual(header[4:6], bounds(bs)[2:])
        lat_layout.check_equatorial(Row(*header[4:6], result.rate, result.counts, bs, ()))
        return header[4:6]

    def test_warper_command_shortens_then_nests_all_eight_stages(self):
        args = ['space warper', '--optimize', 'footprint', '--research', 'all', '--warpers', 'auto',
                '--proliferator', '3', '--spray-mode', 'extra', '--spray-delivery', 'auto', '--cap', 'belt3',
                '--cap', 'pile sorter', '--cap', 'assembler2', '--cap', 'arc smelter', '--cap', 'chemical plant',
                '--station', 'box', '--dense', '--rate', '60', '--inputs', '4', '--recipe', 'space warper=79',
                '--combine', '--search-budget', '256', '--intermediates', 'box']
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        text, = out.getvalue().splitlines()
        dense = generate(1210, **WARPER, compact='dense')
        original = generate(1210, **WARPER)
        self.assertEqual(dense.combined_blueprint(), text)
        self.assertEqual((dense.rate, len(dense.modules), dense.stations), (60, 8, 0))
        self.assertEqual((dense.plan, dense.power_kw), (original.plan, original.power_kw))
        self.assertEqual([m.row.capacity for m in dense.modules], [m.row.capacity for m in original.modules])
        for item in original.counts.keys() - {2003, 2201}:
            self.assertEqual(dense.counts[item], original.counts[item])
        self.assertLess(dense.buildings, 480)
        w, h = self.check_copies(dense, text)
        self.assertLess(w * h, 1200)  # previously a 50 x 58 selection (2,900 cells)
        self.assertIn(f'Combined selection: {w} x {h}', err.getvalue())
        self.assertIn(f'{dense.buildings} buildings, {w * h} grid cells', err.getvalue())
        # Compare against shelf packing of the *same* already shortened rows.
        sw, sh = bounds(pack(dense.modules, None))[2:]
        self.assertLess(w * h, sw * sh)
        balanced = generate(1210, **WARPER, compact=True)
        bw, bh = read_slice(balanced.combined_blueprint())[0][4:6]
        self.assertLessEqual(abs(bw - bh), abs(w - h))
        self.assertLessEqual(w * h, bw * bh)

    def test_repeated_splitter_rows_and_limits(self):
        r = generate('Steel', 720, station='box', search='rows', optimize='footprint',
                     caps=['belt2', 'sorter2', 'arc smelter'], proliferator=3, compact='dense')
        m, = r.modules
        self.assertGreater(m.repeat, 1)
        self.assertTrue(r.counts[2020])
        self.check_copies(r, r.combined_blueprint())
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            pack(r.modules, r.buildings - 1, preference='dense')
        with self.assertRaisesRegex(ValueError, 'do not fit'):
            pack([replace(m, repeat=10**80)], None, preference='dense')

    def test_footprint_uses_actual_clearance_when_repeat_pitches_wont_fit(self):
        r = generate('Gear', 10, station='box', optimize='footprint')
        m, = r.modules
        # The independent repeat pitch may reserve more than a closed paste needs.
        padded = replace(m, row=replace(m.row, width=MAX_WIDTH, height=MAX_HEIGHT), repeat=2)
        with self.assertRaisesRegex(ValueError, 'do not fit'):
            pack([padded], None)
        guarded = replace(r, modules=(padded,))
        w, h = self.check_copies(guarded, guarded.combined_blueprint())
        self.assertLess(w * h, r.footprint * 2)

    def test_open_service_corridors_and_station_exclusion_remain_reserved(self):
        for station, delivery in (('box', 'belt'), ('ils', 'box'), ('pls', 'box')):
            with self.subTest(station=station):
                r = generate('Circuit Board', 60, inputs='raw', station=station, proliferator=3,
                             spray_delivery=delivery, compact='dense', search='rows')
                self.assertEqual(r._packed_buildings(), pack(r.modules, None))
                if delivery == 'belt':
                    self.assertEqual(report(r, combined=True).count('spray belt input'), 3)

    def test_projected_factory_uses_the_original_rows_and_fits_the_whole_selection(self):
        r = generate(1210, **WARPER, compact='dense', latitude=60)
        bs = r._packed_buildings()
        self.assertEqual(Counter(b.item for b in bs), r.counts)
        _, areas, records = read_slice(r.combined_blueprint())
        self.assertEqual(areas[0][3], r.latitude.segments)
        self.assertEqual(len(records), len(bs))
        self.assertTrue(all(m.original_row is not None for m in r.modules))
        self.assertTrue(all(b.item != 2107 or b.params[0] == 2 for b in bs))
