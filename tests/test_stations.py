import base64
import gzip
import struct
import unittest

from dsp import generate
from dsp.codec import Building, encode
from dsp.stations import station_params


def logistics_records(text):
    """Read item, filter and parameters from the actual single-area v1 payload."""
    raw = gzip.decompress(base64.b64decode(text.split('"')[1], validate=True))
    offset = 47
    for _ in range(struct.unpack_from('<i', raw, 43)[0]):
        item, = struct.unpack_from('<h', raw, offset + 37)
        filter_id, size = struct.unpack_from('<hh', raw, offset + 57)
        if item in (2101, 2103, 2104, 2107):
            yield item, filter_id, struct.unpack_from(f'<{size}i', raw, offset + 61)
        offset += 61 + 4 * size


class StationTests(unittest.TestCase):
    def test_ils_storage_transport_and_belt_directions(self):
        params = station_params('ils', [1101, 1104], [1301], {0: 1104, 1: 1101, 11: 0})
        self.assertEqual(len(params), 2048)
        self.assertEqual(params[:18], (1101, 2, 2, 10000, 0, 0,
                                       1104, 2, 2, 10000, 0, 0,
                                       1301, 1, 1, 10000, 0, 0))
        self.assertEqual(params[192:200], (1, 2, 0, 0, 1, 1, 0, 0))
        self.assertEqual(params[236:240], (2, 0, 0, 0))
        self.assertEqual(params[320:332], (5_000_000, -100000000, 240000000, 1, 480000,
                                           1, 10, 100, 0, 0, 1, 1))
        self.assertFalse(any(params[18:192] + params[200:236] + params[240:320] + params[332:]))

        station = Building(2104, 50, 0, 0, params=params)
        raw = gzip.decompress(base64.b64decode(encode([station], 'ILS', 2104).split('"')[1]))
        self.assertEqual(struct.unpack_from('<h', raw, 106), (2048,))
        self.assertEqual(struct.unpack('<2048i', raw[108:]), params)

    def test_reference_ils_output_bindings(self):
        # Socket choices in Wesmania/dspbp's Example interstellar station 1.
        items = [6001, 6002, 6003, 6004, 6005]
        ports = dict(enumerate([6002, 6002, 6001, 6005, 6005, 6001,
                                6004, 6004, 6001, 6003, 6003, 6001]))
        params = station_params('ils', [], items, ports)
        self.assertEqual(params[192:240:4], (1,) * 12)
        self.assertEqual(params[193:240:4], (2, 2, 1, 5, 5, 1, 4, 4, 1, 3, 3, 1))
        self.assertEqual(params[24:30], (6005, 1, 1, 10000, 0, 0))

    def test_pls_has_four_local_slots(self):
        p = station_params('pls', [1001, 1002, 1003], [1101], {2: 1001, 7: 0})
        self.assertEqual(p[:6], (1001, 2, 0, 5000, 0, 0))
        self.assertEqual(p[18:24], (1101, 1, 0, 5000, 0, 0))
        self.assertEqual(p[200:204], (1, 1, 0, 0))
        self.assertEqual(p[220:224], (2, 0, 0, 0))
        self.assertEqual(p[320], 1_000_000)
        self.assertEqual(p[330:332], (1, 0))

    def test_encoded_production_and_spray_hubs_replenish_drones_and_ils_vessels(self):
        for station, spray, primary in (('ils', 'pls', 2104), ('pls', 'ils', 2103)):
            with self.subTest(station=station):
                factory = generate('Circuit Board', 120, station=station, proliferator=3,
                                   spray_mode='extra', spray_delivery=spray)
                records = list(logistics_records(factory.modules[0].blueprint))
                self.assertCountEqual([item for item, _, _ in records], [2103, 2104])
                for item, _, params in records:
                    self.assertIn(1301 if item == primary else 1143, params[:30:6])
                    self.assertEqual(params[320], 5_000_000 if item == 2104 else 1_000_000)
                    self.assertEqual(params[328:332], (4, 0, 1, 1 if item == 2104 else 0))

    def test_encoded_spray_and_warper_boxes_replenish_bots(self):
        factory = generate('Circuit Board', 120, station='ils', proliferator=3,
                           spray_mode='extra', spray_delivery='box', warpers='box')
        records = list(logistics_records(factory.combined_blueprint()))
        bots = {item: p for kind, item, p in records if kind == 2107}
        self.assertEqual(bots.keys(), {1143, 1210})
        for params in bots.values():
            self.assertEqual(params, (0, 2, 150_000, 1) + (0,) * 124)
        depots = [p for kind, _, p in records if kind == 2101]
        self.assertCountEqual(depots, [(0, 9) + (0,) * 8 + (item,) * 30 + (0,) * 70
                                        for item in (1143, 1210)])

    def test_station_wide_output_stack_word(self):
        for kind in ('ils', 'pls'):
            args = kind, [1001, 1002], [1101], {0: 1002, 2: 1001, 7: 0}
            original = station_params(*args)
            self.assertEqual(original[328], 0)  # native research-dependent setting
            for height in range(5):
                fixed = station_params(*args, output_stack=height)
                self.assertEqual(fixed, original[:328] + (height,) + original[329:])
            for invalid in (-1, 5, 1.5, True, '2'):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'output_stack'):
                    station_params(*args, output_stack=invalid)

    def test_invalid_configuration(self):
        for args in [
            ('none', [], [], {}), ('pls', [1001, 1002, 1003, 1004], [1005], {}),
            ('ils', [1001], [1001], {}), ('ils', [0], [], {}), ('ils', [32767], [], {}),
            ('pls', [], [], {0: 1001}),
            ('ils', [1001], [], {-1: 1001}), ('pls', [], [1001], {12: 0}),
        ]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                station_params(*args)
