"""Station-level collider rates and native routing through folded arrays."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
from math import cos, hypot, sin, tau
import re
import unittest

from dsp import generate, lat_layout
from dsp.catalog import MACHINES
from dsp.cli import main, report
from dsp.codec import Building, bounds
from dsp.packing import MAX_HEIGHT
from dsp.planet import latitude
from tests.test_slice_codec import raw, read_slice


OPTIONS = dict(optimize='throughput', station='ils', max_stations=1,
               research='all-no-fog-machines', warpers='auto', proliferator=3, spray_delivery='auto')


def check_routes(test, result, recipe_id, machine_id):
    """Read back saturated, single-ILS arrays with independent belts and no seed.

    Shared with Plasma Refining: both products must return through their own
    filtered discharge chains, including after a 180-degree turn.
    """
    module, = result.modules
    stage = module.stage
    header, _, records = read_slice(module.blueprint)
    projected = module.fold_center is not None
    # Decode both poses and the signed cargo phase words; these differ for
    # contacts on later, reversed passes of a bank.
    bs = []
    for pose, links, params in records:
        _, _, x, y, z, x2, y2, z2, yaw, yaw2 = pose
        item, model, out, src, to_slot, from_slot, _, _, out_step, in_step, recipe, filter_id = links
        bs.append(Building(item, model, x, y, z, yaw, x2, y2, z2, yaw2, recipe, filter_id,
                           out, src, to_slot, from_slot, output_offset=out_step, input_offset=in_step,
                           params=params))
    test.assertEqual(Counter(b.item for b in bs), result.counts)
    test.assertEqual((module.repeat, result.stations, module.design), (1, 1, 'array'))
    test.assertFalse(module.row.ports)
    test.assertEqual(stage.recipe.id, recipe_id)
    hub, = [i for i, b in enumerate(bs) if b.item == 2104]
    settings = bs[hub].params
    test.assertIn((1210, 2, 2, 500), [settings[i:i + 4] for i in range(0, 30, 6)])
    test.assertEqual(settings[328], 4)
    machines = {i for i, b in enumerate(bs) if b.item == machine_id}
    test.assertEqual(len(machines), module.count)
    test.assertEqual(stage.cycles, module.row.capacity)
    per_machine = stage.cycles / len(machines)
    speed = stage.spray.speed_factor if stage.spray else 1
    test.assertLessEqual(per_machine, MACHINES[machine_id].speed * 60 * speed / stage.recipe.seconds)
    for i in machines:
        test.assertEqual((bs[i].recipe, bs[i].params), (recipe_id, (int(speed > 1),)))

    belts = {i for i, b in enumerate(bs) if b.item == 2003}
    cells = {(bs[i].x, bs[i].y, bs[i].z): i for i in belts}
    test.assertEqual(len(cells), len(belts))
    coated, supply = {}, set()
    poles = [p for p in bs if p.item == 2201]
    sockets, contacts = defaultdict(set), defaultdict(list)
    for b in bs:
        if b.item not in (2003, 2201, 2101):
            test.assertTrue(any(max(hypot(b.x - p.x, b.y - p.y), hypot(b.x2 - p.x, b.y2 - p.y)) <= 8.34
                                for p in poles), b)
        if b.item == 2313:
            test.assertIn(b.yaw, (90, 270))
            coated[cells[b.x, b.y, 0]] = cells[b.x - (1 if b.yaw == 90 else -1), b.y, 1]
        if b.item != 2014:
            continue
        inbound = b.input in belts
        unit, node = (b.output, b.input) if inbound else (b.input, b.output)
        test.assertIn(node, belts)
        if unit not in machines:
            test.assertEqual((bs[unit].item, b.filter_id, bs[node].params), (2101, 1143, (1143, 0)))
            continue
        slot = b.output_to_slot if inbound else b.input_from_slot
        test.assertNotIn(slot, sockets[unit])
        sockets[unit].add(slot)
        contacts[node].append((unit, inbound, b.filter_id))
        test.assertEqual(b.params, (round(abs(b.y - b.y2)),))
        test.assertIn(bs[node].yaw, (90, 270))  # a socket must never tap a corner
        if machine_id == 2310:
            # The collider's two long faces both put the sockets west of
            # centre at yaw 0. Rotating the bank also reverses that offset.
            machine = bs[unit]
            test.assertIn(machine.yaw, (0, 180))
            test.assertIn(slot, (0, 1, 2, 6, 7, 8))
            sign = 1 if machine.yaw == 0 else -1
            x_m, y_m = (-1 - slot, 2.3) if slot < 3 else (slot - 9, -2.3)
            sx, sy = (b.x2, b.y2) if inbound else (b.x, b.y)
            # In a tall stamp recover the socket in the machine's local
            # tangent frame; the off-equator wire delta itself is NOT rigid.
            angle = tau / 1000
            x, y = sx - machine.x, sy - machine.y
            pivot = b.x if inbound else b.x2
            phase = pivot - bs[node].x
            if projected:
                root = module.fold_center.row - header[2]
                phi, theta = (root + machine.y) * angle, (root + sy) * angle
                east = sin(x * angle) * cos(theta)
                north = sin(theta) * cos(phi) - cos(theta) * cos(x * angle) * sin(phi)
                x, y = east / angle, north / angle
                phase *= cos((root + bs[node].y) * angle)
            test.assertAlmostEqual(x * 1.257894, sign * x_m, delta=.001)
            test.assertAlmostEqual(y * 1.257894, sign * y_m, delta=.001)
            advance = phase * (20 if bs[node].yaw == 90 else -20)
            test.assertEqual(b.input_offset if inbound else b.output_offset, round(advance))

    previous = Counter(bs[i].output for i in belts if bs[i].output in belts)
    test.assertTrue(all(n == 1 for n in previous.values()))
    seen, ports, access = set(), {}, defaultdict(list)
    for first in belts - previous.keys():
        path = []
        i = first
        while i in belts:
            test.assertNotIn(i, seen)
            seen.add(i)
            path.append(i)
            j = bs[i].output
            if j in belts:
                test.assertLess(hypot(bs[i].x - bs[j].x, bs[i].y - bs[j].y), 1.1)
            i = j
        if bs[first].params == (1143, 0):
            test.assertEqual(i, -1)
            supply.update(path)
            continue
        inbound = bs[first].input == hub
        test.assertEqual(i, -1 if inbound else hub)
        edge = bs[first if inbound else path[-1]]
        port = edge.input_from_slot if inbound else edge.output_to_slot
        item = edge.params[0]
        test.assertNotIn(port, ports)
        ports[port] = item
        mode, slot = settings[192 + 4 * port:194 + 4 * port]
        test.assertEqual(mode, 1 if inbound else 2)
        if inbound:
            test.assertEqual(settings[(slot - 1) * 6], item)
        quantity = (stage.inputs if inbound else stage.outputs)[item]
        taps = [k for k, node in enumerate(path) if node in coated]
        test.assertEqual(len(taps), int(stage.spray is not None))
        load = 0
        for k, node in enumerate(path):
            for machine, demand, item_filter in contacts[node]:
                test.assertEqual((demand, item_filter), (inbound, 0 if inbound else item))
                if taps:
                    test.assertTrue(k > taps[0] if demand else k < taps[0])
                access[machine].append(item)
                load += quantity * per_machine
        test.assertEqual(load, quantity * stage.cycles / module.array_lines)
        test.assertLessEqual(load, 7200)  # actual belt, not aggregate station capacity
    test.assertEqual(seen, belts)
    test.assertEqual(set(access), machines)
    materials = stage.inputs.keys() | stage.outputs.keys()
    for ingredients in access.values():
        test.assertCountEqual(ingredients, materials)
    test.assertEqual(Counter(ports.values()), dict.fromkeys(materials, module.array_lines))
    test.assertEqual(set(ports), set(range(12)))
    test.assertLessEqual(set(coated.values()), supply)
    if stage.spray:
        test.assertEqual(len(coated), 12)
        test.assertEqual(stage.spray.delivery, 'box')
        requester, = [b for b in bs if b.item == 2107]
        test.assertEqual((requester.filter_id, requester.params[1], bs[requester.input].item), (1143, 2, 2101))
        test.assertTrue(any(b.item == 2014 and b.input == requester.input and b.output in supply for b in bs))
    return bs


class ColliderArrayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plain = generate('Antimatter', **OPTIONS)
        cls.square = generate('Antimatter', **OPTIONS, compact=True)
        cls.dense = generate('Antimatter', **OPTIONS, compact='dense')

    def test_full_rate_one_ils_two_products_and_both_fold_goals(self):
        for r in (self.plain, self.square, self.dense):
            module, = r.modules
            self.assertEqual((r.rate, r.spray_rate, module.row.capacity), (10560, 528, 5280))
            self.assertEqual(r.plan.imports, {1208: 10560, 1143: 528})
            self.assertEqual(r.plan.surplus, {1120: 10560})
            self.assertEqual((module.array_lines, module.count, r.counts[2310]), (4, 88, 88))
            self.assertEqual((r.station_flow.product_ports, r.station_flow.returned), (4, 10560))
            self.assertEqual((r.plan, r.power_kw), (self.plain.plan, self.plain.power_kw))
            check_routes(self, r, 74, 2310)
        for r in (self.square, self.dense):
            comparison, = r.compaction
            self.assertTrue(comparison.changed)
            self.assertGreater(comparison.tested, 0)
            self.assertLess(comparison.after.empty, comparison.before.empty)
            self.assertLess(comparison.after.area, comparison.before.area)
            self.assertEqual((comparison.after.width, comparison.after.height), bounds(r.modules[0].row.buildings)[2:])
        balanced, dense = self.square.compaction[0].after, self.dense.compaction[0].after
        self.assertEqual((balanced.width, balanced.height, balanced.empty, self.square.buildings),
                         (93, 104, 2926, 3648))
        self.assertEqual((dense.width, dense.height, dense.empty, self.dense.buildings), (211, 37, 1652, 3069))
        self.assertLess(dense.empty, balanced.empty)
        self.assertGreater(self.square.modules[0].row.height, MAX_HEIGHT)
        self.assertLessEqual(self.dense.modules[0].row.height, MAX_HEIGHT)

    def test_exact_cli_and_ordinary_row_fallback(self):
        args = ('Antimatter --optimize throughput --station ils --max-stations 1 --research '
                'all-no-fog-machines --compact --warpers auto --proliferator 3 --spray-delivery auto')
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args.split()), 0)
        self.assertEqual(out.getvalue().strip(), self.square.modules[0].blueprint)
        self.assertIn('Antimatter returned to stations: 10560/min', err.getvalue())
        self.assertIn('Compact pass (balanced): 1/1 module designs folded', err.getvalue())
        self.assertIn('equator (row 0)', err.getvalue())
        self.assertNotIn('near the equator', err.getvalue())
        self.assertIn('Offline geometry checks only.', err.getvalue())
        self.assertNotIn('Tall collider fold', report(self.dense))
        row = generate('Antimatter', **OPTIONS, search='rows', compact=True)
        self.assertEqual((row.rate, row.modules[0].count, row.compaction[0].tested), (4800, 40, 0))
        self.assertEqual(bounds(row.modules[0].row.buildings)[2:], (456, 15))

    def test_tall_fold_is_fitted_once_and_combined_only_as_a_single_stamp(self):
        targeted = generate('Antimatter', **OPTIONS, latitude=0, compact=True)
        for r in (self.square, targeted):
            module, = r.modules
            self.assertEqual(module.fold_center, latitude(0))
            self.assertIsNotNone(module.original_row)
            self.assertEqual(module.row, lat_layout.fit_centered(module.original_row, latitude(0)))
            self.assertEqual(raw(module.blueprint), raw(r.combined_blueprint()))
        self.assertEqual(targeted.rate, self.plain.rate)
        # Only one already-validated tall station stamp can pass unchanged.
        # Multi-stamp packing must not inherit the special height allowance.
        self.assertEqual(MAX_HEIGHT, 84)
        repeated = generate('Antimatter', **(OPTIONS | dict(max_stations=2)), compact=True)
        twin, = repeated.modules
        self.assertEqual((twin.repeat, repeated.rate, twin.fold_center), (2, 21120, latitude(0)))
        self.assertEqual(raw(twin.blueprint), raw(self.square.modules[0].blueprint))
        with self.assertRaisesRegex(ValueError, 'use separate blueprints'):
            repeated.combined_blueprint()

    def test_combined_tall_external_hookup_uses_actual_signed_cursor(self):
        r = generate('Antimatter', **(OPTIONS | dict(spray_delivery='belt')), latitude=-3.6, compact=True)
        m, = r.modules
        self.assertEqual(m.fold_center, latitude(-3.6))
        self.assertEqual(m.row, lat_layout.fit_centered(m.original_row, r.latitude))
        text = report(r, combined=True)
        self.assertIn('exactly on row -10', text)
        self.assertNotIn('equator (row 0)', text)
        x, y = map(int, re.search(r'spray belt input \((\d+),(\d+)\)', text).groups())
        header, areas, records = read_slice(r.combined_blueprint())
        self.assertEqual(areas[0][3], 200)
        self.assertGreater(header[5], MAX_HEIGHT)
        self.assertTrue(any(pose[2:5] == (x, y, 0) and links[0] == 2003 and params == (1143, 0)
                            for pose, links, params in records))
        self.assertEqual(raw(m.blueprint), raw(r.combined_blueprint()))

    def test_deuterium_and_strange_matter_directed_paths(self):
        for item, rid, rate, count, arms, imports in (
            (1121, 40, 21600, 90, 6, {1120: 43200, 1143: 1080}),
            (1127, 104, 990, 66, 3, {1206: 1980, 1101: 1980, 1121: 9900, 1143: Fraction(495, 2)}),
        ):
            with self.subTest(item=item):
                original = generate(item, **OPTIONS, recipes={item: rid}, spray_mode='auto')
                result = generate(item, **OPTIONS, recipes={item: rid}, spray_mode='auto', compact=True)
                module, = result.modules
                self.assertEqual((result.rate, module.count, module.array_lines), (rate, count, arms))
                self.assertEqual(result.plan, original.plan)
                self.assertTrue(result.compaction[0].changed)
                self.assertEqual(result.plan.imports, imports)
                self.assertEqual(result.plan.surplus, {})
                check_routes(self, original, rid, 2310)
                check_routes(self, result, rid, 2310)

    def test_array_still_requires_a_real_latitude_fit(self):
        # At 60 degrees the available height cannot host the equatorial fan.
        r = generate('Antimatter', **OPTIONS, latitude=60)
        m, = r.modules
        self.assertEqual((m.segments, m.design), (100, 'array'))
        self.assertLess(r.rate, self.plain.rate)
        self.assertEqual(m.row, lat_layout.fit_centered(m.original_row, r.latitude))
        self.assertEqual(r.plan.surplus, {1120: r.rate})
        # Same native 200 segments, different cursor. At +6° the taller
        # layout is ineligible but the two-pass design preserves full rate.
        offset = generate('Antimatter', **OPTIONS, latitude=6, compact=True)
        self.assertEqual(offset.rate, self.square.rate)
        self.assertEqual(bounds(offset.modules[0].row.buildings)[2:], (120, 73))
        self.assertIsNone(offset.modules[0].fold_center)
        self.assertNotIn('equator (row 0)', report(offset))

    def test_slow_sorters_and_coating_scope_are_real_limits(self):
        # With Mk.I sorters, the three-grid arm can only handle 30 unstacked
        # items/min. A four-high input can claim that arm; the second output
        # then binds at 45/min. Stacking doesn't speed an ordinary unload.
        for level, expected in ((0, 2640), (3, 3960)):
            r = generate('Antimatter', **(OPTIONS | dict(proliferator=0)), station_stacking=level, use=[2011])
            self.assertEqual(r.rate, expected)
        for target, rate, coats in (('inputs', 10560, 4), ('outputs', 5280, 8)):
            r = generate('Antimatter', **OPTIONS, spray_target=target)
            self.assertEqual((r.rate, r.counts[2313], r.spray_rate), (rate, coats, 176))
        # ILS spray itself needs one of the twelve ports, unlike a box.
        forced = generate('Antimatter', **(OPTIONS | dict(spray_delivery='ils')))
        self.assertEqual((forced.rate, forced.modules[0].array_lines), (7920, 3))
        self.assertEqual(forced.station_flow.hubs[0].warpers, 'ils')
        self.assertEqual(forced.counts[2107], 0)

    def test_unsprayed_alternate_target_and_construction_limits(self):
        hydrogen = generate('Hydrogen', **(OPTIONS | dict(proliferator=0)), recipes={1120: 74}, compact=True)
        self.assertEqual((hydrogen.rate, hydrogen.plan.surplus), (5280, {1122: 5280}))
        self.assertEqual(hydrogen.plan.imports, {1208: 5280})
        self.assertTrue(hydrogen.compaction[0].changed)
        check_routes(self, hydrogen, 74, 2310)
        for caps in ({'budget': self.plain.buildings}, {'mass_construction': 4}, {'mass_construction': 3}):
            normal = generate('Antimatter', **OPTIONS, **caps)
            folded = generate('Antimatter', **OPTIONS, **caps, compact=True)
            self.assertEqual(normal.rate, folded.rate)
            self.assertLessEqual(folded.buildings, caps.get('budget', folded.research.limit))
            if caps.get('mass_construction') == 4:
                self.assertEqual(folded.rate, self.square.rate)
                self.assertLessEqual(folded.modules[0].row.height, MAX_HEIGHT)
                self.assertIsNone(folded.modules[0].fold_center)
                self.assertEqual((folded.buildings, bounds(folded.modules[0].row.buildings)[2:]), (3300, (120, 73)))
        with self.assertRaisesRegex(ValueError, 'speedup only'):
            generate('Antimatter', **OPTIONS, spray_mode='extra')
