"""End-to-end research upgrade controls, physical stamps and reported costs."""

import unittest
from dataclasses import replace
from fractions import Fraction

from dsp import generate
from dsp.catalog import AUX_MACHINES, MACHINES


class UpgradeSearchTests(unittest.TestCase):
    def test_input_and_output_belt_stacks_are_independent(self):
        # A Mk.I belt carries 360 single cargo/min. Both ends need a way to
        # form stacks for one row to handle 1200/min, not just the input hub.
        args = dict(use=[2001, 2014, 2315], station_stacking=3)
        low = generate("Iron Ingot", 1200, pile_sorter_level=0, **args)
        high = generate("Iron Ingot", 1200, pile_sorter_level=5, **args)
        manual = generate("Iron Ingot", 1200, pile_sorter_level=5, station="none", **args)
        self.assertLessEqual(low.modules[0].row.capacity, 360)
        self.assertLessEqual(manual.modules[0].row.capacity, 360)
        self.assertEqual(high.modules[0].repeat, 1)
        self.assertGreaterEqual(high.modules[0].row.capacity, 1200)
        self.assertLess(high.buildings, low.buildings)
        hub, = [b for b in high.modules[0].row.buildings if b.item == 2104]
        self.assertEqual(hub.params[328], 4)

    def test_overrides_do_not_grant_equipment(self):
        for kwargs in (dict(pile_sorter_level=7), dict(station_stacking=True),
                       dict(vertical_construction=-1), dict(vertical_construction=0, max_lab_height=4),
                       dict(max_lab_height=0), dict(max_lab_height=1.5)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                generate("Blue Matrix", **kwargs)
        with self.assertRaisesRegex(ValueError, "locked"):
            generate("Gear", research="early", pile_sorter_level=6, use=2014)

    def test_balanced_uneven_towers_count_real_labs(self):
        args = dict(vertical_construction=1, use=2901)
        tall = generate("Blue Matrix", 140, **args)
        flat = generate("Blue Matrix", 140, max_lab_height=1, **args)
        module, = tall.modules
        self.assertEqual(sorted(module.lab_layers), [3, 4])
        self.assertEqual(module.count, 7)
        self.assertEqual(tall.counts[2901], 7)
        self.assertLess(tall.buildings, flat.buildings)
        self.assertEqual(flat.modules[0].lab_layers, (1,) * 7)
        records = module.row.buildings
        upper = [b for b in records if b.item == 2901 and b.z > 0]
        self.assertEqual(len(upper), 5)
        for b in upper:
            self.assertGreaterEqual(b.input, 0)
            below = records[b.input]
            self.assertEqual((below.x, below.y, below.z + 3), (b.x, b.y, b.z))
        self.assertEqual(tall.power_kw, sum(MACHINES[i].kw * n for i, n in tall.counts.items()))
        # A high tower must not count as one building for either limit.
        with self.assertRaisesRegex(ValueError, "budget"):
            generate("Blue Matrix", 140, budget=tall.buildings - 1, **args)
        restricted = replace(tall.research, limit=tall.buildings - 1)
        split = generate("Blue Matrix", 140, research=restricted, **args)
        self.assertGreater(split.modules[0].repeat, 1)
        self.assertLess(len(split.modules[0].row.buildings), tall.buildings)

    def test_vertical_limit_and_ground_arm_bottleneck(self):
        args = dict(research="all", station="ils", use=[2901, 2011], vertical_construction=6)
        unstacked = generate("Universe Matrix", 60, station_stacking=0, **args)
        stacked = generate("Universe Matrix", 60, station_stacking=1, **args)
        module, = stacked.modules
        self.assertEqual(module.lab_layers, (15,))
        self.assertEqual(module.repeat, 1)
        self.assertEqual(module.row.capacity, 60)
        self.assertEqual(stacked.counts[2011], 7)  # one ground-level arm set
        self.assertGreater(unstacked.counts[2011], stacked.counts[2011])

    def test_stacked_coater_power_and_all_layer_machine_penalty(self):
        result = generate("Blue Matrix", 120, use=2901, proliferator=3, spray_mode="speed",
                          spray_target="inputs", station_stacking=3, vertical_construction=1)
        self.assertEqual(result.counts[2901], 3)
        self.assertEqual(result.counts[2313], 2)
        self.assertEqual(result.spray_rate, 4)
        machines = MACHINES | AUX_MACHINES
        base = sum(machines[i].kw * n for i, n in result.counts.items())
        extra_machine_kw = 3 * MACHINES[2901].kw * Fraction(3, 2)
        extra_coater_kw = 2 * 90 * 3  # base includes 90 per coater already
        self.assertEqual(result.power_kw, base + extra_machine_kw + extra_coater_kw)
