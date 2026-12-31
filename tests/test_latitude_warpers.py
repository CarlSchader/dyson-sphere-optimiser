"""Follow both service paths on actual centred ILS exports, including dense refits."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, generate
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


class LatitudeWarperTests(unittest.TestCase):
    def alloy_cli(self, warpers):
        # Limit the supply so a single line can still saturate it. Otherwise
        # the shorter spray box fits two lines and wins on throughput.
        args = ['Titanium Alloy', '--supply', 'Titanium Ingot=3600',
                '--optimize', 'throughput', '--station', 'ils', '--max-stations', '1',
                '--research', 'all-no-fog-machines', '--dense', '--warpers', warpers,
                '--proliferator', '3', '--spray-mode', 'auto', '--spray-delivery', 'auto', '--latitude', '-60']
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        text, = out.getvalue().splitlines()
        header, areas, records = read_slice(text)
        self.assertEqual([a[3] for a in areas], [100])
        self.assertEqual(header[2], header[5] // 2)
        report = err.getvalue()
        self.assertIn('row -167, 100 segments', report)
        self.assertIn('Titanium Alloy returned to stations: 3600/min', report)
        self.assertIn('Proliferator Mk.III 300/min via ils', report)
        self.assertIn('Compact pass (dense): 1/1 module designs folded', report)
        self.assertIn(f'Total: {len(records)} buildings', report)
        self.assertNotIn('spray belt input', report)
        return records, report

    def check_requester(self, records, item, target):
        # An elevated distributor requests a specific item into the filtered
        # depot. The extractor's destination must be the correct service path.
        arm, = [l for _, l, _ in records if l[0] in range(2011, 2015) and l[2] == target]
        self.assertEqual(arm[11], item)
        depot = arm[3]
        self.assertGreaterEqual(depot, 0)
        self.assertEqual(records[depot][1][0], 2101)
        self.assertEqual(records[depot][2][10:40], (item,) * 30)
        (distributor, params), = [(links, t) for _, links, t in records if links[0] == 2107]
        self.assertEqual((distributor[3], distributor[11]), (depot, item))
        self.assertEqual(params[:4], (2, 2, 150000, 1))  # Icarus both, bot demand, max charge and refill

    def check_spray_bus(self, records, spray):
        bus = set()
        while spray >= 0:
            pose, links, _ = records[spray]
            self.assertEqual(links[0], 2003)
            self.assertNotIn(pose[2:5], bus)
            bus.add(pose[2:5])
            spray = links[2]
        coats = [p for p, links, _ in records if links[0] == 2313]
        self.assertEqual(len(coats), 4)
        for pose in coats:
            self.assertIn((pose[2] - (1 if pose[8] == 90 else -1), pose[3], 1), bus)

    def check_alloy_delivery(self, records, box):
        counts = Counter(links[0] for _, links, _ in records)
        self.assertEqual((counts[2104], counts[2103], counts[2313]), (1, 0, 4))
        hub, = [pose[0] for pose, links, _ in records if links[0] == 2104]
        settings = records[hub][2]
        self.assertEqual(set(settings[:30:6]), {1106, 1103, 1116, 1107, 1143})

        # The outgoing proliferator port must bind the occupied fifth cargo
        # type, not a warper slot or a loose belt substituted for spray.
        spray, = [p[0] for p, links, params in records if links[0] == 2003 and params == (1143, 0)]
        entry = records[spray][1]
        self.assertEqual(entry[3], hub)
        offset = 192 + 4 * entry[5]
        mode, slot = settings[offset:offset + 2]
        self.assertEqual(mode, 1)
        self.assertIn(slot, range(1, 6))
        self.assertEqual(settings[6 * (slot - 1):6 * (slot - 1) + 4], (1143, 2, 2, 2000))
        self.check_spray_bus(records, spray)

        # A marked 1210 belt alone is NOT proof of a supplied tank. Follow it
        # into the dedicated inlet and independently check the actual source.
        tank, = [p[0] for p, links, params in records if links[0] == 2003 and params == (1210, 0)]
        node = tank
        for _ in range(3):
            links = records[node][1]
            self.assertEqual(links[0], 2003)
            node = links[2]
        self.assertEqual(node, hub)
        self.assertIn(links[4], range(12))
        offset = 192 + 4 * links[4]
        self.assertEqual(settings[offset:offset + 2], (2, 0))  # incoming, no regular storage binding
        if box:
            self.assertEqual((counts[2101], counts[2107]), (1, 1))
            self.check_requester(records, 1210, tank)
        else:
            self.assertEqual((counts[2101], counts[2107]), (0, 0))
            self.assertFalse(any(l[0] in range(2011, 2015) and l[2] == tank for _, l, _ in records))

    def test_dense_auto_uses_real_requester_without_sacrificing_spray_or_rate(self):
        records, report = self.alloy_cli('auto')
        self.check_alloy_delivery(records, box=True)
        self.assertIn('warpers via distributor + box', report)
        self.assertIn('in-range Space Warper provider', report)
        self.assertNotIn('warper belt input', report)
        self.assertIn('Automatic warper feeds (including repeats): regular storage 0, requester boxes 1, '
                      'exposed belts 0', report)
        self.assertIn('Automatic spray feeds (including repeats): reused production hubs 1, requester boxes 0', report)
        self.assertIn('minimize manual hookups for automatic spray and warper feeds together', report)

    def test_dense_explicit_warper_belt_is_preserved(self):
        records, report = self.alloy_cli('belt')
        self.check_alloy_delivery(records, box=False)
        self.assertIn('warpers via external belt', report)
        self.assertIn('warper belt input', report)
        self.assertNotIn('Automatic warper feeds', report)

    def test_short_box_fits_two_lines_without_a_supply_cap(self):
        result = generate('Titanium Alloy', optimize='throughput', station='ils', max_stations=1,
                          research='all-no-fog-machines', latitude=-60, proliferator=3,
                          warpers='auto', spray_mode='auto')
        module, = result.modules
        self.assertEqual((result.rate, result.spray_rate, module.array_lines), (5760, 480, 2))
        self.assertEqual((module.stage.spray.delivery, result.station_flow.hubs[0].warpers), ('box', 'ils'))
        self.assertFalse(module.row.ports)

    def test_tight_budget_can_swap_automatic_services_instead_of_exposing_a_belt(self):
        # The dense all-automatic arrangement above is too expensive. A spray
        # box and warpers in regular storage still fit at full output.
        result = generate('Titanium Alloy', optimize='throughput', station='ils', max_stations=1,
                          research='all-no-fog-machines', latitude=-60, compact='dense', proliferator=3,
                          warpers='auto', spray_mode='auto', spray_delivery='auto', budget=891)
        module, = result.modules
        self.assertEqual((result.rate, result.spray_rate, result.stations), (3600, 300, 1))
        self.assertLessEqual(result.buildings, 891)
        self.assertFalse(module.row.ports)
        self.assertEqual((result.auto_feeds.boxes, result.auto_feeds.exposed), (1, 0))
        self.assertEqual(result.station_flow.hubs[0].warpers, 'ils')
        _, _, records = read_slice(module.blueprint)
        self.assertEqual(len(records), result.buildings)
        settings, = [params for _, links, params in records if links[0] == 2104]
        self.assertIn((1210, 2, 2, 500), [settings[i:i + 4] for i in range(0, 30, 6)])
        self.assertNotIn(1143, settings[:30:6])
        self.assertFalse(any(t == (1210, 0) for _, _, t in records))
        first, = [p[0] for p, links, params in records if links[0] == 2003 and params == (1143, 0)]
        self.check_requester(records, 1143, first)
        self.check_spray_bus(records, first)

    def test_rows_can_free_warper_storage_under_building_budget_alone(self):
        options = dict(latitude=-60, optimize='throughput', station='ils', search='rows',
                       research='all-no-fog-machines', warpers='auto', proliferator=3,
                       spray_mode='speed', use=[2315, 2014])
        result = generate('Titanium Alloy', budget=958, **options)
        module, = result.modules
        self.assertEqual(result.rate, 3200)
        self.assertLessEqual(result.buildings, 958)
        self.assertFalse(module.row.ports)
        self.assertEqual((module.stage.spray.delivery, result.station_flow.hubs[0].warpers), ('box', 'ils'))
        text = report(result)
        self.assertIn('Automatic spray feeds (including repeats): reused production hubs 0, requester boxes 1', text)
        self.assertIn('Automatic warper feeds (including repeats): regular storage 1, requester boxes 0', text)
        self.assertIn('Remaining ties minimize total buildings.', text)
        # At 962 structures the more expensive reuse option ties the 942-object
        # box option for rate and automatic hookups; spray reuse wins before cost.
        reuse = generate('Titanium Alloy', budget=962, **options)
        self.assertEqual(reuse.rate, result.rate)
        self.assertGreater(reuse.buildings, result.buildings)
        self.assertEqual((reuse.auto_feeds.reused, reuse.station_flow.hubs[0].warpers), (1, 'box'))
        self.assertIn('Where ILS slots compete, spray ties prefer reuse', report(reuse))

    def test_automatic_counts_include_noncompeting_rows_but_not_warper_requesters(self):
        # Only the motor ILS runs out of slots. Both it and the gear station supply spray.
        result = generate('Electric Motor', inputs='raw', imports=[1101, 1202], supply={1101: 250},
                          latitude=-40, optimize='throughput', station='ils', research='all-no-fog-machines',
                          proliferator=3, warpers='auto', use=[2305, 2014], search='rows', search_budget=1)
        self.assertEqual((result.auto_feeds.reused, result.auto_feeds.total), (2, 2))
        self.assertCountEqual([h.warpers for h in result.station_flow.hubs], ['box', 'ils'])
        for module in result.modules:
            _, _, records = read_slice(module.blueprint)
            station, = [p[0] for p, links, _ in records if links[0] == 2104]
            spray, = [l for _, l, t in records if t == (1143, 0) and l[0] == 2003]
            self.assertEqual(spray[3], station)
        self.assertIn('reused production hubs 2, requester boxes 0', report(result))

    def test_two_hubs_need_a_requester_only_on_the_full_one(self):
        result = generate('Universe Matrix', latitude=-60, optimize='throughput', station='ils',
                          max_stations=2, research='all-no-fog-machines', proliferator=3,
                          warpers='auto', supply={6001: 30})
        self.assertEqual(result.rate, Fraction(75, 2))
        self.assertEqual(result.counts[2107], 1)
        module, = result.modules
        self.assertFalse(module.row.ports)
        _, _, records = read_slice(module.blueprint)
        hubs = {pose[0]: params for pose, links, params in records if links[0] == 2104}
        self.assertEqual(len(hubs), 2)
        occupied, = [i for i, params in hubs.items() if 1143 in params[:30:6]]
        self.assertNotIn(1210, hubs[occupied][:30:6])
        spare, = hubs.keys() - {occupied}
        self.assertIn((1210, 2, 2, 500), [hubs[spare][i:i + 4] for i in range(0, 30, 6)])
        inlet, = [p[0] for p, l, t in records if l[0] == 2003 and t == (1210, 0)]
        self.check_requester(records, 1210, inlet)
        for _ in range(3):
            inlet = records[inlet][1][2]
        self.assertEqual(inlet, occupied)

    def test_regular_rows_free_slot_full_storage_and_locked_box_fallback(self):
        options = dict(latitude=-60, station='ils', max_stations=1, optimize='throughput', warpers='auto',
                       search='rows', proliferator=3, spray_delivery='ils', spray_mode='speed', use=[2315, 2014])
        profile = RESEARCH['all-no-fog-machines']
        regular = generate('Iron Ingot', research=profile, **options)
        self.assertEqual(regular.station_flow.hubs[0].warpers, 'ils')
        _, _, records = read_slice(regular.modules[0].blueprint)
        settings, = [params for _, links, params in records if links[0] == 2104]
        self.assertIn((1210, 2, 2, 500), [settings[i:i + 4] for i in range(0, 30, 6)])
        self.assertFalse(any(t == (1210, 0) or links[0] == 2107 for _, links, t in records))
        served = generate('Titanium Alloy', research=profile, **options)
        self.assertEqual(served.rate, 3200)
        self.assertEqual(served.station_flow.hubs[0].warpers, 'box')
        self.check_alloy_delivery(read_slice(served.modules[0].blueprint)[2], box=True)
        # Losing distributor research must NOT lose production or disable the warper tank.
        locked = generate('Titanium Alloy', research=profile.without_technologies(1608), **options)
        self.assertEqual(locked.rate, 3200)
        self.assertEqual(locked.station_flow.hubs[0].warpers, 'belt')
        self.check_alloy_delivery(read_slice(locked.modules[0].blueprint)[2], box=False)
