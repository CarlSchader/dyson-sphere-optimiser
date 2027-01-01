"""Follow shared cargo from native depot sockets to every consumer."""

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
import unittest

from dsp import RESEARCH, generate
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


IRON = dict(station='box', optimize='footprint', compact='dense', proliferator=3,
            caps=['belt1', 'sorter1', 'arc smelter'])


class SharedFeedTests(unittest.TestCase):
    def feeds(self, r, item):
        _, _, records = read_slice(r.combined_blueprint())
        self.assertEqual(Counter(l[0] for _, l, _ in records), r.counts)
        belts = {i for i, (_, l, _) in enumerate(records) if 2001 <= l[0] <= 2003}
        self.assertEqual(len(belts), len({records[j][0][2:5] for j in belts}))
        arms = [l for _, l, _ in records if 2011 <= l[0] <= 2014]
        taps = {l[3]: records[l[2]] for l in arms if l[3] in belts and records[l[2]][1][10]}
        coats = {p[2:4] for p, l, _ in records if l[0] == 2313}
        result = []
        for _, l, cfg in records:
            if l[0] != 2107 or l[11] != item or cfg[1] != 2:
                continue
            self.assertEqual(cfg[0], 2 if r.icarus_delivery else 0)
            depot = l[3]
            _, box, params = records[depot]
            self.assertEqual((box[0], params[0], params[10:40]), (2101, 26, (item,) * 30))
            if box[3] >= 0:
                self.assertEqual(records[box[3]][1][0], 2020)
                starts = [(records[i][1][5], i) for i in belts if records[i][1][3] == box[3]]
            else:
                starts = [(a[5], a[2]) for a in arms if a[3] == depot]
            self.assertTrue(starts)
            self.assertEqual(len(starts), len({slot for slot, _ in starts}))
            paths = []
            for _, i in starts:
                self.assertEqual(records[i][2], (item, 0))
                seen, consumers, painted = set(), [], 0
                while i >= 0:
                    self.assertIn(i, belts)
                    self.assertNotIn(i, seen)
                    seen.add(i)
                    p, links, _ = records[i]
                    painted += int(p[4] == 0 and p[2:4] in coats)
                    if i in taps:
                        pose, machine, _ = taps[i]
                        consumers.append((machine[10], pose[3], painted))
                    i = links[2]
                self.assertTrue(consumers)
                paths.append(consumers)
            result.append(paths)
        return result

    def test_iron_command_one_rated_ore_feed_and_one_coater_per_material(self):
        args = ['--research', 'all', '--warpers', 'auto', '--proliferator', '3', '--spray-mode', 'prefer-extra',
                '--spray-delivery', 'auto', '--cap', 'belt1', '--cap', 'sorter1', '--cap', 'assembler1',
                '--cap', 'arc smelter', '--cap', 'chemical plant', '--station', 'box', '--dense',
                '--optimize', 'footprint', '--rate', '360', '--search-budget', '256', 'iron ingot']
        output, log = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(log):
            self.assertEqual(main(args), 0)
        r = generate(1101, 360, **IRON)
        m, = r.modules
        self.assertEqual(m.blueprint, output.getvalue().strip())
        self.assertEqual((m.array_lines, m.count, m.repeat, m.row.capacity), (2, 5, 1, 288))
        self.assertEqual(r.plan.imports, {1001: 288, 1143: Fraction(54, 5)})
        self.assertEqual((r.rate, r.counts[2107], r.counts[2313], r.power_kw), (360, 3, 2, 4914))
        width, height = read_slice(m.blueprint)[0][4:6]
        self.assertLess(width * height, 15 * 16)
        (path,), = self.feeds(r, 1001)
        self.assertEqual(sorted(Counter(y for _, y, _ in path).values()), [2, 3])
        self.assertEqual({(recipe, coats) for recipe, _, coats in path}, {(1, 1)})
        self.assertIn('one Iron Ore requester feeds both rows', log.getvalue())
        self.assertIn('Iron Ingot output belt (360/min)', log.getvalue())
        self.assertIn('Without spray on the same hardware: 300/min', log.getvalue())

    def test_share_at_aggregate_limit_never_above(self):
        for product, ingredient, rate, tier in [('Glass', 1005, 225, 1), ('Steel', 1101, 300, 2)]:
            with self.subTest(product=product):
                opts = IRON | dict(caps=[2000 + tier, 2010 + tier, 2302])
                full = generate(product, rate, **opts)
                self.assertEqual(full.plan.imports[ingredient], tier * 360)
                (path,), = self.feeds(full, ingredient)
                self.assertEqual(len(path), full.counts[2302])
                self.assertTrue(all(n == 1 for _, _, n in path))
                self.assertIn('input belt', report(full))
                excess = generate(product, rate + 1, **opts)
                self.assertEqual(len(self.feeds(excess, ingredient)), 2)
                self.assertEqual(excess.counts[2313], 3)
                self.assertEqual(excess.modules[0].repeat, 1)

    def test_targets_research_and_auxiliary_sources(self):
        locked = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {87})
        for changes, paint in [(dict(spray_target='inputs'), 1), (dict(spray_target='outputs'), 0),
                               (dict(spray_mode='speed'), 1), (dict(proliferator=0), 0),
                               (dict(spray_delivery='belt', latitude=-40), 1),
                               (dict(self_spray=True, latitude=40), 1), (dict(research=locked), 1)]:
            with self.subTest(changes=changes.keys()):
                r = generate('Iron Ingot', 90 if 'research' in changes else 360, icarus_delivery=False,
                             **(IRON | changes))
                (path,), = self.feeds(r, 1001)
                self.assertEqual({n for _, _, n in path}, {paint})
                self.assertEqual(len(path), r.counts[2302])
                if 'research' in changes:
                    self.assertNotIn(2020, r.counts)
                if 'spray_delivery' in changes:
                    self.assertEqual(report(r, combined=True).count('spray belt input ('), 1)
                if 'self_spray' in changes:
                    self.assertEqual(r.counts[2313], 3)

    def test_full_bill_is_used_for_hard_budgets(self):
        bounded = generate('Iron Ingot', budget=91, **(IRON | dict(optimize='throughput')))
        self.assertEqual((bounded.rate, bounded.buildings), (360, 91))
        self.assertEqual(len(self.feeds(bounded, 1001)), 1)
        with self.assertRaisesRegex(ValueError, 'budget'):
            generate('Iron Ingot', 360, budget=90, **IRON)

    def test_one_copper_requester_feeds_two_different_recipes(self):
        # The same shared depot serves imports in a box-fed factory and
        # bot-delivered intermediates behind a station or exposed belts.
        for station in ('box', 'ils', 'pls', 'none'):
            with self.subTest(station=station):
                external = station == 'box'
                r = generate('Processor', 60, station=station, inputs=2 if external else 'raw',
                             intermediates='belt' if external else 'box', search_budget=1, proliferator=3,
                             caps=['belt1', 'sorter1', 'assembler1'], compact='dense', icarus_delivery=False,
                             optimize='footprint' if external else 'power')
                paths, = self.feeds(r, 1104)
                self.assertEqual(len(paths), 2)
                self.assertEqual({(rid, credit) for path in paths for rid, _, credit in path},
                                 {(50, int(external)), (53, int(external))})
                self.assertIn('Shared requester: Copper Ingot feeds 2 cargo belts', report(r))
                self.assertEqual(r.station_flow.returned, 60 if station in ('ils', 'pls') else 0)
                self.assertEqual(1104 in r.plan.imports, external)

    def test_multi_arm_depot_and_budget_fallback(self):
        opts = dict(station='box', inputs=2, optimize='footprint', compact='dense', use='Pile Sorter')
        r = generate('Processor', 60, **opts)
        paths, = self.feeds(r, 1104)
        self.assertEqual(len(paths), 2)
        self.assertNotIn(2020, r.counts)
        # Connecting the two exits can take extra belts. Keep the smaller
        # independent design if the shared geometry exceeds the budget.
        tight = generate('Processor', 60, budget=95, **opts)
        self.assertLessEqual(tight.buildings, 95)
        self.assertEqual(len(self.feeds(tight, 1104)), 2)
