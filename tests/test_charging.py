"""Full Accumulators are an Energy Exchanger operation, not a crafting recipe."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, dumps_research, generate, lat_layout, loads_research
from dsp.catalog import RECIPES
from dsp.chain import plan
from dsp.cli import main, report
from tests.test_slice_codec import read_slice

ALL = RESEARCH['all']
EMPTY, FULL, EXCHANGER = 2206, 2207, 2209


class ChargingPlanTests(unittest.TestCase):
    def test_exchanger_mode_is_not_a_recipe_or_an_empty_accumulator_factory(self):
        self.assertEqual(generate(EMPTY).plan.recipe_ids, (76,))
        self.assertEqual(generate(EXCHANGER, 1).plan.recipe_ids, (77,))
        self.assertNotIn(0, RECIPES)
        direct = plan(FULL, Fraction(9, 2), ALL)
        stage, = direct.stages
        self.assertEqual((stage.recipe.kind, stage.inputs, stage.outputs), ('exchanger', {EMPTY: 1}, {FULL: 1}))
        self.assertEqual(direct.imports, {EMPTY: Fraction(9, 2)})
        self.assertFalse(direct.surplus)
        upstream = plan(FULL, 4, ALL, inputs=2)
        self.assertEqual([s.recipe.kind for s in upstream.stages], ['assembler', 'exchanger'])
        self.assertEqual(upstream.imports, {1101: 24, 1205: 4, 1113: 12})
        self.assertFalse({EMPTY, FULL} & plan(FULL, 1, ALL, inputs='raw').imports.keys())

    def test_equipment_recipe_and_profile_gates(self):
        mid = RESEARCH['mid']
        unlocked = mid.with_technologies(1512)
        self.assertEqual(unlocked.machines - mid.machines, {EXCHANGER})
        self.assertEqual(unlocked.recipes - mid.recipes, {77})
        self.assertEqual(loads_research(dumps_research(unlocked)), unlocked)
        self.assertEqual(generate(FULL, research=unlocked).station, 'pls')
        for locked in (mid, unlocked.without_technologies(1512), replace(unlocked, machines=mid.machines),
                       replace(unlocked, recipes=mid.recipes)):
            with self.subTest(locked=locked), self.assertRaisesRegex(ValueError, 'locked'):
                generate(FULL, research=locked)
        with self.assertRaisesRegex(ValueError, 'Invalid recipe'):
            generate(FULL, recipes={FULL: 77})

    def test_unsprayed_single_hub_survives_placement_constraints(self):
        for station in ('pls', 'ils'):
            with self.subTest(station=station):
                r = generate(FULL, 60, station=station, mass_construction=1)
                self.assertGreater(r.modules[0].repeat, 1)
                self.assertLessEqual(len(r.modules[0].row.buildings), 150)
                self.assertEqual(r.station_flow.returned, 60)
                small = generate(FULL, station=station, optimize='throughput', budget=150)
                self.assertLessEqual(small.buildings, 150)
                self.assertEqual(small.rate, 24)
                with self.assertRaises(ValueError):
                    generate(FULL, 30, station=station, budget=150)

    def test_coated_output_clears_upper_housing_and_projected_ports(self):
        for station in ('none', 'box'):
            for latitude in (0, 60, -60):
                with self.subTest(station=station, latitude=latitude):
                    r = generate(FULL, 12, station=station, proliferator=3, spray_target='outputs',
                                 spray_delivery='box', compact=True, latitude=latitude)
                    m, = r.modules
                    self.assertEqual(m.row, lat_layout.fit_centered(m.original_row, r.latitude))
                    self.assertEqual((m.row.output_coaters, m.row.capacity), (1, 12))
                    self.assertEqual(read_slice(m.blueprint)[1][0][3], r.latitude.segments)

    def test_orbital_collector_nested_charging_and_external_supplies(self):
        self.assertEqual(plan(2105, 1, ALL).imports[FULL], 20)
        p = plan(2105, 1, ALL, inputs=2)
        self.assertEqual(p.imports[EMPTY], 20)
        self.assertNotIn(FULL, p.imports)
        self.assertEqual([s.cycles for s in p.stages if s.recipe.kind == 'exchanger'], [20])
        result = generate('Orbital Collector', 1, inputs='raw', station='box', search='rows')
        self.assertGreater(result.counts[EXCHANGER], 0)
        self.assertFalse(result.stations)
        self.assertTrue(result.plan.imports.keys().isdisjoint((EMPTY, FULL)))
        self.assertEqual(result.plan.stages[-1].recipe.id, 111)
        external = generate(2105, 1, inputs='raw', imports=FULL, research=ALL.without_technologies(1512))
        self.assertEqual((external.plan.imports[FULL], external.counts[EXCHANGER]), (20, 0))
        capped = generate(2105, inputs=2, optimize='throughput', supply={FULL: 30})
        self.assertEqual((capped.rate, capped.counts[EXCHANGER]), (Fraction(3, 2), 0))

    def test_power_is_surplus_not_an_extra_products_or_manufacturing_bonus(self):
        for tier, maximum in enumerate((6, Fraction(15, 2), 9, 12)):
            with self.subTest(tier=tier):
                r = generate(FULL, maximum, station='none', proliferator=tier, use=2011)
                m, = r.modules
                self.assertEqual((m.count, m.repeat, m.row.capacity), (1, 1, maximum))
                self.assertEqual(r.plan.imports[EMPTY], maximum)
                self.assertEqual(r.charging_mw, 9 * maximum)
                self.assertEqual(r.counts[2313], int(bool(tier)))
                self.assertEqual(r.power_kw, 9000 * maximum + 18 + 90 * int(bool(tier)))
                self.assertEqual(m.stage.outputs, {FULL: 1})
        with self.assertRaisesRegex(ValueError, 'speedup only'):
            generate(FULL, proliferator=3, spray_mode='extra')

    def test_surplus_limits_both_the_charging_target_and_its_consumer(self):
        for tier in (0, 3):
            r = generate(FULL, optimize='throughput', charge_power=27, proliferator=tier)
            self.assertEqual((r.rate, r.charging_mw, r.counts[EXCHANGER]), (3, 27, 1))
            self.assertGreaterEqual(r.power_kw, 54000)
        limited = generate(FULL, optimize='throughput', charge_power='100', supply={EMPTY: 9})
        self.assertEqual((limited.rate, limited.charging_mw), (9, 81))
        chained = generate(2105, optimize='throughput', charge_power=120, inputs=2,
                           station='pls', proliferator=3)
        self.assertEqual((chained.rate, chained.charging_mw), (Fraction(2, 3), 120))
        self.assertEqual(chained.plan.imports[EMPTY], Fraction(40, 3))
        with self.assertRaisesRegex(ValueError, 'needs 180 MW'):
            generate(2105, 1, inputs=2, charge_power=179)
        for kw in (dict(inputs=2, imports=FULL), dict(inputs='direct')):
            with self.assertRaisesRegex(ValueError, 'charging stage'):
                generate(2105, 1, charge_power=120, **kw)
        for bad in (0, -1, True, 'nan', '1/0'):
            with self.assertRaises(ValueError):
                generate(FULL, charge_power=bad)

    def test_coating_follows_the_cell_without_duplicate_charges(self):
        for target in ('inputs', 'both', 'outputs'):
            r = generate(FULL, 12, proliferator=3, spray_target=target, station='pls')
            m, = r.modules
            output = target == 'outputs'
            self.assertEqual((r.counts[2313], m.row.output_coaters), (1, int(output)))
            self.assertEqual((r.spray_rate, r.counts[EXCHANGER]), (Fraction(1, 5), 2 if output else 1))
            self.assertEqual(m.stage.spray.mode, 'off' if output else 'speed')
            # An unstacked full-cell port does not inherit station stacking.
            self.assertEqual(r.power_kw, 108000 + 60 + 144 * m.count + (90 if output else 360))
        made = generate(FULL, 12, inputs=2, proliferator=3, spray_target='outputs', spray_recipes=76,
                        intermediates='native')
        charger = made.modules[-1]
        self.assertEqual((charger.count, charger.stage.spray.mode, charger.stage.spray_rate), (1, 'speed', 0))
        self.assertNotIn(2313, charger.row.counts)
        self.assertEqual(made.spray_rate, Fraction(1, 5))
        local = generate(FULL, 12, inputs=2, proliferator=3, spray_recipes=0)
        self.assertEqual(local.spray_rate, Fraction(1, 5))
        self.assertEqual(local.counts[2313], 1)
        self.assertEqual(local.plan.stages[0].spray_rate, 0)
        self.assertEqual(local.plan.stages[-1].spray_rate, Fraction(1, 5))
        downstream = generate(2105, 1, inputs=2, proliferator=3, spray_target='inputs')
        producer = next(s for s in downstream.plan.stages if s.recipe.kind == 'exchanger')
        self.assertEqual(producer.spray_rate, Fraction(20, 60))
        consumer = downstream.plan.stages[-1]
        self.assertFalse(consumer.spray.coats(consumer.recipe, FULL))
        self.assertEqual(consumer.spray_rate, Fraction(71, 60))


class ChargingWireTests(unittest.TestCase):
    def check_stamp(self, r):
        m, = r.modules
        _, _, records = read_slice(m.blueprint)
        self.assertEqual(Counter(l[0] for _, l, _ in records), m.row.counts)
        belts = {i for i, (_, l, _) in enumerate(records) if l[0] == m.belt.id}
        chargers = {i for i, (_, l, _) in enumerate(records) if l[0] == EXCHANGER}
        self.assertEqual(len(chargers), m.count)
        self.assertEqual(len({records[j][0][2:5] for j in belts}), len(belts))
        pickups = {l[2]: l[3] for _, l, _ in records if l[0] == m.sorter.id and l[11] == EMPTY
                   and l[2] in belts and l[3] in belts}
        self.assertEqual(len(pickups), m.count)
        prev = {records[i][1][2]: i for i in belts if records[i][1][2] in belts}
        incoming = {records[i][1][2]: i for i in belts if records[i][1][2] in chargers}
        outgoing = {records[i][1][3]: i for i in belts if records[i][1][3] in chargers}
        self.assertEqual(incoming.keys(), chargers)
        self.assertEqual(outgoing.keys(), chargers)
        feeds, drains = set(), set()
        for i in chargers:
            p, l, params = records[i]
            self.assertEqual((l, params), ((2209, 45, -1, -1) + (0,) * 8, (1,)))
            self.assertIn(p[8], (0, 180))
            sign = 1 if p[8] == 0 else -1
            a, b = incoming[i], outgoing[i]
            self.assertEqual((records[a][1][4], records[b][1][5]), (2, 0))
            for node, distance in ((a, -2.265766), (prev[a], -3.140075),
                                   (b, 2.265766), (records[b][1][2], 3.140075)):
                pose = records[node][0]
                self.assertAlmostEqual(pose[2], p[2], places=4)
                self.assertAlmostEqual(pose[3], p[3] + sign * distance, places=4)
            # Pick up from the empty-Accumulator trunk, not a different stub.
            j = pickups[prev[prev[a]]]
            seen = set()
            while j in prev:
                self.assertNotIn(j, seen)
                seen.add(j)
                j = prev[j]
            self.assertEqual(records[j][2], (EMPTY, 0))
            feeds.add(j)
            j = records[b][1][2]
            self.assertEqual(records[j][1][4], 2)  # side entry into product trunk
            while records[j][1][2] in belts:
                self.assertNotIn(j, seen)
                seen.add(j)
                j = records[j][1][2]
            self.assertEqual(records[j][2], (FULL, 0))
            drains.add(j)
        self.assertEqual((len(feeds), len(drains)), (m.array_lines, m.array_lines))
        if r.station in ('pls', 'ils'):
            for root in feeds:
                l = records[root][1]
                settings = records[l[3]][2]
                slot = settings[193 + 4 * l[5]] - 1
                self.assertEqual(settings[slot * 6:slot * 6 + 2], (EMPTY, 2))
            for end in drains:
                l = records[end][1]
                settings = records[l[2]][2]
                self.assertEqual(settings[192 + 4 * l[4]], 2)
                self.assertIn((FULL, 1), [settings[i:i + 2] for i in range(0, 24, 6)])
            self.assertEqual(r.station_flow.returned, r.rate)
            self.assertEqual(r.station_flow.capacity, 60 * m.belt.speed * m.array_lines * m.repeat)
        elif r.station == 'box':
            modes = [(l[11], params[1]) for _, l, params in records if l[0] == 2107]
            self.assertIn((EMPTY, 2), modes)
            self.assertIn((FULL, 1), modes)
            self.assertFalse(m.row.ports)
        else:
            self.assertTrue(any('west input' in x and '[2206]' in x for x in m.row.ports))
            self.assertTrue(any('west output' in x and '[2207]' in x for x in m.row.ports))

    def test_all_logistics_and_splitter_or_arm_depot_transfers(self):
        for station in ('none', 'box', 'pls', 'ils'):
            with self.subTest(station=station):
                r = generate(FULL, 72, station=station, caps=['belt2', 'sorter2'], compact='dense',
                             warpers='auto', proliferator=3, self_spray=True)
                self.assertEqual(r.spray_rate, Fraction(72, 74))
                self.assertEqual(bool(r.counts[2104]), station == 'ils')
                self.assertFalse(r.counts.keys() & {2003, 2013, 2014})
                self.check_stamp(r)
        split = generate(FULL, 120, station='box', caps=['belt1', 'sorter1'])
        self.assertEqual(split.counts[2020], 2)
        self.check_stamp(split)
        self.assertNotIn('smelter', report(split))
        arms = generate(FULL, 60, station='box', use=2014)
        self.assertNotIn(2020, arms.counts)
        self.check_stamp(arms)

    def test_multiple_station_arms_packing_and_placement(self):
        hub = generate(FULL, station='ils', max_stations=1, warpers='auto',
                       optimize='throughput', proliferator=3, compact=True)
        self.assertEqual(hub.stations, 1)
        self.assertGreater(hub.modules[0].array_lines, 1)
        self.assertEqual(hub.rate, hub.counts[EXCHANGER] * 12)
        self.assertEqual(hub.station_flow.hubs[0].warpers, 'ils')
        self.check_stamp(hub)
        for args in (dict(inputs=2, station='box', compact=True), dict(station='pls', pizza=True)):
            r = generate(FULL, 18, **args)
            records = read_slice(r.combined_blueprint())[2]
            self.assertEqual(Counter(l[0] for _, l, _ in records), r.counts)
            self.assertTrue(all(params == (1,) for _, l, params in records if l[0] == EXCHANGER))

    def test_cli_and_power_report(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(['Accumulator (full)', '--optimize', 'throughput', '--charge-power', '540',
                         '--proliferator', '3', '--station', 'ils', '--max-stations', '1', '--dense'])
        self.assertEqual(code, 0)
        records = read_slice(out.getvalue().strip())[2]
        self.assertEqual(sum(l[0] == EXCHANGER for _, l, _ in records), 5)
        for message in ('Accumulator (full) 60/min', 'Charge mode', '540 MW of grid surplus',
                        '12 full cells/min at 108 MW', 'output stacks 1', 'preserves the input spray marks'):
            self.assertIn(message, err.getvalue())
        self.assertNotIn('recipe 0', err.getvalue())
