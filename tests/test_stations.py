import base64
import gzip
import struct
import unittest

from dsp.codec import Building, encode
from dsp.stations import station_params


class StationTests(unittest.TestCase):
    def test_ils_storage_transport_and_belt_directions(self):
        params = station_params('ils', [1101, 1104], [1301], {0: 1104, 1: 1101, 11: 0})
        self.assertEqual(len(params), 2048)
        self.assertEqual(params[:18], (1101, 2, 2, 10000, 0, 0,
                                       1104, 2, 2, 10000, 0, 0,
                                       1301, 1, 1, 10000, 0, 0))
        self.assertEqual(params[192:200], (1, 2, 0, 0, 1, 1, 0, 0))
        self.assertEqual(params[236:240], (2, 0, 0, 0))
        self.assertEqual(params[320:329], (1000000, -100000000, 240000000, 1, 480000, 1, 10, 100, 0))
        self.assertFalse(any(params[18:192] + params[200:236] + params[240:320] + params[329:]))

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
        self.assertEqual(p[320], 200000)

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
