"""Expected material balance and native Fractionator circulation records."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
from math import hypot
import unittest

from dsp import RESEARCH, dumps_research, generate, lat_layout, loads_research
from dsp.catalog import AUX_MACHINES, MACHINES, RECIPES
from dsp.cli import main, report
from dsp.fractionation import rates
from dsp.proliferation import Spray
from tests.test_slice_codec import read_slice


class FractionationTests(unittest.TestCase):
    def test_research_equipment_and_recipe_are_independent(self):
        early = RESEARCH['early']
        unlocked = early.with_technologies(1134)
        self.assertEqual(unlocked.recipes - early.recipes, {110, 115})
        self.assertEqual(unlocked.machines - early.machines, {2314})
        self.assertEqual(loads_research(dumps_research(unlocked)), unlocked)
        self.assertFalse(RECIPES[115].productive)
        for locked in (early, unlocked.without_technologies('Deuterium Fractionation'),
                       replace(unlocked, machines=early.machines), replace(unlocked, recipes=early.recipes)):
            with self.subTest(profile=locked), self.assertRaisesRegex(ValueError, 'locked'):
                generate(1121, recipes={1121: 115}, research=locked)
        result = generate(1121, research=unlocked)
        self.assertEqual((result.plan.recipe_ids, result.station), ((115,), 'none'))
        self.assertTrue(all(len(m.row.buildings) <= 150 for m in result.modules))
        self.assertEqual(generate(2314).plan.recipe_ids, (110,))  # still craftable

    def test_joint_search_compares_net_consumption_and_real_hardware(self):
        limited = dict(station='none', caps='belt2', optimize='throughput', supply={1120: 120})
        auto = generate('Deuterium', **limited)
        self.assertEqual((auto.search.graphs, auto.plan.recipe_ids, auto.rate), (2, (115,), 120))
        self.assertEqual(auto.plan.imports, {1120: 120})
        for option in (dict(recipes={1121: 40}), dict(use=2310), dict(search='rows'),
                       dict(research=RESEARCH['all'].without_technologies(1134))):
            collider = generate(1121, **limited, **option)
            self.assertEqual((collider.plan.recipe_ids, collider.rate), ((40,), 60))
        self.assertEqual(generate(1121, 120, station='none').plan.recipe_ids, (40,))
        self.assertEqual(generate(1121, 120, station='none', optimize='power').plan.recipe_ids, (115,))
        self.assertEqual(generate(1121, use='Fractionator', search='rows').plan.recipe_ids, (115,))
        for bad in (dict(fractionator_loop='wrong'), dict(fractionator_loop='shared', recipes={1121: 40}),
                    dict(use=[2310, 2314]), dict(use='Fractionator', recipes={1121: 40}),
                    dict(fractionator_loop='individual', proliferator=3, spray_mode='extra'),
                    dict(recipes={1121: 115}, budget=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                generate(1121, **bad)

    def test_probabilities_and_passes_use_loop_stack_not_feed_height(self):
        for belt, unstacked in ((2001, 360), (2002, 720), (2003, 1800)):
            for level, stack in enumerate((1, 2, 2, 3, 3, 4, 4)):
                upgrades = RESEARCH['all'].with_upgrades(pile_sorter=level).upgrades
                for tier, probability in enumerate((4, 5, 6, 8)):
                    spray = Spray(tier, 'speed', 'belt') if tier else None
                    f = rates(MACHINES[belt], MACHINES[2014], 'none', upgrades, spray,
                              loop='individual', collect_by_sorter=False)
                    self.assertEqual((f.loop_stack, f.passes, f.probability),
                                     (stack, unstacked * stack, Fraction(probability, 400)))
                    self.assertEqual(f.per_machine, f.passes * f.probability)
                    self.assertEqual((f.feed, f.drain, f.capacity(1000)), (unstacked,) * 3)
        ordinary = generate(1121, use=2011, station_stacking=3, fractionator_loop='shared', proliferator=3)
        f = ordinary.modules[0].fractionation
        self.assertEqual((f.feed, f.passes, f.refill, f.per_machine), (7200, 1800, 30, 30))
        self.assertIn('Hydrogen top-up sorters', report(ordinary))

    def test_spray_targets_power_and_startup(self):
        for target, rate, cans, kw, extra in (
                ('none', 72, 0, 3960, 0), ('inputs', 144, 1, 9900, 270),
                ('outputs', 72, 1, 3960, 0), ('both', 144, 2, 9900, 270)):
            with self.subTest(target=target):
                result = generate(1121, 60, fractionator_loop='individual', station='ils',
                                  proliferator=3, spray_target=target)
                m, = result.modules
                self.assertEqual((m.row.capacity, m.fractionation.machine_kw), (rate, kw))
                self.assertEqual((result.spray_rate, result.plan.imports[1120]), (cans, 60))
                gear = MACHINES | AUX_MACHINES
                fixed = sum(gear[i].kw * n for i, n in result.counts.items() if i != 2314)
                self.assertEqual(result.power_kw, kw + fixed + extra)
                self.assertFalse(result.seeds)
        r = generate(1121, 144, station='box', proliferator=3, self_spray=True,
                     spray_target='inputs', use='Fractionator')
        self.assertEqual(r.plan.imports, {1120: 144, 1143: Fraction(144, 74)})
        self.assertEqual(r.counts[2313], 2)
        self.assertIn('Unconverted Hydrogen retains its coating', report(r))

    def test_supplier_graphs_and_precoated_makeup(self):
        rods = generate('Deuteron Fuel Rod', 12, inputs=2, use=2314, station='box', caps='belt2')
        self.assertIn(115, rods.plan.recipe_ids)
        self.assertEqual(rods.plan.imports[1120], 120)
        self.assertFalse(rods.stations)
        result = generate(1121, 72, inputs=2, recipes={1120: 32}, fractionator_loop='shared',
                          spray_recipes=[32], proliferator=3, spray_target='outputs', intermediates='native')
        m = result.modules[-1]
        self.assertEqual((m.stage.spray.mode, m.fractionation.probability), ('speed', Fraction(1, 50)))
        self.assertNotIn(2313, m.row.counts)
        self.assertEqual(result.plan.surplus, {1123: 144})
        self.assertEqual(result.spray_rate, Fraction(216, 60))


class FractionatorWireTests(unittest.TestCase):
    def check_bank(self, result, *, combined=False):
        """Follow each decoded side-port return and product path, not the estimates."""
        m, = result.modules
        f = m.fractionation
        copies = m.repeat if combined else 1
        _, _, records = read_slice(result.combined_blueprint() if combined else m.blueprint)
        self.assertEqual(Counter(l[0] for _, l, _ in records), result.counts if combined else m.row.counts)
        belts = {p[0]: l for p, l, _ in records if l[0] == m.belt.id}
        self.assertEqual(len({records[i][0][2:5] for i in belts}), len(belts))
        machines = {p[0] for p, l, _ in records if l[0] == 2314}
        self.assertEqual(len(machines), m.count * copies)
        outputs = defaultdict(dict)
        transfers = defaultdict(list)
        for p, l, params in records:
            if l[0] == 2314:
                self.assertEqual((l[1:], params), ((119, -1, -1) + (0,) * 8, ()))
            if p[0] in belts and l[3] in machines:
                self.assertNotIn(l[5], outputs[l[3]])
                outputs[l[3]][l[5]] = p[0]
                self.assertEqual(l[7], 1)
            if l[0] == m.sorter.id and l[2] in belts and l[3] in belts:
                self.assertEqual(l[4:6], (-1, -1))
                self.assertEqual(p[2:5], records[l[3]][0][2:5])
                self.assertEqual(p[5:8], records[l[2]][0][2:5])
                self.assertEqual(params, (round(hypot(p[2] - p[5], p[3] - p[6])),))
                transfers[l[3]].append((l[2], l[11]))

        def path(node):
            seen = set()
            while node in belts:
                self.assertNotIn(node, seen)
                seen.add(node)
                last = node
                node = belts[node][2]
            return seen, last, node

        # The only incoming Hydrogen is on the labeled feed lanes. Each
        # transfer adds it to exactly one return, never to the product belt.
        feeds = [i for i in belts if records[i][2] == (1120, 0)]
        self.assertEqual(len(feeds), m.array_lines * copies)
        topups = set()
        for root in feeds:
            if result.station in ('ils', 'pls'):
                unit, slot = belts[root][3], belts[root][5]
                _, hub, settings = records[unit]
                self.assertIn(hub[0], (2103, 2104))
                mode, store = settings[192 + 4 * slot:194 + 4 * slot]
                self.assertEqual(mode, 1)
                self.assertEqual(settings[6 * (store - 1):6 * (store - 1) + 2], (1120, 2))
            feed, _, end = path(root)
            self.assertEqual(end, -1)
            for node in feed:
                for target, item in transfers[node]:
                    self.assertEqual(item, 1120)
                    self.assertNotIn(target, topups)
                    topups.add(target)
        self.assertEqual(len(topups), len(machines))
        coated = {p[2:4] for p, l, _ in records if l[0] == 2313}
        successor, returns, collectors = {}, set(), set()
        for machine in machines:
            self.assertEqual(outputs[machine].keys(), {0, 1})
            loop, last, nxt = path(outputs[machine][1])
            self.assertIn(nxt, machines)
            self.assertEqual(belts[last][4], 2)
            if not result.latitude and not result.pizza:
                # Check the actual two-node rigid mouth at all three ports.
                for port, (dx, dy) in enumerate(((0, 1), (1, 0), (-1, 0))):
                    if port == 2:
                        owner, first = nxt, last
                        second, = [j for j in loop if belts[j][2] == last]
                    else:
                        owner, first = machine, outputs[machine][port]
                        second = belts[first][2]
                    x, y = records[owner][0][2:4]
                    for node, offset in ((first, 1.11297), (second, 1.98745)):
                        self.assertAlmostEqual(records[node][0][2], x + dx * offset, places=4)
                        self.assertAlmostEqual(records[node][0][3], y + dy * offset, places=4)
            self.assertTrue(returns.isdisjoint(loop))
            self.assertEqual(len(topups & loop), 1)
            self.assertFalse(any(records[i][0][2:4] in coated for i in loop))
            returns.update(loop)
            successor[machine] = nxt
            tap = outputs[machine][0]
            stub = belts[tap][2]
            if f.collect_by_sorter:
                self.assertEqual(belts[stub][2], -1)
                (trunk, item), = transfers[stub]
                self.assertEqual(item, 1121)
            else:
                self.assertEqual(belts[stub][4], 2)
                trunk = belts[stub][2]
            _, edge, destination = path(trunk)
            self.assertEqual(records[edge][2], (1121, 0))
            if result.station in ('pls', 'ils'):
                self.assertEqual(records[destination][1][0], {'pls': 2103, 'ils': 2104}[result.station])
            collectors.add(edge)
        self.assertEqual(len(collectors), len(feeds))
        self.assertEqual(set(successor.values()), machines)
        while successor:
            i = start = next(iter(successor))
            length = 0
            while i in successor:
                length += 1
                i = successor.pop(i)
            self.assertEqual(i, start)
            self.assertEqual(length, 1 if f.loop == 'individual' else m.count // m.array_lines)

    def test_capped_belts_all_logistics_and_collector_kinds(self):
        for station in ('none', 'box', 'pls', 'ils'):
            for loop in ('individual', 'shared'):
                with self.subTest(station=station, loop=loop):
                    result = generate(1121, 288, fractionator_loop=loop, station=station, caps='belt2',
                                      compact='dense', proliferator=3, self_spray=True, warpers='auto')
                    self.assertFalse(result.counts[2003])
                    self.assertEqual(result.counts[2314], 5)
                    self.assertEqual(bool(result.counts[2104]), station == 'ils')
                    self.assertEqual(bool(result.counts[2103]), station == 'pls')
                    self.assertEqual(bool(result.modules[0].row.ports), station == 'none')
                    if station == 'box':
                        self.assertFalse(result.counts[2020])
                        self.assertCountEqual([(b.filter_id, b.params[1]) for b in result.modules[0].row.buildings
                                               if b.item == 2107], [(1120, 2), (1121, 1), (1143, 2)])
                    if station in ('pls', 'ils'):
                        self.assertEqual(result.station_flow.returned, result.rate)
                        self.assertEqual(result.station_flow.capacity, 720 if loop == 'individual' else 2880)
                    self.check_bank(result)

    def test_ordinary_sorters_capped_depot_arms_and_packed_duplicates(self):
        args = dict(station='box', caps=['sorter1', 'belt2'], fractionator_loop='shared', proliferator=2)
        split = generate(1121, 180, **args)
        self.assertEqual((split.counts[2020], split.modules[0].fractionation.feed), (3, 720))
        self.check_bank(split)
        locked = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {87})
        arms = generate(1121, 180, **args, research=locked, mass_construction=2)
        self.assertEqual((arms.counts[2020], arms.modules[0].fractionation.feed), (0, 90))
        self.assertGreater(arms.modules[0].repeat, 1)
        self.assertLessEqual(len(arms.modules[0].row.buildings), 300)
        self.check_bank(arms)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            arms.combined_blueprint()
        self.check_bank(generate(1121, 180, **args, research=replace(locked, limit=None)), combined=True)

    def test_full_station_multiple_banks_and_placement(self):
        args = dict(station='ils', max_stations=1, optimize='throughput', proliferator=3, warpers='auto')
        result = generate(1121, **args, compact='dense')
        m, = result.modules
        self.assertEqual((result.rate, result.stations, m.count, m.array_lines), (36000, 1, 250, 5))
        self.assertEqual((m.fractionation.passes, m.fractionation.per_machine), (7200, 144))
        self.assertEqual((result.station_flow.returned, result.station_flow.product_ports), (36000, 5))
        self.assertEqual(result.station_flow.hubs[0].warpers, 'ils')
        self.assertEqual(result.plan.imports, {1120: 36000, 1143: 1200})
        self.check_bank(result)
        fitted = generate(1121, 288, station='pls', latitude=60, compact=True, fractionator_loop='shared')
        stamp, = fitted.modules
        self.assertEqual(stamp.row, lat_layout.fit_centered(stamp.original_row, fitted.latitude))
        self.check_bank(fitted)
        sector = generate(1121, 288, pizza=True, station='pls', fractionator_loop='shared')
        self.check_bank(sector, combined=True)

    def test_capped_exposed_makeup_and_stacked_loop_are_distinct(self):
        result = generate(1121, 288, recipes={1121: 115}, caps='belt2', station='none', proliferator=3,
                          spray_target='inputs', compact='dense')
        m, = result.modules
        f = m.fractionation
        self.assertEqual((m.count, m.repeat, m.row.capacity), (5, 1, 288))
        self.assertEqual((f.feed, f.passes, f.machine_kw), (720, 2880, 3420))
        self.assertEqual(result.plan.imports, {1120: 288, 1143: Fraction(24, 5)})
        self.assertEqual(result.counts[2313], 1)
        self.assertTrue(result.compaction[0].changed)
        self.check_bank(result)

    def test_cli_budget_no_station_no_implicit_ils(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(['Deuterium', '--fractionator-loop', 'shared', '--station', 'none', '--cap', 'belt2',
                         '--optimize', 'throughput', '--budget', '500', '--proliferator', '3', '--dense'])
        self.assertEqual(code, 0)
        _, _, records = read_slice(out.getvalue().strip())
        self.assertFalse({l[0] for _, l, _ in records} & {2103, 2104, 2003})
        text = err.getvalue()
        for phrase in ('expected averages', 'recipe 115', 'west input', 'west output', 'spray belt input',
                       'fresh Hydrogen 1, loop target 4', '2880 Hydrogen passes/min'):
            self.assertIn(phrase, text)
        r = generate(1121, station='none', caps='belt2', optimize='throughput', budget=500, proliferator=3,
                     fractionator_loop='shared', compact='dense')
        self.assertLessEqual(r.buildings, 500)
        self.assertEqual(len(records) * r.modules[0].repeat, r.buildings)
        self.assertNotIn('Add --combine', text)
        self.assertEqual(r.rate, Fraction(4032, 5))
