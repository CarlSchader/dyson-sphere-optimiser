"""Operational Energy Exchangers: trace actual cargo and priority sockets in the wire."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, generate, generate_discharge
from dsp.cli import main, report
from tests.test_slice_codec import read_slice

EMPTY, FULL, EXCHANGER = 2206, 2207, 2209


class DischargePlans(unittest.TestCase):
    def test_mw_or_cells_and_legacy_manufacturing(self):
        self.assertEqual(generate('Accumulator').plan.recipe_ids, (76,))
        self.assertEqual(generate('Energy Exchanger', 1).plan.recipe_ids, (77,))
        self.assertEqual(generate(FULL, 6), generate(FULL, 6, exchanger='charge'))
        for balanced in (False, True):
            opts = dict(station='box', compact='dense', proliferator=3, balanced=balanced)
            r = generate_discharge(discharge_power=270, **opts)
            self.assertEqual(r, generate_discharge(30, **opts))
            self.assertEqual(r.product, EMPTY)
            self.assertEqual(r.plan.imports, {FULL: 30, 1143: Fraction(1, 2)})
            self.assertEqual((r.rate, r.charging_mw, r.discharge_mw, r.discharge_capacity_mw), (30, 0, 270, 324))
            self.assertEqual(r.counts[EXCHANGER], 6 if balanced else 3)
            self.assertEqual(r.counts[2313], 1)
            self.assertLess(r.power_kw, 2000)  # neither generation nor an idle charge bank is a load
            self.assertNotIn('recipe 0', report(r))
        self.assertEqual(generate(EMPTY, discharge_power=54), generate_discharge(6))
        self.assertEqual(generate_discharge(discharge_power='9/2').rate, Fraction(1, 2))

    def test_tiers_retain_coating_and_no_double_counted_power(self):
        for tier, cells in enumerate((6, Fraction(15, 2), 9, 12)):
            for balanced in (False, True):
                with self.subTest(tier=tier, balanced=balanced):
                    opts = dict(station='none', use=[2001, 2011], balanced=balanced)
                    r = generate_discharge(discharge_power=9 * cells, proliferator=tier, **opts)
                    self.assertEqual((r.rate, r.discharge_capacity_mw), (cells, 9 * cells))
                    self.assertEqual((r.counts[EXCHANGER], r.counts[2313]), (1 + balanced, int(bool(tier))))
                    self.assertEqual(r.power_kw, 18 * (1 + balanced) + 90 * int(bool(tier)))
                    source = generate_discharge(cells, precoated_cells=tier, **opts)
                    self.assertEqual(source.discharge_capacity_mw, r.discharge_capacity_mw)
                    self.assertEqual((source.plan.imports, source.counts[2313], source.spray_rate), ({FULL: cells}, 0, 0))
                    self.assertEqual(source.power_kw, 18 * (1 + balanced))
        painted = generate_discharge(12, station='box', balanced=True, proliferator=3, spray_target='outputs')
        self.assertEqual((painted.counts[EXCHANGER], painted.modules[0].row.output_coaters), (4, 1))
        self.assertEqual(painted.modules[0].stage.spray.mode, 'off')
        self.assertEqual(painted.spray_rate, Fraction(1, 5))
        self.assertIn('coat outputs: Accumulator', report(painted))

    def test_budget_supply_and_capacity_limits(self):
        r = generate_discharge(optimize='throughput', discharge_power=270, supply={FULL: 20},
                               proliferator=3, balanced=True, station='box')
        self.assertEqual((r.rate, r.discharge_mw), (20, 180))
        self.assertEqual(generate_discharge(optimize='throughput', discharge_power=270).rate, 30)
        with self.assertRaisesRegex(ValueError, 'supply'):
            generate_discharge(discharge_power=270, supply={FULL: 29})
        budget = generate_discharge(optimize='throughput', balanced=True, station='box', budget=150, proliferator=3)
        self.assertLessEqual(budget.buildings, 150)
        self.assertEqual((budget.rate, budget.discharge_mw), (12, 108))
        with self.assertRaisesRegex(ValueError, 'budget|feasible'):
            generate_discharge(13, balanced=True, station='box', budget=150, proliferator=3)
        repeated = generate_discharge(60, balanced=True, station='pls', mass_construction=1)
        self.assertGreater(repeated.modules[0].repeat, 1)
        self.assertTrue(all(len(m.row.buildings) <= 150 for m in repeated.modules))
        self.assertEqual(repeated.stations, repeated.modules[0].repeat)
        self.assertEqual(repeated.station_flow.returned, 60)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            repeated.combined_blueprint()
        with self.assertRaisesRegex(ValueError, 'station'):
            generate_discharge(60, balanced=True, station='pls', mass_construction=1, max_stations=1)
        fallback = generate_discharge(60, balanced=True, station='box', proliferator=3, spray_target='auto',
                                      supply={1143: '1/2'})
        self.assertEqual((fallback.spray_rate, fallback.counts[EXCHANGER]), (0, 20))

    def test_equipment_gates_and_no_charge_discharge_production_cycle(self):
        for research in (RESEARCH['mid'], RESEARCH['all'].without_technologies(1512),
                         replace(RESEARCH['all'], machines=RESEARCH['all'].machines - {EXCHANGER})):
            with self.assertRaisesRegex(ValueError, 'locked'):
                generate_discharge(research=research)
        locked = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {87})
        self.assertFalse(generate_discharge(6, station='box', research=locked).counts[2020])
        with self.assertRaisesRegex(ValueError, 'Splitter'):
            generate_discharge(6, balanced=True, research=locked)
        with self.assertRaisesRegex(ValueError, 'speedup only'):
            generate_discharge(6, proliferator=3, spray_mode='extra')
        for opts in (dict(inputs='raw'), dict(recipes={EMPTY: 76}), dict(imports=FULL), dict(charge_power=100),
                     dict(precoated_cells=4), dict(balanced=1), dict(discharge_power=0), dict(discharge_power=True),
                     dict(discharge_power=12, rate=2), dict(proliferator=1, precoated_cells=3), dict(spray_recipes=76),
                     dict(precoated_cells=2, self_spray=True), dict(intermediates='belt')):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                generate_discharge(**opts)
        for item, kwargs in [('Gear', {'discharge_power': 54}), (FULL, {'discharge_power': 54}),
                             (FULL, {'exchanger': 'unknown'}), (EMPTY, {'exchanger': 'charge'}),
                             (FULL, {'precoated_cells': 3})]:
            with self.assertRaises(ValueError):
                generate(item, **kwargs)


class DischargeWireTests(unittest.TestCase):
    def check_stamp(self, r):
        m, = r.modules
        records = read_slice(m.blueprint)[2]
        self.assertEqual(Counter(l[0] for _, l, _ in records), m.row.counts)
        belts = {i for i, (_, l, _) in enumerate(records) if l[0] == m.belt.id}
        self.assertEqual(len(belts), len({records[i][0][2:5] for i in belts}))
        units = {i: s[0] for i, (_, l, s) in enumerate(records) if l[0] == EXCHANGER}
        self.assertEqual(len(units), m.count)
        balanced = m.design == 'balanced'
        self.assertEqual(Counter(units.values()), {1: m.count // 2, -1: m.count // 2} if balanced else {-1: m.count})
        previous = defaultdict(list)
        starts, ends = defaultdict(list), defaultdict(list)
        for j in belts:
            links = records[j][1]
            if links[2] in belts:
                previous[links[2]].append(j)
            elif links[2] >= 0:
                ends[links[2]].append(j)
            if links[3] >= 0:
                starts[links[3]].append(j)
        arms = {l[2]: (l[3], l[11]) for _, l, _ in records if l[0] == m.sorter.id and l[11] in (FULL, EMPTY)
                and l[2] in belts and l[3] in belts}
        self.assertEqual(len(arms), m.count)

        def follow(node, reverse):
            seen = set()
            while True:
                self.assertIn(node, belts)
                self.assertNotIn(node, seen)
                seen.add(node)
                neighbors = previous[node] if reverse else [records[node][1][2]]
                if not neighbors or neighbors[0] not in belts:
                    return node
                node, = neighbors

        pairs = Counter()
        feeds, drains = set(), set()
        for j, mode in units.items():
            _, l, params = records[j]
            self.assertEqual((l, params), ((2209, 45, -1, -1) + (0,) * 8, (mode,)))
            stub, = ends[j]
            outlet, = starts[j]
            self.assertEqual((records[stub][1][4], records[outlet][1][5]), (2, 0))
            pickup, cargo = arms[follow(stub, True)]
            self.assertEqual(cargo, FULL if mode == -1 else EMPTY)
            first, last = follow(pickup, True), follow(outlet, False)
            if not balanced:
                feeds.add(first)
                drains.add(last)
                continue
            # Trace each machine to the correct side of *both* splitters.
            a, b = records[first][1], records[last][1]
            origin, dest = a[3], b[2]
            for joint in (origin, dest):
                self.assertEqual(records[joint][1][0:2], (2020, 38))
                self.assertEqual(records[joint][1][11], 0)  # priority, not a blocking filter
                self.assertEqual(sum(records[joint][2][:4]), 1)
            self.assertEqual(records[origin][2][a[5]], int(mode == 1))
            self.assertEqual(records[dest][2][b[4]], int(mode == 1))
            merge, split = (origin, dest) if mode == -1 else (dest, origin)
            pairs[merge, split] += mode
            self.assertEqual((len(ends[merge]), len(starts[merge])), (2, 1))
            self.assertEqual((len(ends[split]), len(starts[split])), (1, 2))
            top_up, = [v for v in ends[merge] if not records[merge][2][records[v][1][4]]]
            overflow, = [v for v in starts[split] if not records[split][2][records[v][1][5]]]
            feeds.add(follow(top_up, True))
            drains.add(follow(overflow, False))
        if balanced:
            self.assertEqual(len(pairs), m.array_lines)
            self.assertTrue(all(v == 0 for v in pairs.values()))
        self.assertEqual((len(feeds), len(drains)), (m.array_lines, m.array_lines))
        for first in feeds:
            self.assertEqual(records[first][2], (FULL, 0))
        for last in drains:
            self.assertEqual(records[last][2], (EMPTY, 0))
        if r.station in ('pls', 'ils'):
            for first in feeds:
                l = records[first][1]
                settings = records[l[3]][2]
                slot = settings[193 + 4 * l[5]] - 1
                self.assertEqual(settings[slot * 6:slot * 6 + 2], (FULL, 2))
            for last in drains:
                l = records[last][1]
                settings = records[l[2]][2]
                self.assertEqual(settings[192 + 4 * l[4]], 2)
                self.assertIn((EMPTY, 1), [settings[i:i+2] for i in range(0, 30, 6)])
            self.assertEqual(r.station_flow.returned, r.rate)
            self.assertEqual(r.station_flow.capacity, 60 * m.belt.speed * m.array_lines * m.repeat)
        elif r.station == 'box':
            roles = [(l[11], cfg[1]) for _, l, cfg in records if l[0] == 2107]
            self.assertIn((FULL, 2), roles)
            self.assertIn((EMPTY, 1), roles)
            self.assertFalse(m.row.ports)
        else:
            self.assertTrue(any('west input' in p and '[2207]' in p for p in m.row.ports))
            self.assertTrue(any('west output' in p and '[2206]' in p for p in m.row.ports))

    def test_all_logistics_and_both_modes(self):
        for kind in ('none', 'box', 'pls', 'ils'):
            for paired in (False, True):
                with self.subTest(kind=kind, paired=paired):
                    r = generate_discharge(60, station=kind, balanced=paired, proliferator=3,
                                           self_spray=True, compact='dense', warpers='auto',
                                           caps=['belt1', 'sorter1'], icarus_delivery=False)
                    self.assertEqual(r.spray_rate, Fraction(60, 74))
                    self.assertFalse(r.counts.keys() & {2012, 2013, 2014, 2002, 2003})
                    self.assertEqual(bool(r.counts[2104]), kind == 'ils')
                    self.assertTrue(all(not b.params[0] for m in r.modules for b in m.row.buildings if b.item == 2107))
                    self.check_stamp(r)

    def test_short_spray_is_priced_before_selection_and_respects_occupied_sockets(self):
        for mode in ('charge', 'discharge', 'balanced'):
            with self.subTest(mode=mode):
                r = generate(FULL if mode == 'charge' else EMPTY, 60, exchanger=mode,
                             station='pls', proliferator=3, spray_target='outputs', latitude=40)
                port, = [p for p in r.station_flow.hubs[0].ports if p.role == 'spray']
                self.assertEqual(port.slot, 11)
                self.assertEqual((r.rate, r.station_flow.returned, r.spray_rate), (60, 60, 1))
        opts = dict(discharge_power=540, station='ils', proliferator=3, spray_delivery='ils', warpers='auto')
        tight = generate_discharge(**opts, budget=185)
        self.assertLessEqual(tight.buildings, 185)
        self.check_stamp(tight)
        for extra in (dict(self_spray=True), dict(max_stations=1, optimize='footprint')):
            r = generate_discharge(**opts, **extra, compact='dense')
            hub, = r.station_flow.hubs
            spray, = [p for p in hub.ports if p.role == 'spray']
            self.assertIn(spray.slot, (0, 1, 2))
            if extra.get('self_spray'):
                self.assertEqual(r.spray_rate, Fraction(60, 74))
            else:
                self.assertIn((11, 'ingredient'), [(p.slot, p.role) for p in hub.ports])
            self.assertEqual(r.discharge_mw, 540)
            self.check_stamp(r)

    def test_multiarm_station_and_real_overflow_detection(self):
        r = generate_discharge(discharge_power=1080, precoated_cells=3, balanced=True, station='ils',
                               max_stations=1, optimize='footprint', compact='dense', warpers='auto')
        self.check_stamp(r)
        self.assertEqual(r.station_flow.hubs[0].warpers, 'ils')
        self.assertGreater(r.modules[0].array_lines, 1)
        m, = r.modules
        # Matching signals and identical logistics settings cannot mask a
        # disabled priority return, even when empties could reach storage.
        bs = [replace(b, params=(0,) * 6) if b.item == 2020 else b for b in m.row.buildings]
        detached = replace(r, modules=(replace(m, row=replace(m.row, buildings=bs)),))
        self.assertFalse(detached.station_flow.returned)
        # Size a station against the gross internal loops even if expected
        # imports are small during ordinary backup operation.
        peak = generate_discharge(balanced=True, station='ils', max_stations=1, optimize='throughput',
                                  proliferator=3, warpers='auto', compact='dense')
        self.assertEqual(peak.rate, peak.counts[EXCHANGER] // 2 * 12)
        self.assertGreater(peak.modules[0].array_lines, 2)
        self.check_stamp(peak)

    def test_signed_latitude_packing_and_service_stations(self):
        for lat in (-60, 40, 60):
            r = generate_discharge(30, balanced=True, station='pls', latitude=lat, proliferator=3, compact=True)
            self.check_stamp(r)
            self.assertEqual(read_slice(r.combined_blueprint())[1][0][3], r.latitude.segments)
        secondary = generate_discharge(18, balanced=True, station='ils', spray_delivery='pls',
                                       max_stations=2, warpers='belt', proliferator=3, compact='dense')
        self.assertEqual(secondary.stations, 2)
        self.assertEqual(report(secondary, combined=True).count('warper belt input ('), 1)
        self.check_stamp(secondary)
        pizza = generate_discharge(30, balanced=True, station='pls', pizza=True, proliferator=3)
        records = read_slice(pizza.combined_blueprint())[2]
        self.assertEqual(Counter(l[0] for _, l, _ in records), pizza.counts)
        self.assertEqual(Counter(t[0] for _, l, t in records if l[0] == EXCHANGER), {1: 3, -1: 3})


class DischargeCommandTests(unittest.TestCase):
    def cli(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(list(args)), 0)
        return out.getvalue().strip(), err.getvalue()

    def test_aliases_and_full_load_report(self):
        args = ('--discharge-power', '540', '--station', 'box', '--precoated-cells', '3', '--combine')
        raw, text = self.cli(*args)
        self.assertEqual((raw, text), self.cli('Accumulator', '--discharge', *args))
        self.assertIn('Discharge mode', text)
        self.assertIn('540 MW gross', text)
        self.assertIn('takes priority', text)
        self.assertIn('no local coater', text)
        self.assertEqual(sum(l[0] == EXCHANGER for _, l, _ in read_slice(raw)[2]), 5)
        pair, report_text = self.cli('--balanced', *args)
        self.assertEqual((pair, report_text), self.cli('--exchanger', 'balanced', *args))
        self.assertIn('5 discharge + 5 charge', report_text)
        self.assertIn('same grid', report_text)
        self.assertIn('Matched recharge capacity: 540 MW', report_text)
        self.assertNotIn('BLUEPRINT:', report_text)
        self.assertEqual(self.cli('--exchanger', 'charge', '--rate', '6'), self.cli('Accumulator (full)', '--rate', '6'))

    def test_dense_discharge_runs_spray_alongside_the_two_cargo_belts(self):
        text, report_text = self.cli('--discharge-power', '540', '--station', 'ils', '--warpers', 'auto',
                                     '--proliferator', '3', '--dense', '--combine')
        header, _, records = read_slice(text)
        hub, = [p[0] for p, l, _ in records if l[0] == 2104]
        origin, _, settings = records[hub]
        self.assertIn(1210, settings[:30:6])
        start, = [p[0] for p, l, s in records if l[3] == hub and s == (1143, 0)]
        slot = records[start][1][5]
        self.assertEqual(slot, 11)
        self.assertEqual(settings[192 + 4 * slot], 1)
        self.assertEqual(settings[6 * (settings[193 + 4 * slot] - 1)], 1143)
        coater, = [p for p, l, _ in records if l[0] == 2313]
        path = []
        while start != -1:
            p, links, _ = records[start]
            self.assertEqual(links[0], 2003)
            self.assertNotIn(p[2:5], path)
            self.assertLessEqual(p[3], origin[3] + 1)
            path.append(p[2:5])
            start = links[2]
        self.assertEqual(path[-1], (coater[2] - 1, coater[3], 1))
        self.assertLessEqual(len(path), 12)  # previously 52, reaching 20 cells north
        self.assertLessEqual(header[5], 10)
        self.assertLessEqual(len(records), 185)
        self.assertEqual(sum(l[0] == EXCHANGER and s == (-1,) for _, l, s in records), 5)
        self.assertIn('Sustained discharge capacity: 540 MW', report_text)
        self.assertIn('Proliferator Mk.III 1/min', report_text)

    def test_invalid_commands_write_no_blueprint(self):
        for args in [('--balanced', '--charge-power', '100'), ('--exchanger', 'charge', '--discharge-power', '60'),
                     ('--discharge-power', '60', '--rate', '9'), ('--solar', '--balanced'),
                     ('--science', '--discharge'), ('--discharge', '--sail'), ('Gear', '--discharge-power', '54'),
                     ('--balanced', '--inputs', 'raw'), ('--discharge', '--precoated-cells', '3', '--proliferator', '3')]:
            out = StringIO()
            with self.subTest(args=args), redirect_stdout(out), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit):
                    main(list(args))
                self.assertFalse(out.getvalue())
