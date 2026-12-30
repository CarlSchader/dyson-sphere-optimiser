"""Hardware limits of the selected stamps, without another optimization."""

import unittest

from dsp import RESEARCH, generate, generate_sail, generate_science
from dsp.capacity_report import lines
from dsp.cli import report


class CapacityReportTests(unittest.TestCase):
    def test_spatial_uses_scheduled_rate_for_savings_not_installed_capacity(self):
        r = generate('Circuit Board', 600, proliferator=3)
        self.assertEqual(r.modules[0].design, 'spatial')
        text = report(r)
        self.assertIn('Circuit Board capacity: 900/min', text)
        self.assertIn('Bottleneck at capacity: machine speed.', text)
        self.assertIn('720/min capacity (+180/min with spray)', text)
        self.assertIn('Saves Iron Ingot 120/min, Copper Ingot 60/min', text)

    def test_real_depot_sorters_across_repeats(self):
        r = generate('Iron Ingot', 180, station='box', use='sorter1', proliferator=3,
                     research=RESEARCH['all'].without_technologies(1602))
        self.assertEqual(r.modules[0].repeat, 2)
        text = report(r)
        self.assertIn('Iron Ingot output depot sorters (2 × 90/min)', text)
        self.assertIn('Iron Ingot output sorters (2 × 90/min)', text)
        self.assertIn('Iron Ingot capacity: 180/min; machines alone: 300/min', text)
        self.assertIn('Saves Iron Ore 36/min', text)

    def test_speedup_and_split_belts(self):
        r = generate('Titanium Ingot', optimize='throughput', max_stations=1,
                     proliferator=3, spray_mode='speed', compact=True)
        text = report(r)
        self.assertIn('Titanium Ore input belts (8 × 7200/min)', text)
        self.assertIn('Titanium Ingot output belts (4 × 7200/min)', text)
        self.assertIn('14400/min capacity (+14400/min with spray)', text)
        self.assertIn('+100% machine speed; unchanged ingredients per product', text)
        self.assertNotIn('Saves ', text)

    def test_tied_spray_extractor_and_machine_unload(self):
        r = generate('Iron Ingot', 540, proliferator=1, spray_mode='speed', spray_delivery='box',
                     use=2011, search='rows')
        text = report(r)
        self.assertIn('proliferator feed (90/min)', text)
        self.assertIn('Iron Ingot output sorters (6 × 90/min)', text)
        self.assertIn('540/min capacity (unchanged)', text)

    def test_labs_count_layers_and_not_extra_sorter_sets(self):
        r = generate('Blue Matrix', 240, proliferator=3, search='rows', use=2901, max_lab_height=5)
        m, = r.modules
        self.assertEqual(m.lab_layers, (5, 5))
        text = report(r)
        self.assertIn('Electromagnetic Matrix capacity: 250/min', text)
        self.assertIn('200/min capacity (+50/min with spray)', text)
        self.assertIn('Saves Magnetic Coil 48/min, Circuit Board 48/min', text)

    def test_no_false_bonus_for_uncoated_or_output_only_and_special_modes(self):
        for r in [generate('Iron Ingot', 60), generate('Gear', 60, proliferator=3, spray_target='outputs'),
                  generate_sail(120, proliferator=3), generate_science('blue', 60, proliferator=3),
                  generate('Critical Photon', 120, proliferator=3)]:
            with self.subTest(product=r.product):
                text = report(r)
                self.assertNotIn('Without spray on the same hardware', text)
                self.assertNotIn('Saves ', text)

    def test_coated_intermediate_uses_local_savings_without_extra_spray(self):
        r = generate('Circuit Board', 500, inputs='raw', spray_target='outputs',
                     spray_recipes=[1, 3], proliferator=3, search='rows')
        m = r.modules[-1]
        self.assertEqual(m.stage.spray_rate, 0)
        self.assertIn('Saves Iron Ingot 100/min, Copper Ingot 50/min', '\n'.join(lines(m, r)))
