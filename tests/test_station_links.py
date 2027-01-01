"""Verify the station and manual sides of routed factories in the native wire."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, generate
from dsp.cli import main, report
from tests.test_intermediates import WARPER, WireChecks
from tests.test_slice_codec import read_slice


class StationLinkTests(WireChecks, unittest.TestCase):
    def check_hubs(self, r, records):
        """Every configured port must have exactly one real belt and vice versa."""
        hubs = {p[0]: settings for p, l, settings in records if l[0] in (2103, 2104)}
        self.assertEqual(len(hubs), r.stations)
        self.assertEqual(r.station_flow.returned, r.rate)
        expected = set()
        for index, params in hubs.items():
            self.assertEqual(params[328], r.research.upgrades.station_stack)
            for slot in range(12):
                if params[192 + 4 * slot]:
                    expected.add((index, slot))
        feeds, returns = Counter(), Counter()
        for _, links, signal in records:
            if links[0] not in (2001, 2002, 2003):
                continue
            dst, src, outlet, inlet = links[2:6]
            if src in hubs:
                expected.remove((src, inlet))
                params = hubs[src]
                self.assertEqual(params[192 + 4 * inlet], 1)
                slot = params[193 + 4 * inlet] - 1
                self.assertGreaterEqual(slot, 0)
                self.assertEqual(params[6 * slot:6 * slot + 2], (signal[0], 2))
                feeds[signal[0]] += 1
            if dst in hubs:
                expected.remove((dst, outlet))
                self.assertEqual(hubs[dst][192 + 4 * outlet], 2)
                if signal:  # a separate tank feed is labeled at its far end
                    returns[signal[0]] += 1
        self.assertFalse(expected)
        return feeds, returns

    def test_one_station_handles_only_external_cargo_and_services(self):
        for kind in ('ils', 'pls'):
            with self.subTest(kind=kind):
                opts = dict(inputs='raw', station=kind, proliferator=3, warpers='auto', station_stacking=1)
                old = generate(1301, 120, intermediates='native', **opts)
                self.assertEqual(old.stations, 3)
                with self.assertRaisesRegex(ValueError, 'station'):
                    generate(1301, 120, intermediates='native', max_stations=1, **opts)
                r = generate(1301, 120, max_stations=1, **opts)
                self.assertEqual((r.plan, r.spray_rate, r.stations), (old.plan, Fraction(158, 25), 1))
                hub, = r.station_flow.hubs
                self.assertEqual((hub.kind, hub.warpers), (kind, 'ils' if kind == 'ils' else 'none'))
                self.assertEqual({i for i, _ in hub.storage} - {1210}, {1001, 1002, 1143, 1301})
                boxes, flows, records = self.wire(r)
                self.assertEqual(flows, {1101: {(1, 50, 1)}, 1104: {(3, 50, 1)}})
                self.assertFalse(boxes)
                self.assertEqual(self.check_hubs(r, records), ({1001: 1, 1002: 1, 1143: 3}, {1301: 1}))
                self.assertIn('2 item types by belt', report(r))

    def test_direct_sorters_remain_available_but_do_not_count_as_belts(self):
        direct = generate(1301, 120, inputs='raw', max_stations=1)
        self.assertEqual(direct.modules[0].design, 'shared')
        self.assertIn('2 by direct sorter', report(direct))
        belted = generate(1301, 120, inputs='raw', max_stations=1, intermediates='belt')
        self.assertEqual(belted.modules[0].design, 'belt')
        _, flows, records = self.wire(belted)
        self.assertEqual(flows, {1101: {(1, 50, 0)}, 1104: {(3, 50, 0)}})
        self.check_hubs(belted, records)

    def test_exposed_cargo_and_spray_are_relabelled_at_the_real_open_ends(self):
        r = generate(1301, 120, station='none', inputs='raw', proliferator=3, self_spray=True,
                     intermediates='belt')
        boxes, flows, records = self.wire(r)
        self.assertFalse(r.stations or boxes)
        self.assertEqual(flows, {1101: {(1, 50, 1)}, 1104: {(3, 50, 1)}})
        north = max(p[3] for p, _, _ in records)
        ends = [(p, l, s) for p, l, s in records if p[3] == north and s and l[0] == 2003]
        self.assertCountEqual([s[0] for _, _, s in ends], [1001, 1002, 1301, 1143, 1143, 1143])
        targets = {l[2] for _, l, _ in records}
        for p, l, s in ends:
            self.assertEqual(p[0] in targets, s[0] == 1301)
            self.assertEqual(l[2] == -1, s[0] == 1301)
        text = report(r, combined=True)
        self.assertEqual(text.count('north input ('), 2)
        self.assertEqual(text.count('north output ('), 1)
        self.assertEqual(text.count('spray belt input ('), 3)

    def test_bot_handoffs_do_not_replace_external_station_or_manual_belts(self):
        for kind in ('ils', 'pls', 'none'):
            with self.subTest(kind=kind):
                r = generate(1301, 120, station=kind, inputs='raw', proliferator=3,
                             intermediates='box', icarus_delivery=False)
                boxes, flows, records = self.wire(r)
                self.assertEqual(boxes, {(i, d): 1 for i in (1101, 1104) for d in (1, 2)})
                self.assertFalse(flows)
                if kind == 'none':
                    self.assertFalse(r.stations)
                    self.assertIn('north output', report(r))
                else:
                    self.assertEqual([h.kind for h in r.station_flow.hubs], [kind])
                    self.assertEqual(self.check_hubs(r, records), ({1001: 1, 1002: 1, 1143: 3}, {1301: 1}))
        with self.assertRaisesRegex(ValueError, 'Distributor'):
            generate(1301, 12, inputs='raw', research='early', station='none', intermediates='box')

    def test_processor_fanout_storage_and_tank_competition(self):
        opts = dict(inputs='raw', proliferator=3, warpers='auto', max_stations=1, intermediates='belt')
        r = generate(1303, 30, station='ils', **opts)
        boxes, flows, records = self.wire(r)
        self.assertEqual(flows[1104], {(3, 50, 1), (3, 53, 1)})
        self.assertFalse(boxes)
        hub, = r.station_flow.hubs
        self.assertEqual((hub.free_storage, hub.warpers), (0, 'belt'))
        self.assertEqual(report(r, combined=True).count('warper belt input ('), 1)
        self.assertEqual(self.check_hubs(r, records), ({1001: 1, 1002: 1, 1003: 1, 1143: 6}, {1303: 1}))
        automated = generate(1303, station='ils', optimize='throughput', supply={1001: 30},
                             search_budget=1, **opts)
        self.assertEqual(automated.station_flow.hubs[0].warpers, 'box')
        self.assertEqual(self.wire(automated)[0], {(1210, 2): 1})
        pls = generate(1303, 30, station='pls', **opts)
        self.assertEqual((pls.counts[2104], pls.counts[2103], pls.policy.delivery), (0, 1, 'box'))
        with self.assertRaisesRegex(ValueError, 'station'):
            generate(1303, 30, station='pls', spray_delivery='pls', **opts)
        locked = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {87})
        with self.assertRaisesRegex(ValueError, 'Splitter'):
            generate(1303, 30, inputs='raw', research=locked, intermediates='belt')
        auto = generate(1303, 30, inputs='raw', research=locked)
        self.assertNotIn(2020, auto.counts)
        self.assertIn((1104, 'supply'), {s for h in auto.station_flow.hubs for s in h.storage})

    def test_warper_chain_and_explicit_auxiliary_logistics(self):
        r = generate(1210, **(WARPER | dict(station='ils', max_stations=2, intermediates='belt')))
        boxes, flows, records = self.wire(r)
        self.assertEqual(boxes, {(1143, 2): 8})
        self.assertEqual((r.spray_rate, r.stations), (Fraction(2859, 1250), 2))
        self.assertEqual(flows.keys(), {1112, 1127, 1209, 1303, 1304, 1305, 6005})
        self.assertEqual({c for paths in flows.values() for _, _, c in paths}, {1})
        feeds, returns = self.check_hubs(r, records)
        self.assertEqual(feeds.keys(), r.plan.imports.keys() - {1143})
        self.assertEqual(returns, {1210: 1})
        self.assertTrue(all(h.warpers == 'ils' for h in r.station_flow.hubs))
        aux = generate(1301, 120, inputs=2, station='ils', proliferator=3, spray_delivery='pls',
                       warpers='belt', self_spray=True, intermediates='belt', latitude=0)
        self.assertEqual([(h.kind, h.warpers) for h in aux.station_flow.hubs], [('ils', 'belt'), ('pls', 'none')])
        self.assertEqual(aux.station_flow.hubs[1].storage, ((1143, 'demand'),))
        self.assertEqual(report(aux, combined=True).count('warper belt input ('), 1)
        self.check_hubs(aux, self.wire(aux)[2])

    def test_mixed_inputs_and_surplus_have_real_priority_ports(self):
        r = generate(1126, 60, inputs=2, station='ils', recipes={1126: 29, 1123: 32}, imports=1120,
                     proliferator=3, intermediates='belt')
        boxes, flows, records = self.wire(r)
        self.assertFalse(boxes)
        self.assertEqual(r.plan.imports[1120], 528)
        self.assertEqual(self.check_hubs(r, records)[0][1120], 1)
        self.assertEqual(flows[1123], {(32, 29, 1)})
        self.assertIn((0, 0, 0, 1), [s[:4] for _, l, s in records if l[0] == 2020])
        surplus = generate(1607, 1, inputs=3, station='pls', search='rows', intermediates='belt')
        _, flows, records = self.wire(surplus)
        self.assertTrue(flows[1114])
        self.assertIn((0, 1, 0, 0), [s[:4] for _, l, s in records if l[0] == 2020])
        self.assertEqual(self.check_hubs(surplus, records)[1], {1607: 1, 1114: 1})

    def test_special_terminal_ports_and_inherited_coating(self):
        charged = generate(2207, 12, inputs=2, station='ils', intermediates='belt', proliferator=3,
                           spray_target='outputs', spray_recipes=76, charge_power=108)
        self.assertEqual((charged.spray_rate, charged.modules[0].belt_items), (Fraction(1, 5), (2206,)))
        self.assertEqual(charged.station_flow.capacity, 1800)
        self.assertEqual(self.check_hubs(charged, self.wire(charged)[2])[1], {2207: 1})
        frac = generate(1121, 72, inputs=2, station='pls', recipes={1120: 32}, fractionator_loop='shared',
                        spray_recipes=32, proliferator=3, spray_target='outputs', intermediates='belt')
        self.assertEqual((frac.spray_rate, frac.modules[0].belt_items), (Fraction(18, 5), (1120,)))
        self.assertEqual(self.check_hubs(frac, self.wire(frac)[2])[1], {1121: 1, 1123: 1})
        self.assertIn('expected averages', report(frac))

    def test_repeats_equipment_caps_budget_and_supply_limits(self):
        opts = dict(inputs=2, station='ils', proliferator=3, intermediates='belt',
                    caps=['belt2', 'sorter2', 'arc smelter'])
        r = generate(1103, 720, **opts)
        module, = r.modules
        self.assertEqual(r.stations, module.repeat)
        self.assertGreater(module.repeat, 1)
        self.assertLessEqual(module.stage.cycles * 3 / module.repeat, 720)
        self.assertFalse(r.counts.keys() & {2013, 2014, 2003, 2315, 2319})
        self.assertEqual(self.check_hubs(r, self.wire(r)[2])[1], {1103: r.stations})
        with self.assertRaisesRegex(ValueError, 'cannot route'):
            generate(1103, 720, max_stations=1, **opts)
        r = generate(1301, inputs='raw', optimize='throughput', max_stations=1, budget=800,
                     supply={1001: 200}, proliferator=3, warpers='auto', intermediates='belt')
        self.assertEqual((r.rate, r.station_flow.returned), (Fraction(625, 2), Fraction(625, 2)))
        self.assertLessEqual(r.buildings, 800)
        self.assertEqual(r.auto_feeds.reused, 1)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            generate(1301, 120, inputs=2, station='pls', spray_delivery='pls', proliferator=3,
                     intermediates='belt', mass_construction=1)

    def test_cli_alias_emits_one_routed_blueprint(self):
        for kind in ('ils', 'pls', 'none'):
            with self.subTest(kind=kind):
                out, err = StringIO(), StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(main(['Circuit Board', '--station', kind, '--inputs', 'raw', '--combine',
                                           '--proliferator', '3', '--intermediaries', 'belt']), 0)
                text, = out.getvalue().splitlines()
                read_slice(text)
                self.assertIn('Intermediate transport (belt): 2 item types by belt', err.getvalue())
                self.assertNotIn('BLUEPRINT:', err.getvalue())
