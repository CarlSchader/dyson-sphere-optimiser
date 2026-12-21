import base64
import gzip
import struct
import unittest

from dsp.codec import Building, _checksum, encode


class CodecTests(unittest.TestCase):
    def test_md5f_vectors(self):
        # First three from Wesmania/dspbp; padding/block boundaries independently
        # generated with @dspws/blueprint 0.1.0's computeMd5fSlice.
        vectors = {
            b"": "84D1CE3BD68F49AB26EB0F96416617CF",
            b"a": "F10BDDAECB62E5A92433757867EE06DB",
            b"abcd": "FA27C78B6EC31559F0E760CE3F2B03F6",
            b"x" * 55: "82AFB1F033AD264DA6F954EF94C1E492",
            b"x" * 56: "8BB5C3FC1CB5BFD1EF91C6FB26DA3C44",
            b"x" * 64: "F0ADCCB26B1EEDB00EF3F8C5B002EAB5",
            b"1234567890" * 8: "10592397B3F6DDDEA7F1EC6536C0C1D2",
        }
        for data, expected in vectors.items():
            with self.subTest(size=len(data)):
                self.assertEqual(_checksum(data), expected)

    def test_envelope_and_single_building(self):
        tower = Building(2201, 44, -5, 10, yaw=90)
        args = [tower], 'α, /"', 2201, "100%\n!"
        text = encode(*args)
        self.assertEqual(encode(*args), text)
        header, body, digest = text.split('"')
        self.assertEqual(header.split(',')[:8], ['BLUEPRINT:0', '10', '2201', '0', '0', '0', '0', '0'])
        self.assertEqual(header.split(',')[10:], ['%CE%B1%2C%20%2F%22', '100%25%0A%21'])
        self.assertEqual(digest, _checksum(f'{header}"{body}'.encode('ascii')))
        raw = gzip.decompress(base64.b64decode(body, validate=True))
        self.assertEqual(len(raw), 47 + 61)
        self.assertEqual(struct.unpack_from('<7iB', raw), (1, 0, 0, 0, 1, 1, 0, 1))
        self.assertEqual(struct.unpack_from('<bb6hi', raw, 29), (0, -1, 0, 200, 0, 0, 1, 1, 1))
        self.assertEqual(struct.unpack_from('<ib8f', raw, 47), (0, 0, 0, 0, 0, 0, 0, 0, 90, 90))
        self.assertEqual(struct.unpack_from('<2h2i', raw, 84), (2201, 44, -1, -1))
        self.assertEqual((tower.x, tower.y, tower.x2), (-5, 10, None))

    def test_indices_endpoints_and_signed_fields(self):
        buildings = [
            Building(2001, 35, 2, -1, output=1, params=(1101, -1)),
            Building(2011, 41, 2, -1, z=1, yaw=45, x2=-1.75, y2=4.125, z2=0, yaw2=0,
                     input=0, output=2, output_to_slot=7, input_from_slot=-1,
                     input_to_slot=1, input_offset=-3, output_offset=4, filter_id=1001,
                     params=(3,)),
            Building(2302, 62, 0, 4, recipe=1),
        ]
        raw = gzip.decompress(base64.b64decode(encode(buildings, 'row', 1101).split('"')[1]))
        self.assertEqual(struct.unpack_from('<7i', raw), (1, 2, 3, 0, 5, 7, 0))
        self.assertEqual(struct.unpack_from('<2hi', raw, 39), (5, 7, 3))
        self.assertEqual(struct.unpack_from('<hii', raw, 106), (2, 1101, -1))
        self.assertEqual(struct.unpack_from('<ib8f', raw, 116), (1, 0, 4, 0, 1, .25, 5.125, 0, 45, 0))
        self.assertEqual(struct.unpack_from('<hhii6b3hi', raw, 153),
                         (2011, 41, 2, 0, 7, -1, 0, 1, 4, -3, 0, 1001, 1, 3))
        self.assertEqual(struct.unpack_from('<3h', raw, 181 + 55), (1, 0, 0))
        self.assertEqual(len(raw), 181 + 61)

    def test_rejects_unrepresentable_records(self):
        with self.assertRaises(ValueError):
            encode([], 'nothing', 0)
        for kwargs in ({'output': 1}, {'input': -2}, {'yaw2': float('inf')},
                       {'z': float('nan')}, {'x2': 32767}, {'output_offset': 128},
                       {'recipe': -1}, {'filter_id': 32768}, {'params': (2**31,)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                encode([Building(2001, 35, 0, 0, **kwargs)], 'test', 0)
        with self.assertRaises(ValueError):
            encode([Building(2001, 35, 0, 0)], 'title', 0, '↔' * 4000)
