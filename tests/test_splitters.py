import base64
import gzip
import struct
import unittest

from dsp.catalog import AUX_MACHINES, MACHINES, RECIPES, RESEARCH
from dsp.codec import encode
from dsp.splitters import mouth, splitter
from dsp.stations import station_params
from dsp.wiring import emit_belt


class SplitterTests(unittest.TestCase):
    def test_auxiliary_gate_is_crafting_recipe_not_equipment_tier(self):
        part = AUX_MACHINES[2020]
        self.assertEqual((part.kind, part.model, part.kw), ('splitter', 38, 0))
        self.assertEqual(RECIPES[87].outputs, {2020: 1})
        self.assertNotIn(part.id, RESEARCH['all'].machines)
        early = RESEARCH['early']
        self.assertNotIn(87, early.recipes)
        self.assertIn(87, early.with_technologies(1602).recipes)
        self.assertNotIn(87, RESEARCH['all'].without_technologies(1602).recipes)

    def test_clockwise_ports_start_north_and_keep_fractional_poses(self):
        for port, (dx, dy) in enumerate(((0, 1), (1, 0), (0, -1), (-1, 0))):
            near, far = mouth((7, 4), port)
            self.assertEqual(near, (7 + dx * .19875, 4 + dy * .19875, .0001))
            self.assertEqual(far, (7 + dx * 1.0732, 4 + dy * 1.0732, .0034))
            self.assertEqual(splitter(7, 4, priority_output=port).params.index(1), port)
            self.assertEqual(splitter(7, 4, priority_input=port).params.index(1), port)

    def test_wire_priority_split_and_seed_merger_have_separate_roles(self):
        # Feed the gross output into the upper E port, return via S -> N,
        # and join startup cargo from the west only on the second splitter.
        upper, lower = (5, 5), (5, 2)
        buildings = [splitter(*upper, priority_output=2), splitter(*lower, priority_input=0)]
        belt = MACHINES[2003]
        gross = emit_belt(buildings, belt, [(7, 5, 0), *reversed(mouth(upper, 1))])
        buildings[-1].output, buildings[-1].output_to_slot = 0, 1
        export = emit_belt(buildings, belt, [*mouth(upper, 3), (3, 5, 0)])
        buildings[export].input, buildings[export].input_from_slot = 0, 3
        bridge = emit_belt(buildings, belt, [*mouth(upper, 2), *reversed(mouth(lower, 0))])
        buildings[bridge].input, buildings[bridge].input_from_slot = 0, 2
        buildings[-1].output, buildings[-1].output_to_slot = 1, 0
        starter = emit_belt(buildings, belt, [(3, 2, 0), *reversed(mouth(lower, 3))])
        buildings[-1].output, buildings[-1].output_to_slot = 1, 3
        recycle = emit_belt(buildings, belt, [*mouth(lower, 1), (7, 2, 0)])
        buildings[recycle].input, buildings[recycle].input_from_slot = 1, 1

        text = encode(buildings, 'Priority and seed', 1120)
        payload = gzip.decompress(base64.b64decode(text.split('"')[1]))
        offset = 47
        incoming, outgoing, flags = {}, {}, {}
        for index in range(struct.unpack_from('<i', payload, 43)[0]):
            item, model, out, src, to_slot, from_slot, own_out, own_in = struct.unpack_from(
                '<2h2i4b', payload, offset + 37)
            filter_id, count = struct.unpack_from('<hh', payload, offset + 57)
            if item == 2020:
                self.assertEqual((model, out, src, filter_id), (38, -1, -1, 0))
                self.assertEqual((to_slot, from_slot, own_out, own_in), (14, 15, 15, 14))
                self.assertEqual(count, 6)
                flags[index] = struct.unpack_from('<6i', payload, offset + 61)
            if out in flags:
                incoming[out, to_slot] = index
            if src in flags:
                outgoing[src, from_slot] = index
            offset += 61 + 4 * count
        self.assertEqual(flags, {0: (0, 0, 1, 0, 0, 0), 1: (1, 0, 0, 0, 0, 0)})
        self.assertEqual(incoming, {(0, 1): gross + 2, (1, 0): bridge + 3, (1, 3): starter + 2})
        self.assertEqual(outgoing, {(0, 2): bridge, (0, 3): export, (1, 1): recycle})
        self.assertEqual(len(payload), offset)

    def test_seed_port_draws_from_the_single_supply_slot(self):
        for kind in ('pls', 'ils'):
            params = station_params(kind, [1114], [1120, 1109], {9: 1120, 10: 0})
            self.assertEqual(params[:30:6].count(1120), 1)
            self.assertEqual(params[6:9], (1120, 1, int(kind == 'ils')))
            self.assertEqual(params[228:236], (1, 2, 0, 0, 2, 0, 0, 0))

    def test_bad_priorities(self):
        for invalid in (-1, 4, 'north', True, 2.0):
            with self.subTest(port=invalid):
                with self.assertRaises(ValueError):
                    splitter(0, 0, priority_input=invalid)
                with self.assertRaises(ValueError):
                    splitter(0, 0, priority_output=invalid)
                with self.assertRaises(ValueError):
                    mouth((0, 0), invalid)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            splitter(0, 0, priority_output=0, priority_input=0)
