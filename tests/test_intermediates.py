"""Trace cargo across recipe boundaries in the actual exported blueprint."""

from collections import Counter, defaultdict
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction
from io import StringIO
from math import hypot
import unittest

from dsp import RESEARCH, generate
from dsp.cli import main, report
from tests.test_slice_codec import read_slice


WARPER = dict(station='box', inputs=4, rate=60, recipes={1210: 79}, optimize='footprint',
              warpers='auto', proliferator=3, spray_mode='extra', compact='dense', search_budget=256,
              caps=['belt3', 'pile sorter', 'assembler2', 'arc smelter', 'chemical plant'])


class WireChecks:
    def wire(self, result):
        records = read_slice(result.combined_blueprint())[2]
        self.assertEqual(Counter(l[0] for _, l, _ in records), result.counts)
        belts = {i for i, (_, l, _) in enumerate(records) if l[0] in (2001, 2002, 2003)}
        self.assertEqual(len(belts), len({records[i][0][2:5] for i in belts}))
        boxes = Counter()
        coats = {p[2:4] for p, l, _ in records if l[0] == 2313}
        split_out = defaultdict(list)
        pickups = defaultdict(list)
        departures = []
        for i, (p, l, settings) in enumerate(records):
            item, _, dst, src = l[:4]
            if item == 2107:
                boxes[l[11], settings[1]] += 1
                self.assertEqual(settings[0], 2 if result.icarus_delivery else 0)
                self.assertEqual(records[src][1][0], 2101)
                self.assertEqual(records[src][2][0], 26 if settings[1] == 2 else 20)
            elif item in (2011, 2012, 2013, 2014):
                self.assertGreaterEqual(min(src, dst), 0)
                if records[src][1][10]:
                    departures.append((records[src][1][10], l[11], dst))
                if records[dst][1][10]:
                    pickups[src].append(records[dst][1][10])
            elif i in belts:
                if src >= 0 and records[src][1][0] == 2020:
                    split_out[src].append(i)
                if dst in belts:
                    q = records[dst][0]
                    self.assertLess(hypot(p[2] - q[2], p[3] - q[3]), 1.3)
                    self.assertLessEqual(abs(p[4] - q[4]), .51)
        # Follow every product sorter, including every branch of every
        # splitter, and count physical coaters before each consumer pickup.
        flows = defaultdict(set)
        for source, item, first in departures:
            pending, seen = [(first, 0)], set()
            while pending:
                i, paint = pending.pop()
                if i < 0:
                    continue
                self.assertNotIn(i, seen, 'cycle in intermediate belt')
                seen.add(i)
                pose, links, _ = records[i]
                if i in belts:
                    paint += int(pose[4] == 0 and pose[2:4] in coats)
                    for consumer in pickups[i]:
                        flows[item].add((source, consumer, paint))
                    pending.append((links[2], paint))
                elif links[0] == 2020:
                    pending.extend((j, paint) for j in split_out[i])
        return boxes, flows, records


class IntermediateTests(WireChecks, unittest.TestCase):
    def test_four_stage_warper_has_seven_coated_belts_and_no_internal_depots(self):
        r = generate(1210, **WARPER)
        legacy = generate(1210, **WARPER, intermediates='box')
        m, = r.modules
        self.assertEqual(m.design, 'belt')
        self.assertEqual((r.rate, m.row.capacity), (60, 60))
        self.assertEqual(r.plan, legacy.plan)
        self.assertEqual(r.spray_rate, Fraction(2859, 1250))
        self.assertEqual(r.counts[2313], legacy.counts[2313])
        self.assertEqual((legacy.counts[2107], r.counts[2107]), (31, 17))
        self.assertEqual(r.power_kw, legacy.power_kw - 14 * (144 + 18))
        self.assertEqual(m.stages, r.plan.stages)
        boxes, flows, _ = self.wire(r)
        self.assertEqual(flows, {
            1112: {(60, 101, 1)}, 1127: {(104, 101, 1)}, 1209: {(101, 102, 1)},
            1303: {(51, 52, 1)}, 1304: {(38, 52, 1)}, 1305: {(52, 102, 1)}, 6005: {(102, 79, 1)},
        })
        self.assertEqual(set(m.belt_items), flows.keys())
        self.assertEqual({item for item, role in boxes if role == 2}, r.plan.imports.keys())
        self.assertEqual(boxes[1109, 2], 1)  # one Graphite belt feeds both Diamond smelters
        self.assertEqual({item for item, role in boxes if role == 1}, {1210})
        self.assertIn('7 item types by belt, 0 by box', report(r))
        self.assertEqual(generate(1210, **WARPER, intermediates='belt').combined_blueprint(), r.combined_blueprint())

    def test_splitter_fanout_and_research_fallback_are_whole_material_pools(self):
        args = dict(inputs='raw', station='box')
        r = generate('Processor', **args, intermediates='belt')
        boxes, flows, _ = self.wire(r)
        self.assertEqual(flows[1104], {(3, 50, 0), (3, 53, 0)})
        self.assertEqual(r.counts[2020], 1)
        self.assertNotIn((1104, 1), boxes)
        self.assertNotIn((1104, 2), boxes)
        locked = replace(RESEARCH['all'], recipes=RESEARCH['all'].recipes - {87})
        with self.assertRaisesRegex(ValueError, 'Copper Ingot.*Splitter'):
            generate('Processor', **args, research=locked, intermediates='belt')
        partial = generate('Processor', **args, research=locked)
        boxes, flows, _ = self.wire(partial)
        self.assertEqual((boxes[1104, 1], boxes[1104, 2]), (1, 2))
        self.assertNotIn(1104, flows)
        self.assertEqual(flows[1301], {(50, 51, 0)})
        self.assertNotIn(2020, partial.counts)

    def test_spray_is_preserved_on_the_correct_side(self):
        for target in ('inputs', 'outputs', 'both', 'none'):
            with self.subTest(target=target):
                args = dict(inputs=2, station='box', proliferator=3, spray_target=target,
                            compact='dense', caps=['belt2', 'sorter2'], optimize='power')
                r = generate(1301, 60, **args, intermediates='belt')
                plain = generate(1301, 60, **args, intermediates='box')
                self.assertEqual((r.plan, r.spray_rate), (plain.plan, plain.spray_rate))
                boxes, flows, _ = self.wire(r)
                self.assertEqual(flows[1101], {(1, 50, int(target != 'none'))})
                self.assertEqual(flows[1104], {(3, 50, int(target != 'none'))})
                self.assertEqual(r.counts[2020], boxes.total())  # remaining depot supports only
                self.assertFalse(r.counts.keys() & {2013, 2014, 2003, 2103, 2104})

    def test_real_proliferator_ingredient_does_not_steal_canister_supply(self):
        r = generate(1142, 12, inputs=2, station='box', proliferator=1, intermediates='belt')
        boxes, flows, _ = self.wire(r)
        self.assertEqual(flows[1141], {(106, 107, 1)})
        self.assertEqual(boxes[1141, 2], 3)  # one external coater feed per recipe
        self.assertNotIn((1141, 1), boxes)
        self.assertEqual(r.plan.imports[1141], r.spray_rate)

    def test_co_products_preserve_top_up_and_surplus_boxes(self):
        r = generate(1126, 60, inputs=2, station='box', recipes={1123: 32}, imports={1120},
                     proliferator=3, compact='dense', intermediates='belt')
        boxes, flows, records = self.wire(r)
        self.assertEqual(r.plan.imports[1120], 528)
        self.assertEqual((boxes[1120, 2], boxes[1120, 1]), (1, 0))
        self.assertIn((32, 29, 1), flows[1123])
        self.assertEqual(dict(r.plan.stages[-1].spray.precoated)[1120], Fraction(1, 12))
        self.assertIn((0, 0, 0, 1), [p[:4] for _, l, p in records if l[0] == 2020])
        surplus = generate(1607, 1, inputs=3, station='box', search='rows', compact='dense', intermediates='belt')
        boxes, flows, records = self.wire(surplus)
        self.assertGreater(surplus.plan.surplus[1114], 0)
        self.assertEqual((boxes[1114, 1], boxes[1114, 2]), (1, 0))
        self.assertTrue(flows[1114])
        self.assertIn((0, 1, 0, 0), [p[:4] for _, l, p in records if l[0] == 2020])

    def test_retile_when_a_single_common_belt_would_be_overloaded(self):
        r = generate(1103, 720, station='box', inputs=2, intermediates='belt', compact='dense',
                     caps=['belt2', 'sorter2', 'arc smelter'], optimize='footprint', proliferator=3)
        m, = r.modules
        self.assertGreater(m.repeat, 1)
        self.assertLessEqual(m.stage.cycles * 3 / m.repeat, 720)
        self.assertGreaterEqual(m.row.capacity * m.repeat, r.rate)
        boxes, flows, _ = self.wire(r)
        self.assertFalse(any(item == 1101 for item, _ in boxes))
        self.assertEqual(flows[1101], {(1, 63, 1)})

    def test_limits_open_service_belts_and_placement(self):
        r = generate(1210, **WARPER, budget=440, intermediates='belt')
        self.assertLessEqual(r.buildings, 440)
        self.assertGreaterEqual(r.modules[0].row.capacity * r.modules[0].repeat, 60)
        with self.assertRaisesRegex(ValueError, 'Mass Construction'):
            generate(1210, **WARPER, mass_construction=1, intermediates='belt')
        partial = generate(1210, **WARPER, mass_construction=1)
        self.assertTrue(any(m.belt_items for m in partial.modules))
        self.assertTrue(all(len(m.row.buildings) <= 150 for m in partial.modules))
        supplied = generate(1301, inputs=2, station='box', spray_delivery='belt', self_spray=True,
                            proliferator=3, intermediates='belt', icarus_delivery=False, latitude=0)
        self.assertEqual(report(supplied).count('spray belt input'), 3)
        self.assertEqual(report(supplied, combined=True).count('spray belt input'), 3)
        self.wire(supplied)

    def test_cli_box_override_and_validation(self):
        args = ['Circuit Board', '--station', 'box', '--inputs', 'raw', '--combine']
        for mode in ('auto', 'belt', 'box'):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(main([*args, '--intermediates', mode]), 0)
            records = read_slice(out.getvalue().strip())[2]
            boxes = {l[11] for _, l, _ in records if l[0] == 2107}
            self.assertEqual({1101, 1104} <= boxes, mode == 'box')
            self.assertIn(f'Intermediate transport ({mode})', err.getvalue())
        for kw in (dict(station='box', intermediates='bad'), dict(station='ils', intermediates='bad')):
            with self.assertRaisesRegex(ValueError, 'intermediates'):
                generate(1301, inputs=2, **kw)
