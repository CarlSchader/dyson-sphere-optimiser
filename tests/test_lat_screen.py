"""Necessary array prefilter vs the full, independently materialized fit."""

import unittest
from itertools import islice
from unittest.mock import patch

from dsp import RESEARCH, arrays, lat_layout
from dsp.catalog import MACHINES, RECIPES
from dsp.lat_screen import may_fit_array
from dsp.planet import latitude
from dsp.proliferation import Spray


def proposals(recipe, machine, spray=None, warpers='auto', station='ils'):
    return arrays.candidates(RECIPES[recipe], MACHINES[machine], MACHINES[2003], MACHINES[2014], station,
                             upgrades=RESEARCH['all-no-fog-machines'].upgrades, spray=spray, warpers=warpers)


class LatitudeScreenTests(unittest.TestCase):
    def test_does_not_expand_long_arms_or_reject_unknown_geometry(self):
        location = latitude(60)
        self.assertTrue(may_fit_array(None, location))
        self.assertTrue(may_fit_array(object(), location))
        tested = 0
        short = None
        with patch.object(arrays.Candidate, 'row', side_effect=AssertionError('materialized a row')):
            for source in ('ils', 'belt', 'box'):
                for mode in ('extra', 'speed'):
                    paint = Spray(3, mode, source, target='both')
                    for candidate in proposals(51, 2305, paint):
                        if candidate.estimate.counts[2104] == 1:
                            # Short box feeds can now clear the southern boundary
                            # at row 167, but the old tall service runs cannot.
                            if may_fit_array(candidate, location):
                                self.assertEqual(source, 'box')
                                self.assertLessEqual(candidate.arms, 2)
                                if candidate.arms == 2:
                                    short = candidate
                            else:
                                tested += 1
        self.assertGreater(tested, 1000)
        self.assertIsNotNone(short)
        lat_layout.fit_centered(short.row(), location)

    def test_true_width_not_station_pitch_and_reserved_margins(self):
        # A repeat pitch is not the occupied selection. A one-arm station
        # fitting this narrow band must not be rejected by a margin check.
        small = next(proposals(51, 2305))
        here = latitude(60)
        self.assertGreater(small.estimate.height, here.max_row - here.min_row + 1)
        self.assertTrue(may_fit_array(small, here))
        lat_layout.fit_centered(small.row(), here)
        long = max((c for c in proposals(51, 2305) if c.arms == 2), key=lambda c: c.estimate.width)
        self.assertFalse(may_fit_array(long, here))
        with self.assertRaises(ValueError):
            lat_layout.fit_centered(long.row(), here)

    def test_no_legal_materialized_stamp_is_filtered(self):
        allowed = rejected = 0
        # Exercise fanout extremes, rotated western banks, short odd counts,
        # towers, duplicate lanes, dedicated hubs, self-feeds and both box types.
        cases = ((1, 2315, None, 'box', 'ils'),
                 (28, 2305, Spray(3, 'extra', 'belt', target='both'), 'auto', 'ils'),
                 (28, 2305, Spray(3, 'speed', 'ils', target='both'), 'box', 'ils'),
                 (51, 2305, Spray(3, 'off', 'box', target='outputs'), 'belt', 'ils'),
                 (51, 2305, Spray(3, 'extra', 'ils', True), 'box', 'pls'),
                 (16, 2308, Spray(3, 'speed', 'pls'), 'none', 'pls'),
                 (32, 2317, Spray(3, 'extra', 'box', True), 'auto', 'ils'),
                 (9, 2901, None, 'none', 'pls'))
        for rid, machine, spray, service, station in cases:
            samples = list(islice(proposals(rid, machine, spray, service, station), 16))
            self.assertTrue(samples, rid)
            for candidate in samples:
                row = candidate.row()
                for degree in (-60, -40, -28.8, 0, 39, 40, 51, 60):
                    target = latitude(degree)
                    possible = may_fit_array(candidate, target)
                    try:
                        lat_layout.fit_centered(row, target)
                    except ValueError:
                        rejected += not possible  # false positives are allowed
                    else:
                        self.assertTrue(possible, (rid, degree, candidate.count, candidate.arms, service))
                        allowed += 1
        self.assertGreater(allowed, 100)
        self.assertGreater(rejected, 100)
