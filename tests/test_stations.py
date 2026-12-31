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
        self.assertEqual(params[:18], (1101, 2, 2, 20_000, 0, 0,
                                       1104, 2, 2, 20_000, 0, 0,
                                       1301, 1, 1, 20_000, 0, 0))
        self.assertEqual(params[192:200], (1, 2, 0, 0, 1, 1, 0, 0))
        self.assertEqual(params[236:240], (2, 0, 0, 0))
        self.assertEqual(params[320:332], (5_000_000, -100000000, 240000000, 1, 480000,
                                           1, 10, 20, 0, 0, 1, 1))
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
        self.assertEqual(params[24:30], (6005, 1, 1, 20_000, 0, 0))

    def test_pls_has_four_local_slots(self):
        p = station_params('pls', [1001, 1002, 1003], [1101], {2: 1001, 7: 0})
        self.assertEqual(p[:6], (1001, 2, 0, 10_000, 0, 0))
        self.assertEqual(p[18:24], (1101, 1, 0, 10_000, 0, 0))
        self.assertEqual(p[200:204], (1, 1, 0, 0))
        self.assertEqual(p[220:224], (2, 0, 0, 0))
        self.assertEqual(p[320], 1_000_000)
        self.assertEqual(p[330:332], (1, 0))

    def test_storage_exceptions_apply_only_to_demand(self):
        for kind, maximum in [('pls', 10_000), ('ils', 20_000)]:
            items = [1141, 1142, 1143, 1210]
            incoming = station_params(kind, items, [], {})
            outgoing = station_params(kind, [], items, {})
            self.assertEqual(incoming[3:24:6], (maximum, maximum, 2_000, 500))
            self.assertEqual(outgoing[3:24:6], (maximum,) * 4)
            self.assertEqual(incoming[1:24:6], (2,) * 4)
            self.assertEqual(outgoing[1:24:6], (1,) * 4)

    def test_encoded_reused_station_limits_for_each_spray_tier(self):
        for kind, maximum in [('pls', 10_000), ('ils', 20_000)]:
            for tier in (1, 2, 3):
                with self.subTest(station=kind, tier=tier):
                    factory = generate('Circuit Board', 120, station=kind, search='rows',
                                       proliferator=tier, spray_mode='speed', spray_delivery=kind,
                                       warpers='auto')
                    (_, _, p), = logistics_records(factory.modules[0].blueprint)
                    limits = {p[i]: p[i + 3] for i in range(0, 30, 6) if p[i]}
                    expected = {1101: maximum, 1104: maximum, 1301: maximum,
                                1140 + tier: 2_000 if tier == 3 else maximum}
                    if kind == 'ils':
                        expected[1210] = 500
                    self.assertEqual(limits, expected)

    def test_encoded_product_and_service_slots_use_different_limits(self):
        for kind, maximum in [('pls', 10_000), ('ils', 20_000)]:
            # Each tier is both the product and a separate spray feed. Mk.I
            # and Mk.II are also ordinary ingredients of the next tier.
            for tier, ingredients in [(1, (1006,)), (2, (1141, 1112)), (3, (1142, 1124))]:
                with self.subTest(station=kind, tier=tier):
                    item = 1140 + tier
                    factory = generate(item, 60, station=kind, search='rows', warpers='auto',
                                       proliferator=tier, spray_mode='speed', spray_delivery=kind)
                    records = logistics_records(factory.combined_blueprint())
                    slots = [(p[i], p[i + 1], p[i + 3]) for _, _, p in records
                             for i in range(0, 30, 6) if p[i]]
                    expected = [(i, 2, maximum) for i in ingredients]
                    expected += [(item, 1, maximum), (item, 2, 2_000 if tier == 3 else maximum)]
                    if kind == 'ils':
                        expected += [(1210, 2, 500)] * 2
                    self.assertCountEqual(slots, expected)

            with self.subTest(station=kind, product=1210):
                # Automatic warper service must not replace the factory's supply slot.
                factory = generate(1210, 60, station=kind, search='rows', warpers='auto')
                (_, _, p), = logistics_records(factory.modules[0].blueprint)
                self.assertEqual(p[:30:6].count(1210), 1)
                offset = p[:30:6].index(1210) * 6
                self.assertEqual((p[offset + 1], p[offset + 3]), (1, maximum))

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
                    self.assertEqual(params[326:328], (10, 20 if item == 2104 else 100))
                    self.assertEqual(params[328:332], (4, 0, 1, 1 if item == 2104 else 0))

    def test_encoded_spray_and_warper_boxes_replenish_bots(self):
        factory = generate('Circuit Board', 120, station='ils', proliferator=3,
                           spray_mode='extra', spray_delivery='box', warpers='box')
        records = list(logistics_records(factory.combined_blueprint()))
        bots = {item: p for kind, item, p in records if kind == 2107}
        self.assertEqual(bots.keys(), {1143, 1210})
        for params in bots.values():
            self.assertEqual(params, (2, 2, 150_000, 1) + (0,) * 124)
        depots = [p for kind, _, p in records if kind == 2101]
        self.assertCountEqual(depots, [(26, 9) + (0,) * 8 + (item,) * 30 + (0,) * 70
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
