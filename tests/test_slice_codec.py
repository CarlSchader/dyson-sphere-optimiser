"""Independent checks of the native area table and local/global index conventions."""

import base64
from copy import deepcopy
from dataclasses import replace
import gzip
import struct
import unittest

from dsp import generate
from dsp.codec import Building, _checksum, encode, encode_slice
from dsp.planet import BANDS, SUPPORTED_SLICES, pizza_spec


def raw(text):
    return gzip.decompress(base64.b64decode(text.split('"')[1], validate=True))


def read_slice(text):
    data = raw(text)
    header = struct.unpack_from('<7iB', data)
    areas = [struct.unpack_from('<bb6h', data, 29 + 14 * i) for i in range(header[-1])]
    pos = 29 + 14 * len(areas)
    count, = struct.unpack_from('<i', data, pos)
    pos += 4
    records = []
    for _ in range(count):
        pose = struct.unpack_from('<ib8f', data, pos)
        links = struct.unpack_from('<2h2i6b2h', data, pos + 37)
        n, = struct.unpack_from('<h', data, pos + 59)
        params = struct.unpack_from(f'<{n}i', data, pos + 61)
        records.append((pose, links, params))
        pos += 61 + 4 * n
    if pos != len(data):
        raise AssertionError('unexpected bytes after final building')
    return header, areas, records


class SliceCodecTests(unittest.TestCase):
    def test_standalone_changes_only_the_segment_word(self):
        args = [Building(2201, 44, -5, 4), Building(2201, 44, 6, 10)], 'Poles', 2201
        plain = encode(*args)
        self.assertEqual(encode(*args, segments=200), plain)
        for band in BANDS:
            text = encode(*args, segments=band.segments)
            data = bytearray(raw(plain))
            struct.pack_into('<h', data, 33, band.segments)
            self.assertEqual(raw(text), data)
            self.assertEqual(read_slice(text)[0], (1, 6, 3, 0, 12, 7, 0, 1))
        for segments in (0, -1, 161, 160.0, True, 800):
            with self.subTest(segments=segments), self.assertRaises(ValueError):
                encode(*args, segments=segments)

    def test_north_and_south_area_vectors(self):
        # Whole-segment west meridian, inclusive boundary widths. The first
        # two northern areas also match the published 1/20 boundary template.
        vectors = {
            'north': ((1, 0, 0, 0, 51, 181, 0, 4), [
                (0, -1, 0, 200, 0, 0, 51, 81), (1, 0, 0, 160, 0, 81, 41, 50),
                (2, 1, 0, 120, 0, 50, 31, 25), (3, 2, 0, 100, 0, 25, 26, 25),
            ]),
            'south': ((1, 0, 80, 3, 51, 181, 3, 4), [
                (0, 1, 0, 100, 0, -25, 26, 25), (1, 2, 0, 120, 0, -25, 31, 25),
                (2, 3, 0, 160, 0, -50, 41, 50), (3, -1, 0, 200, 0, 0, 51, 81),
            ]),
        }
        tower = [Building(2201, 44, 2, 3, yaw=90)]
        for hemisphere, (expected_header, expected_areas) in vectors.items():
            spec = pizza_spec(20, hemisphere)
            # Two intervening bands have no buildings; order is not area order.
            placements = [(3, 5, 6, tower), (1, 0, 0, []), (0, 8, 0, tower)]
            text = encode_slice(spec, iter(placements), 'A, B', 2201, 'one slice')
            self.assertEqual(text, encode_slice(spec, placements, 'A, B', 2201, 'one slice'))
            prefix, checksum = text.rsplit('"', 1)
            self.assertEqual(checksum, _checksum(prefix.encode('ascii')))
            header, areas, records = read_slice(text)
            self.assertEqual(header, expected_header)
            self.assertEqual(areas, expected_areas)
            self.assertEqual(len(records), 2)
            root = header[6]
            self.assertEqual(records[0][0][:4], (0, 3 - root, 7, 9))
            self.assertEqual(records[1][0][:4], (1, root, 10, 4 if hemisphere == 'north' else 3))

    def test_cursor_reconstructs_signed_rows_in_every_band(self):
        for slices in SUPPORTED_SLICES:
            for side in ('north', 'south'):
                spec = pizza_spec(slices, side)
                stamps = [(b.index, 0, 0, [Building(2201, 44, 0, 0),
                                            Building(2201, 44, b.width - 1, b.height - 1)])
                          for b in spec.bands]
                header, areas, records = read_slice(encode_slice(spec, stamps, 'Corners', 2201))
                _, cx, cy, target, width, height, root, n = header
                self.assertEqual((cx, target, width), (0, root, 1000 // slices + 1))
                self.assertEqual((height, n), (156, 3) if slices == 40 else (181, 4))
                for band in spec.bands:
                    first, last = records[2 * band.index:2 * band.index + 2]
                    area = first[0][1]
                    self.assertEqual(areas[area][3], band.segments)
                    self.assertEqual(areas[area][6], band.cells // slices + 1)
                    origin = -cy
                    while area != root:
                        origin += areas[area][5]
                        area = areas[area][1]
                    self.assertEqual((origin + first[0][3], origin + last[0][3]),
                                     (band.min_row, band.max_row))

    def test_repeats_rebase_every_link_and_both_poses_without_recentering(self):
        # Exercise real priority junctions, stack links, ports, labels, recipe
        # settings and fractional sorter poses, not just arbitrary integers.
        recipe = generate('Hydrogen', 15, recipes={'Hydrogen': 58}, startup='station',
                          station='pls', search='rows').modules[0].row.buildings
        lab = generate('Blue Matrix', 180, station='pls', search='rows').modules[0].row.buildings
        self.assertTrue(any(b.item == 2020 for b in recipe))
        self.assertTrue(any(b.item in (2901, 2902) and b.z > 0 for b in lab))
        placements = [(0, -1, 6, recipe), (2, 5, 7, lab), (0, 10, 49, recipe), (3, -2, 2, lab)]
        original = deepcopy(placements)
        for side in ('north', 'south'):
            text = encode_slice(pizza_spec(20, side), placements, 'Repeat', 1120)
            _, _, records = read_slice(text)
            base = 0
            for band, x, y, stamp in placements:
                if side == 'north' and band == 0:
                    y += 1
                for i, b in enumerate(stamp):
                    pose, links, params = records[base + i]
                    self.assertEqual(pose[:2], (base + i, band if side == 'north' else 3 - band))
                    expected = (b.x + x, b.y + y, b.z, (b.x if b.x2 is None else b.x2) + x,
                                (b.y if b.y2 is None else b.y2) + y, b.z if b.z2 is None else b.z2,
                                b.yaw, b.yaw if b.yaw2 is None else b.yaw2)
                    for actual, want in zip(pose[2:], expected, strict=True):
                        self.assertAlmostEqual(actual, want, delta=2e-5)
                    self.assertEqual(links, (b.item, b.model, base + b.output if b.output >= 0 else -1,
                                            base + b.input if b.input >= 0 else -1, b.output_to_slot,
                                            b.input_from_slot, b.output_from_slot, b.input_to_slot,
                                            b.output_offset, b.input_offset, b.recipe, b.filter_id))
                    self.assertEqual(params, b.params)
                base += len(stamp)
            self.assertEqual(len(records), base)
        self.assertEqual(placements, original)

    def test_invalid_stamps_and_cross_module_links_rejected(self):
        spec = pizza_spec()
        tower = Building(2201, 44, 0, 0)
        for index, dx, dy, b in ((-1, 0, 0, tower), (4, 0, 0, tower), (True, 0, 0, tower),
                                 (0, 1.5, 2, tower), (0, 50, 0, tower), (1, 0, 50, tower),
                                 (1, -1, 0, tower), (2, 0, -1, tower),
                                 (3, 0, 0, replace(tower, x2=25)),
                                 (0, 0, 0, replace(tower, y2=79.5)),
                                 (0, 0, 0, replace(tower, output=1)),
                                 (0, 0, 0, replace(tower, input=-2))):
            with self.subTest(index=index, dx=dx, dy=dy, b=b), self.assertRaises(ValueError):
                encode_slice(spec, [(0, 2, 2, [tower]), (index, dx, dy, [b])], 'Bad', 0)
        with self.assertRaises(ValueError):
            encode_slice(spec, [], 'Empty', 0)
        with self.assertRaises(ValueError):
            encode_slice(spec, [(0, 0, 0, [tower]), (1, 0, 0, None)], 'Bad', 0)
        with self.assertRaises(ValueError):
            encode_slice(replace(spec, bands=spec.bands[:2]), [(0, 0, 0, [tower])], 'Bad', 0)
