from collections import Counter
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import unittest

from dsp import RESEARCH, layout, spatial, warpers
from dsp.catalog import MACHINES, RECIPES
from dsp.codec import Building, bounds
from dsp.packing import pack, packed_ports
from dsp.proliferation import Spray
from dsp.stations import station_params


ALL = RESEARCH['all']
BELT = MACHINES[2003]
SORTER = MACHINES[2014]


def stamp(recipe_id=50, station='ils', spray=None):
    return layout.row(RECIPES[recipe_id], MACHINES[2305], BELT, SORTER, station, 2,
                      spray=spray, upgrades=ALL.upgrades)


def fit(row, policy):
    return warpers.fit(row, policy, BELT, SORTER, ALL)


class WarperTests(unittest.TestCase):
    def test_auto_fills_one_slot_without_links_or_mutation(self):
        row = stamp()
        saved = deepcopy(row)
        result = fit(row, 'auto')
        self.assertEqual(row, saved)
        self.assertEqual(fit(row, 'ils'), result)
        self.assertEqual(result.counts, row.counts)
        self.assertEqual(result.buildings[1:], row.buildings[1:])
        old = row.buildings[0].params
        self.assertEqual(result.buildings[0].params, old[:18] + (1210, 2, 2, 2000) + old[22:])
        self.assertEqual(fit(result, 'auto'), result)
        self.assertEqual(fit(row, 'none'), row)
        self.assertEqual(fit(stamp(station='pls'), 'auto'), stamp(station='pls'))

    def test_existing_warper_production_keeps_its_supply_settings(self):
        for recipe in (78, 79):
            original = stamp(recipe)
            self.assertIn(1210, original.buildings[0].params[:30:6])
            self.assertEqual(fit(original, 'auto'), original)
            self.assertEqual(fit(original, 'ils'), original)

    def test_full_storage_uses_dedicated_inlet_without_a_regular_slot(self):
        row = stamp(10)  # Four ingredients plus one output
        with self.assertRaisesRegex(ValueError, 'storage slot'):
            fit(row, 'ils')
        result = fit(row, 'auto')
        self.assertEqual(fit(row, 'belt'), result)
        self.assertEqual((result.width, result.height, result.capacity),
                         (row.width, row.height, row.capacity))
        old, new = row.buildings[0].params, result.buildings[0].params
        self.assertEqual(old[:30], new[:30])
        self.assertNotIn(1210, new[:30:6])
        first, middle, last = result.buildings[len(row.buildings):]
        self.assertEqual((first.params, first.input), ((1210, 0), -1))
        self.assertIs(result.buildings[first.output], middle)
        self.assertIs(result.buildings[middle.output], last)
        self.assertEqual(last.output, 0)
        idx = 192 + 4 * last.output_to_slot
        self.assertEqual(old[idx:idx + 4], (0, 0, 0, 0))
        self.assertEqual(new, old[:idx] + (2,) + old[idx + 1:])
        self.assertEqual(result.counts, Counter(b.item for b in result.buildings))

    def test_auto_covers_production_and_separate_spray_stations(self):
        row = stamp(10, spray=Spray(3, 'speed', 'ils', True))
        result = fit(row, 'auto')
        primary, spray = [b for b in result.buildings if b.item == 2104]
        self.assertNotIn(1210, primary.params[:30:6])
        self.assertEqual(spray.params[:12:6], (1143, 1210))
        self.assertEqual(len(result.ports), 1)
        self.assertEqual(len(fit(row, 'belt').ports), 2)
        self.assertEqual(fit(row, 'box').counts[2107], 2)
        mixed = fit(stamp(50, 'pls', Spray(3, 'speed', 'ils')), 'auto')
        pls, ils = [b for b in mixed.buildings if b.item in (2103, 2104)]
        self.assertNotIn(1210, pls.params[:30:6])
        self.assertIn(1210, ils.params[:30:6])

    def test_reserved_ports_and_manual_approaches(self):
        # Independent socket order at yaw 0, 4th cell from the hub.
        offsets = ((1, 4), (0, 4), (-1, 4), (-4, 1), (-4, 0), (-4, -1),
                   (-1, -4), (0, -4), (1, -4), (4, -1), (4, 0), (4, 1))
        for port, (dx, dy) in enumerate(offsets):
            hub = Building(2104, 50, 15, 15, params=station_params('ils', [], [], {}))
            bs = [hub]
            feed = warpers.plan(BELT, SORTER, port=port, hub=(15, 15), kind='belt')
            feed.append_to(bs)
            entry = bs[1]
            self.assertEqual((entry.x, entry.y), (15 + dx, 15 + dy))
            self.assertEqual((bs[-1].output, bs[-1].output_to_slot), (0, port))
            self.assertEqual(feed.counts, {BELT.id: 3})
            side = ('north', 'west', 'south', 'east')[port // 3]
            self.assertEqual(feed.ports(0, 0), (warpers.warper_port(entry.x, entry.y, entry.yaw),))
            self.assertIn('from ' + side, feed.ports(0, 0)[0])
            with self.assertRaisesRegex(ValueError, 'free socket'):
                feed.append_to(bs)

    def test_box_filter_mount_sorter_and_power_on_each_face(self):
        for port, socket in ((1, 7), (4, 4), (7, 1), (10, 10)):
            hub = Building(2104, 50, 0, 0, params=station_params('ils', [], [], {}))
            bs = [hub]
            feed = warpers.plan(BELT, SORTER, port=port, kind='box')
            feed.append_to(bs)
            depot, distributor, arm = bs[-3:]
            self.assertEqual(depot.params[10:40], (1210,) * 30)
            self.assertEqual(distributor.filter_id, 1210)
            self.assertEqual(distributor.params[:2], (0, 2))
            self.assertIs(bs[distributor.input], depot)
            self.assertIs(bs[arm.input], depot)
            self.assertEqual((arm.input_from_slot, arm.output_to_slot, arm.filter_id), (socket, -1, 1210))
            self.assertIs(bs[arm.output], bs[1])
            self.assertEqual(arm.params, (1,))
            self.assertEqual(feed.ports(0, 0), ())
        fitted = fit(stamp(39), 'box')
        self.assertEqual(fitted.counts[2107], 2)
        for dist in (b for b in fitted.buildings if b.item == 2107):
            self.assertTrue(any((b.x - dist.x) ** 2 + (b.y - dist.y) ** 2 <= 64
                                for b in fitted.buildings if b.item == 2201))
        with self.assertRaisesRegex(ValueError, 'Distributor'):
            warpers.fit(stamp(), 'box', BELT, SORTER, replace(ALL, recipes=ALL.recipes - {122}))

    def test_exhausted_hub_fails_instead_of_overwriting_a_port(self):
        row = stamp(10)
        hub = row.buildings[0]
        hub.params = station_params('ils', [1001, 1002, 1003, 1004], [1101], dict.fromkeys(range(12), 0))
        for mode in ('auto', 'belt', 'box'):
            with self.assertRaisesRegex(ValueError, 'no clear ILS port'):
                fit(row, mode)
        with self.assertRaises(ValueError):
            fit(row, 'invalid')

    def test_manual_service_coordinates_survive_repeated_packing(self):
        tile = fit(stamp(10, spray=Spray(2, 'extra', 'belt', True)), 'belt')
        modules = [SimpleNamespace(row=tile, repeat=2)]
        placed = pack(modules, None)
        x0, y0, _, _ = bounds(placed)
        ports = packed_ports(modules, None)
        self.assertEqual(len(ports), 4)
        self.assertEqual(sum('[1142]' in p for p in ports), 2)
        manual = [b for b in placed if b.item == BELT.id and b.params == (1210, 0)]
        self.assertEqual(len(manual), 2)
        for b in manual:
            self.assertIn(warpers.warper_port(b.x - x0, b.y - y0, b.yaw), ports)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            pack(modules, len(placed) - 1)

    def test_shortcuts_match_actual_placements(self):
        for rid in (10, 39, 50, 75, 97, 106):
            recipe = RECIPES[rid]
            items = set(recipe.inputs) | set(recipe.outputs)
            machine = MACHINES[2901 if rid == 75 else 2305]
            for spray in (None, Spray(3, 'speed', 'ils'), Spray(1, 'speed', 'box', True)):
                args = recipe, machine, BELT, SORTER, 'ils', 2
                rows = [layout.row(*args, spray=spray)]
                for i in range(len(spatial.candidates(*args, spray=spray))):
                    rows.append(spatial.row(*args, i, spray=spray))
                for r in rows:
                    self.assertIsNone(warpers.regular_belts(r, 'box', items, spray, 'ils'))
                    for policy in ('auto', 'belt'):
                        result = fit(r, policy)
                        price = warpers.regular_belts(r, policy, items, spray, 'ils')
                        if price is not None:
                            self.assertEqual((r.width, r.height), (result.width, result.height))
                            self.assertEqual(len(result.buildings) - len(r.buildings), price)
                        if not warpers.needs_fit(r, policy, items, spray):
                            self.assertEqual(result.counts, r.counts)
