from collections import Counter, defaultdict
from math import hypot
import unittest

from dsp import array_lines, folds
from dsp.catalog import MACHINES, RECIPES
from dsp.proliferation import Spray
from dsp.upgrades import Upgrades
from dsp.wiring import belt_path


def arm(recipe, machine, count, lanes):
    choices = array_lines.options(RECIPES[recipe], MACHINES[machine], MACHINES[2003],
                                  MACHINES[2014], "ils", upgrades=Upgrades(6, 3, 6),
                                  spray=Spray(3, "extra", "belt"))
    return next(line for line in choices if line.count == count and len(line.items) == lanes)


def stamp(line, paths, turn, direction=1):
    buildings = []
    indices = []
    contacts = {}
    for j, (item, path) in enumerate(zip(line.items, paths, strict=True)):
        demand = item in line._recipe.inputs
        points = [(direction * u, direction * v, 0) for u, v in path]
        if not demand:
            points.reverse()
        first, _ = belt_path(buildings, MACHINES[2003], points, item, demand)
        chain = tuple(range(first, first + len(path)))
        ids = chain if demand else chain[::-1]
        contacts.update((idx, (j, i)) for i, idx in enumerate(ids))
        indices.append(ids if turn else dict(enumerate(ids)))
    (turn or line).append_to(buildings, 0, 0, direction, tuple(indices))
    return buildings, contacts


class FoldTests(unittest.TestCase):
    def test_three_pass_four_lane_arm(self):
        line = arm(28, 2305, 27, 4)
        turn = folds.fold(line, 3)
        self.assertEqual(turn.runs, (9, 9, 9))
        self.assertEqual((turn.left, turn.right, turn.bottom, turn.top), (0, 43, -3, 18))
        self.assertEqual(turn.counts[2305], 27)
        self.assertEqual(turn.counts[2014], 108)
        self.assertEqual([len(p) for p in turn.paths], [130] * 4)
        bs, _ = stamp(line, turn.paths, turn)
        poses = Counter((b.y, b.yaw) for b in bs if b.item == 2305)
        self.assertEqual(poses, {(0, 0): 9, (7, 180): 9, (14, 0): 9})

    def test_preserve_contacts_and_caps_across_even_and_odd_passes(self):
        # One- and two-sided banks, including repeated input/output duties.
        for recipe, machine, count, lanes in ((28, 2305, 27, 4), (66, 2319, 17, 4),
                                              (51, 2318, 33, 3), (5, 2305, 24, 2),
                                              (17, 2319, 29, 3), (1, 2319, 18, 2),
                                              (1, 2319, 23, 3)):
            line = arm(recipe, machine, count, lanes)
            straight = tuple(tuple((x, y) for x in range(end + 1))
                             for end, y in zip(line.ends, line.ys))
            expected = self.contact_profile(*stamp(line, straight, None), line)
            for sign in (1, -1):
                for turn in folds.options(line, sign=sign):
                    with self.subTest(recipe=recipe, sign=sign, runs=turn.runs):
                        self.assertEqual(sum(turn.runs), count)
                        self.check_paths(line, turn)
                        bs, contacts = stamp(line, turn.paths, turn, direction=-sign)
                        actual = Counter(b.item for b in bs if b.item != 2003)
                        self.assertEqual(actual, turn.counts)
                        self.assertEqual(self.contact_profile(bs, contacts, line), expected)
                        self.assert_power(bs)
                        # The last contact may need one extra subcell-support
                        # node, but no line runs past unused end machines.
                        touched = {contacts[b.input if b.input in contacts else b.output]
                                   for b in bs if b.item == 2014}
                        for j, path in enumerate(turn.paths):
                            self.assertGreaterEqual(max(i for lane, i in touched if lane == j),
                                                    len(path) - 2)

    def check_paths(self, line, turn):
        occupied = set(turn.towers)
        self.assertEqual(len(occupied), len(turn.towers))
        for y, path in zip(line.ys, turn.paths, strict=True):
            self.assertEqual(path[0], (0, y))
            self.assertEqual(path[1], (1, y))
            self.assertEqual(len(set(path)), len(path))
            self.assertTrue(occupied.isdisjoint(path))
            occupied.update(path)
            for (x0, y0), (x1, y1) in zip(path, path[1:]):
                self.assertEqual(abs(x0 - x1) + abs(y0 - y1), 1)
        self.assertTrue(all(turn.left <= x < turn.right and turn.bottom <= y < turn.top
                            for x, y in occupied))

    def contact_profile(self, buildings, contacts, line):
        # Recover physical paths independently. Identical per-machine
        # sockets, spans and lane membership imply identical arm rate limits.
        uses = defaultdict(list)
        for b in buildings:
            if b.item != 2014:
                continue
            incoming = b.input in contacts
            machine, belt = (b.output, b.input) if incoming else (b.input, b.output)
            lane, _ = contacts[belt]
            item = line.items[lane]
            self.assertEqual(incoming, item in line._recipe.inputs)
            self.assertEqual(b.filter_id, 0 if incoming else item)
            slot = b.output_to_slot if incoming else b.input_from_slot
            node = buildings[belt]
            self.assertIn(node.yaw, (90, 270))
            self.assertEqual(b.params, (round(abs(b.y - b.y2)),))
            offset = round((b.x - node.x) * (20 if node.yaw == 90 else -20))
            self.assertEqual(offset, b.input_offset if incoming else b.output_offset)
            uses[machine].append((lane, slot, b.params))
        self.assertEqual(len(uses), line.count)
        return [tuple(sorted(v)) for v in uses.values()]

    def assert_power(self, buildings):
        poles = [b for b in buildings if b.item == 2201]
        for a, b in zip(poles, poles[1:]):
            self.assertTrue(3 <= hypot(a.x - b.x, a.y - b.y) <= 17)
        for b in buildings:
            if b.item != 2003:
                self.assertLessEqual(min(hypot(b.x - p.x, b.y - p.y) for p in poles), 8.34)

    def test_invalid_or_unsupported_arms(self):
        line = arm(28, 2305, 4, 4)
        for n in (True, 0, 5):
            with self.assertRaises(ValueError):
                folds.fold(line, n)
        with self.assertRaises(ValueError):
            folds.fold(line, 2, sign=0)
        self.assertEqual(list(folds.options(arm(9, 2901, 3, 3))), [])
