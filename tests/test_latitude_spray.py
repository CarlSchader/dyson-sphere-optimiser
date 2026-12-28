"""Verify the actual spray supply on centred, single-ILS production arrays."""

from collections import Counter
import unittest

from dsp import RESEARCH, generate
from tests.test_slice_codec import read_slice


class LatitudeSprayTests(unittest.TestCase):
    def check_export(self, product, minimum, requested='auto', *, expected=None, **overrides):
        options = dict(optimize='throughput', research='all-no-fog-machines', station='ils',
                       max_stations=1, proliferator=3, spray_mode='auto', warpers='auto', latitude=-40,
                       spray_delivery=requested, recipes={1123: 32} if product == 1123 else None)
        result = generate(product, **(options | overrides))
        self.assertGreaterEqual(result.rate, minimum)
        self.assertEqual(result.station_flow.returned, result.rate)
        self.assertEqual(result.latitude.row, -111)
        module, = result.modules
        header, areas, records = read_slice(module.blueprint)
        self.assertEqual([a[3] for a in areas], [160])
        self.assertEqual(header[2], header[5] // 2)
        # Both native wire poses must lie in the signed band after centering.
        ys = [result.latitude.row + pose[k] - header[2] for pose, _, _ in records for k in (3, 6)]
        self.assertGreaterEqual(min(ys), -130)
        self.assertLessEqual(max(ys), -81)
        counts = Counter(links[0] for _, links, _ in records)
        self.assertEqual(counts, result.counts)
        self.assertEqual((counts[2104], counts[2103]), (1, 0))
        hub, = [pose[0] for pose, links, _ in records if links[0] == 2104]
        settings = records[hub][2]
        self.assertIn((1210, 2, 2, 500), [settings[i:i + 4] for i in range(0, 30, 6)])

        # A belt's signal identifies the Mk.III bus, not whether it is fed.
        # Verify a physical source through native link indices and slot words.
        first, = [pose[0] for pose, links, params in records
                  if links[0] == 2003 and params == (1143, 0)]
        entry = records[first][1]
        extractors = [links for _, links, _ in records if links[0] in range(2011, 2015) and links[2] == first]
        if entry[3] == hub:
            actual = 'ils'
            self.assertFalse(extractors)
            port = entry[5]
            self.assertIn(port, range(12))
            offset = 192 + 4 * port
            mode, slot = settings[offset:offset + 2]
            self.assertEqual(mode, 1)  # outgoing belt from the bound demand slot
            self.assertIn(slot, range(1, 6))
            i = (slot - 1) * 6
            self.assertEqual(settings[i:i + 4], (1143, 2, 2, 2000))
        elif extractors:
            actual = 'box'
            arm, = extractors
            self.assertEqual(arm[11], 1143)
            depot = arm[3]
            self.assertGreaterEqual(depot, 0)
            self.assertEqual(records[depot][1][0], 2101)
            self.assertEqual(records[depot][2][10:40], (1143,) * 30)
            bot, = [(links, params) for _, links, params in records if links[0] == 2107]
            self.assertEqual((bot[0][3], bot[0][11], bot[1][1]), (depot, 1143, 2))
        else:
            actual = 'belt'
            self.assertEqual(entry[3], -1)
        if requested == 'auto' and expected is None:
            self.assertIn(actual, ('ils', 'box'), 'full-rate spray still relies on a loose inlet')
        else:
            self.assertEqual(actual, expected or requested)
        self.assertEqual(module.stage.spray.delivery, actual)
        self.assertEqual(bool(module.row.ports), actual == 'belt')

        # A real directed chain, not an orphan source or isolated elevated belt,
        # must reach the top pickup of every ingredient and return coater.
        visited, bus = set(), set()
        node = first
        while node >= 0:
            self.assertNotIn(node, visited)
            visited.add(node)
            pose, links, _ = records[node]
            self.assertEqual(links[0], 2003)
            bus.add(pose[2:5])
            node = links[2]
        coats = [p for p, links, _ in records if links[0] == 2313]
        self.assertGreater(len(coats), 0)
        # Both-directions painting: one coater per cargo line. A reused ILS
        # has exactly one more occupied port for the Mk.III bus itself.
        self.assertEqual(len(coats) + (actual == 'ils'), sum(bool(p) for p in settings[192:240:4]))
        cargo = {p[2:5] for p, links, _ in records if links[0] == 2003 and p[0] not in visited}
        offsets = {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}
        for pose in coats:
            self.assertIn(pose[2:5], cargo)
            dx, dy = offsets[round(pose[8]) % 360]
            self.assertIn((pose[2] + dx, pose[3] + dy, 1), bus)

    def test_auto_preserves_rate_without_exposed_belt_at_southern_cursor(self):
        # The original box shifted the cursor enough to lose power coverage
        # on the assemblers or cross row -130 on the chemical/smelter lines.
        for item, minimum in ((1303, 7425), (1123, 18000), (1109, 21600), (1301, 14400)):
            with self.subTest(product=item):
                self.check_export(item, minimum)

    def test_explicit_source_is_not_replaced_by_the_preferred_auto_route(self):
        self.check_export(1123, 18000, 'belt')
        self.check_export(1123, 12000, 'box')
        self.check_export(1123, 12000, 'ils')

    def test_full_ils_and_locked_distributor_retain_manual_fallback(self):
        # Motor's three inputs, its output and an explicit warper slot leave
        # no room for Mk.III. With one station and no bots, a belt is correct.
        profile = RESEARCH['all-no-fog-machines'].without_technologies(1608)
        self.check_export(1203, 7200, expected='belt', research=profile, warpers='ils',
                          spray_mode='speed', use=[2305, 2014])
