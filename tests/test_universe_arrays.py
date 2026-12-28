"""Trace Universe Matrix production from the serialized two-hub belt graph."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from io import StringIO
from math import hypot
import unittest
from unittest.mock import patch

from dsp import generate, lat_layout, universe
from dsp.catalog import MACHINES, RECIPES
from dsp.cli import main
from dsp.planet import latitude
from dsp.proliferation import Spray
from tests.test_slice_codec import read_slice


OPTIONS = dict(optimize='throughput', station='ils', max_stations=2, research='all-no-fog-machines',
               warpers='auto', proliferator=3, spray_mode='auto', spray_delivery='auto')
INPUTS = {6001, 6002, 6003, 6004, 6005, 1122}


class UniverseArrayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dense = generate(6006, **OPTIONS, compact='dense')

    def test_exact_cli_and_saturated_collector(self):
        args = ['Universe Matrix', '--optimize', 'throughput', '--station', 'ils', '--max-stations', '2',
                '--research', 'all-no-fog-machines', '--dense', '--warpers', 'auto',
                '--proliferator', '3', '--spray-mode', 'auto', '--spray-delivery', 'auto']
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        text, = out.getvalue().splitlines()
        result = self.dense
        module, = result.modules
        self.assertEqual(text, module.blueprint)
        self.assertIn('Universe Matrix returned to stations: 21600/min', err.getvalue())
        self.assertIn('3 Universe Matrix banks sharing two production stations', err.getvalue())
        self.assertNotIn('belt input (', err.getvalue())
        self.assertEqual((module.design, module.repeat, module.array_lines), ('array', 1, 3))
        self.assertEqual((module.stage.spray.mode, module.stage.spray.delivery), ('speed', 'ils'))
        self.assertFalse(module.row.ports)
        self.assertEqual((result.stations, result.auto_feeds.reused, result.auto_feeds.total), (2, 1, 1))
        self.assertEqual((result.rate, result.buildings), (21_600, 14_705))
        self.assertEqual(result.plan.imports, dict.fromkeys(INPUTS, 21_600) | {1143: 2520})
        self.assertEqual(result.power_kw, 2700 * 1200 + 1260 * 144 + 21 * 360 + 2 * 60)
        flow = result.station_flow
        self.assertEqual((flow.product_ports, flow.capacity, flow.returned), (3, 21_600, 21_600))
        self.assertEqual(module.lab_layers, (15,) * 180)
        self.check_export(result, text)

    def check_export(self, result, text):
        module, = result.modules
        lab = module.machine.id
        _, _, records = read_slice(text)
        self.assertEqual(Counter(l[0] for _, l, _ in records), result.counts)
        hubs = {p[0]: t for p, l, t in records if l[0] == 2104}
        self.assertEqual(len(hubs), 2)
        for params in hubs.values():
            self.assertEqual(params[328], 4)
            self.assertIn((1210, 2, 2, 500), [params[j:j + 4] for j in range(0, 30, 6)])
        belts = {p[0] for p, l, _ in records if l[0] == 2003}
        cells = {records[i][0][2:5]: i for i in belts}
        self.assertEqual(len(cells), len(belts))
        ground = {(x, y) for x, y, z in cells if z == 0}
        self.assertTrue(ground.isdisjoint((x, y) for x, y, z in cells if z == .5))
        poles = {p[2:4] for p, l, _ in records if l[0] == 2201}
        self.assertEqual(len(poles), result.counts[2201])
        self.assertTrue(ground.isdisjoint(poles))
        towers, contacts, sockets = defaultdict(list), {}, defaultdict(set)
        coated = {}
        for p, links, params in records:
            i, _, x, y, z, x2, y2, z2, yaw, _ = p
            item, _, out, src, to_slot, from_slot = links[:6]
            if item in (lab, 2104, 2014, 2313):
                self.assertTrue(any(max(hypot(x - u, y - v), hypot(x2 - u, y2 - v)) <= 8.34
                                    for u, v in poles))
            if item == lab:
                self.assertEqual((links[10], params, links[4:8]), (75, (1, 1), (14, 15, 15, 14)))
                towers[x, y].append(i)
            if item == 2313:
                self.assertIn(yaw, (90, 270))
                lower = cells[x, y, 0]
                self.assertNotIn(lower, coated)
                coated[lower] = cells[x - 1 if yaw == 90 else x + 1, y, 1]
                self.assertIn(records[coated[lower]][0][8], (0, 180))
            if item != 2014:
                continue
            incoming = src in belts
            base, tap, slot = (out, src, to_slot) if incoming else (src, out, from_slot)
            self.assertIn(tap, belts)
            self.assertEqual((records[base][1][0], records[base][0][4]), (lab, 0))
            self.assertEqual(links[6:8], (0, 1))
            self.assertEqual(from_slot if incoming else to_slot, -1)
            self.assertEqual(links[11], 0 if incoming else 6006)
            self.assertNotIn(slot, sockets[base])
            self.assertIn(slot, (0, 1, 2, 6, 7, 8) if incoming else (4, 10))
            sockets[base].add(slot)
            self.assertEqual(params, (round(hypot(x2 - x, y2 - y)),))
            self.assertEqual((z, z2), (0, 0))
            contact = records[tap][0]
            self.assertEqual(contact[4], 0)
            self.assertIn(contact[8], (90, 270) if incoming else (0, 180))
            self.assertLess(hypot(contact[2] - (x if incoming else x2),
                                  contact[3] - (y if incoming else y2)), .5)
            self.assertNotIn(tap, contacts)
            contacts[tap] = base, incoming

        # Only the base gets sockets. Check each actual link, not just total height.
        body = set()
        heights = {}
        for (x, y), ids in towers.items():
            footprint = {(x + dx, y + dy) for dx in range(-2, 3) for dy in range(-2, 3)}
            self.assertTrue(body.isdisjoint(footprint))
            body.update(footprint)
            ids.sort(key=lambda i: records[i][0][4])
            heights[ids[0]] = len(ids)
            for level, i in enumerate(ids):
                p, l, _ = records[i]
                self.assertEqual((p[4], p[8]), (3 * level, records[ids[0]][0][8]))
                self.assertEqual(l[2:4], (-1, ids[level - 1] if level else -1))
        self.assertTrue(body.isdisjoint(poles))
        self.assertTrue(body.isdisjoint((x, y) for x, y, _ in cells))
        self.assertEqual(tuple(heights.values()), module.lab_layers)
        self.assertEqual(set(heights), set(sockets))
        self.assertEqual(len(contacts), 7 * len(heights))
        # With speedup each layer does eight crafts/min, or 24 for a Self-evolution Lab.
        per_lab = {2901: 8, 2902: 24}[lab]
        rates = {base: height * per_lab for base, height in heights.items()}
        self.check_paths(records, belts, hubs, rates, contacts, coated)

    def check_paths(self, records, belts, hubs, rates, contacts, coated):
        # Each chain is directed and unbranched. Bind cargo by the native
        # one-based storage assignment, not the label or planner's summary.
        predecessors = Counter(records[i][1][2] for i in belts if records[i][1][2] in belts)
        self.assertTrue(all(n == 1 for n in predecessors.values()))
        used, seen, spray = set(), set(), set()
        inputs, returns = set(), set()
        lines, banks = Counter(), defaultdict(list)
        for first in belts - predecessors.keys():
            path = []
            i = first
            while i in belts:
                self.assertNotIn(i, seen)
                seen.add(i)
                path.append(i)
                j = records[i][1][2]
                if j in belts:
                    a, b = records[i][0], records[j][0]
                    self.assertTrue(.8 < hypot(a[2] - b[2], a[3] - b[3]) < 1.1)
                    self.assertLessEqual(abs(a[4] - b[4]), .51)
                i = j
            src = records[first][1][3]
            incoming = src in hubs
            hub = src if incoming else i
            self.assertEqual(i if incoming else src, -1)
            _, edge, signal = records[first if incoming else path[-1]]
            port = edge[5] if incoming else edge[4]
            self.assertNotIn((hub, port), used)
            used.add((hub, port))
            self.assertIn(hub, hubs)
            settings = hubs[hub]
            direction, slot = settings[192 + port * 4:194 + port * 4]
            if incoming:
                self.assertEqual(direction, 1)
                self.assertIn(slot, range(1, 6))
                start = 6 * (slot - 1)
                item, local, remote, limit = settings[start:start + 4]
                self.assertEqual((local, remote, limit), (2, 2, 2000 if item == 1143 else 20_000))
            else:
                self.assertEqual((direction, slot), (2, 0))
                item = 6006
                self.assertIn((6006, 1, 1), [settings[k:k + 3] for k in range(0, 30, 6)])
                self.assertTrue(any(records[j][0][4] == 1 for j in path))
            self.assertEqual(signal, (item, 0))
            lines[item] += 1
            if item == 1143:
                spray.update(path)
                continue
            if incoming:
                inputs.update(records[j][0][2:4] for j in path if records[j][0][4] == 0)
            else:
                returns.update(records[j][0][2:4] for j in path if records[j][0][4] == 1)
            tap, = [k for k, node in enumerate(path) if node in coated]
            bases = set()
            for k, node in enumerate(path):
                if node in contacts:
                    base, inward = contacts[node]
                    self.assertEqual(incoming, inward)
                    self.assertTrue(k > tap if incoming else k < tap)
                    self.assertNotIn(base, bases)
                    bases.add(base)
            # Check each belt's own tower load, not pooled capacity across banks.
            self.assertEqual(sum(rates[i] for i in bases), 7200)
            banks[frozenset(bases)].append(item)
        self.assertEqual(seen, belts)
        self.assertEqual(used, {(i, p) for i, t in hubs.items() for p in range(12) if t[192 + 4 * p]})
        self.assertGreaterEqual(len(returns & inputs), len(rates))  # real overpasses
        self.assertEqual(lines, dict.fromkeys(INPUTS | {6006}, 3) | {1143: 1})
        self.assertEqual(len(coated), 21)
        self.assertLessEqual(set(coated.values()), spray)
        self.assertEqual(len(banks), 3)
        self.assertEqual(set().union(*banks), set(rates))
        for items in banks.values():
            self.assertCountEqual(items, INPUTS | {6006})

    def test_compaction_keeps_hardware_roles_and_tower_profiles(self):
        plain = generate(6006, **OPTIONS)
        for result in (self.dense, generate(6006, **OPTIONS, compact=True)):
            module, = result.modules
            change, = result.compaction
            self.assertTrue(change.changed)
            self.assertLess(change.after.area, change.before.area)
            self.assertEqual((result.rate, result.plan, result.power_kw),
                             (plain.rate, plain.plan, plain.power_kw))
            self.assertEqual(module.lab_layers, plain.modules[0].lab_layers)
            self.assertEqual(result.station_flow, plain.station_flow)
            self.assertFalse(module.row.ports)
            self.assertLessEqual(module.row.width, 480)
            self.assertLessEqual(module.row.height, 84)

    def test_explicit_sources_charge_the_whole_array_once(self):
        manual = generate(6006, **(OPTIONS | dict(spray_delivery='belt', spray_mode='speed')))
        self.assertEqual((manual.rate, manual.spray_rate), (Fraction(108000, 7), 1800))
        self.assertEqual(len(manual.modules[0].row.ports), 1)
        self.assertIn('spray belt input', manual.modules[0].row.ports[0])
        # Two external warper inlets leave space for only two production banks.
        for source, warpers, requesters in [('box', 'belt', [1143]), ('ils', 'box', [1210, 1210])]:
            result = generate(6006, **(OPTIONS | dict(spray_delivery=source, warpers=warpers)))
            module, = result.modules
            self.assertEqual((result.rate, module.array_lines, result.stations), (14400, 2, 2))
            self.assertEqual(module.stage.spray.delivery, source)
            self.assertEqual([h.warpers for h in result.station_flow.hubs], [warpers] * 2)
            self.assertCountEqual((b.filter_id for b in module.row.buildings if b.item == 2107), requesters)
            self.assertEqual(len(module.row.ports), 2 if warpers == 'belt' else 0)

    def test_planetary_supply_and_self_coater(self):
        result = generate(6006, **(OPTIONS | dict(station='pls', warpers='none',
                                                 spray_delivery='pls', self_spray=True)))
        self.assertEqual((result.rate, result.spray_rate), (21_600, Fraction(21_600 * 7, 74)))
        self.assertEqual((result.stations, result.counts[2103], result.counts[2313]), (2, 2, 22))
        self.assertFalse(result.modules[0].row.ports)

    def test_unequal_advanced_stacks_and_resource_limits(self):
        result = generate(6006, **(OPTIONS | dict(research='all', use=2902, max_lab_height=8)))
        module, = result.modules
        self.assertEqual((result.rate, result.counts[2902]), (21600, 900))
        self.assertEqual(set(module.lab_layers), {7, 8})
        self.assertEqual(sum(module.lab_layers), 900)
        self.check_export(result, module.blueprint)
        # No amount of station stacking can pile an ordinary sorter's output.
        speed = OPTIONS | dict(spray_mode='speed')
        slow = generate(6006, **speed, use=[2001, 2011])
        self.assertEqual((slow.rate, slow.station_flow.capacity), (3 * 360, 3 * 360))
        limited = generate(6006, **speed, mass_construction=3, supply={6001: 481})
        self.assertEqual(limited.rate, 481)
        self.assertLessEqual(limited.buildings, 900)

    def test_hard_budget_considers_tight_geometry_before_compaction(self):
        # Full production fits this exact budget only at the tighter pitch.
        # No post-selection fold may be required to find the winning rate.
        fit = generate(6006, **OPTIONS, budget=14_705)
        self.assertEqual((fit.rate, fit.stations, fit.buildings), (21_600, 2, 14_705))
        self.assertEqual(fit.auto_feeds.reused, 1)
        self.assertFalse(fit.modules[0].row.ports)
        small = generate(6006, **OPTIONS, budget=900)
        self.assertEqual((small.rate, small.stations), (960, 2))
        self.assertLessEqual(small.buildings, 900)

    def test_signed_latitude_screens_overbound_banks_without_expansion(self):
        expanded = []
        original = universe.Candidate.row

        def tracked(candidate):
            expanded.append(candidate.arms)
            return original(candidate)

        with patch.object(universe.Candidate, 'row', tracked):
            one = generate(6006, **OPTIONS, latitude=60)
            one_expanded = list(expanded)
            expanded.clear()
            two = generate(6006, **OPTIONS, latitude=-40)
            two_expanded = list(expanded)

        for result, rate, arms, segments in ((one, 3480, 1, 100), (two, 12_480, 2, 160)):
            module, = result.modules
            self.assertEqual((result.rate, module.array_lines, module.segments), (rate, arms, segments))
            self.assertEqual(module.row, lat_layout.fit_centered(module.original_row, result.latitude))
            self.assertEqual(read_slice(module.blueprint)[1][0][3], segments)
        self.assertTrue(one_expanded)
        self.assertEqual(set(one_expanded), {1})
        self.assertTrue(two_expanded)
        self.assertNotIn(3, two_expanded)

        # Even the tightest three-bank sprayed candidate crosses the band
        # boundary at -40 because its elevated bus extends past the banks.
        spray = Spray(3, 'speed', 'ils', target='both')
        cands = universe.candidates(RECIPES[75], MACHINES[2901], MACHINES[2003], MACHINES[2014],
                                    'ils', spray=spray, upgrades=two.research.upgrades,
                                    warpers='auto', centered=True)
        three = [c for c in cands if c.arms == 3]
        self.assertTrue(three)
        self.assertFalse(any(c.may_fit(latitude(-40)) for c in three))
        tight = min(three, key=lambda c: (c.estimate.height, c.count))
        with self.assertRaisesRegex(ValueError, 'band boundary'):
            lat_layout.fit_centered(tight.row(), latitude(-40))

    def test_source_research_and_budget_fallbacks(self):
        rows = generate(6006, **OPTIONS, search='rows', compact='dense')
        self.assertEqual((rows.rate, rows.counts[2901], rows.modules[0].design), (240, 30, 'row'))
        self.assertEqual(rows.buildings, 327)
        small = generate(6006, **OPTIONS, budget=327, compact='dense')
        self.assertLessEqual(small.buildings, 327)
        self.assertEqual((small.rate, small.modules[0].design), (rows.rate, 'row'))
        with self.assertRaisesRegex(ValueError, 'station'):
            generate(6006, **(OPTIONS | {'max_stations': 1}))
        with self.assertRaisesRegex(ValueError, 'locked'):
            generate(6006, **(OPTIONS | {'research': 'late'}))
        with self.assertRaisesRegex(ValueError, 'station'):
            generate(6006, **(OPTIONS | {'spray_delivery': 'pls'}))
