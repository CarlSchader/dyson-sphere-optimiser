from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from math import atan2, degrees, hypot
import unittest

from dsp.catalog import MACHINES, RECIPES
from dsp.layout import MAX_COUNT, capacity, estimate, lab_options, row
from dsp.proliferation import Spray
from dsp.upgrades import Upgrades


def args(recipe, station="ils", count=1):
    recipe = RECIPES[recipe]
    machine = next(m for m in MACHINES.values() if m.kind == recipe.kind)
    return recipe, machine, MACHINES[2003], MACHINES[2013], station, count


class LayoutTests(unittest.TestCase):
    def test_capacity_in_recipe_cycles_per_minute(self):
        # Two iron per craft: one assembler can craft 90/min, but a single
        # yellow sorter can move only 90 ingots/min; the yellow belt 360.
        equipment = RECIPES[50], MACHINES[2305], MACHINES[2001], MACHINES[2011]
        self.assertEqual(capacity(*equipment, "pls", 1), 45)
        self.assertEqual(capacity(*equipment, "pls", 5), 180)
        # Four-component drone: the fifth belt is three cells out. The arm,
        # not the 3x assembler (45 cycles/min), limits production to 30.
        self.assertEqual(capacity(RECIPES[149], MACHINES[2318], MACHINES[2003],
                                  MACHINES[2011], "none", 1), 30)
        self.assertEqual(capacity(*args(39)), Fraction(3))
        self.assertEqual(capacity(*args(1, count=40)), 1800)

    def test_cargo_stacks_depend_on_which_end_feeds_the_lane(self):
        # Two coal per graphite. A station can stack the coal, but only a
        # researched pile sorter can stack graphite onto its output belt.
        recipe, machine, belt = RECIPES[17], MACHINES[2315], MACHINES[2001]
        level = Upgrades(station_stacking=3, pile_sorter=1)
        for station, sorter, expected in (("none", 2014, 180), ("ils", 2013, 360), ("pls", 2014, 600)):
            tile = row(recipe, machine, belt, MACHINES[sorter], station, 10, upgrades=level)
            self.assertEqual(tile.capacity, expected)
            for b in tile.buildings:
                if b.item in (2103, 2104):
                    self.assertEqual(b.params[328], 4)

    def test_estimates_match_the_actual_bill(self):
        for recipe in RECIPES.values():
            if recipe.inputs.keys() & recipe.outputs.keys() or recipe.kind == 'fractionator':
                continue  # physical recycling loops have their own layout builders
            for station in ("none", "pls", "ils"):
                with self.subTest(recipe=recipe.id, station=station):
                    inputs = args(recipe.id, station, 2)
                    score, built = estimate(*inputs), row(*inputs)
                    self.assertEqual(score.counts, Counter(b.item for b in built.buildings))
                    self.assertEqual((built.width, built.height, built.capacity),
                                     (score.width, score.height, score.capacity))
                    self.assertEqual(built.capacity, capacity(*inputs))
                    self.assertEqual(bool(built.ports), station == "none")

    def test_stationless_coordinates_marked_on_belts(self):
        tile = row(*args(50, "none", 3))
        markers = [b for b in tile.buildings if b.item == 2003 and b.params]
        self.assertEqual(len(markers), 3)
        for b in markers:
            side = "west input" if b.params[0] in RECIPES[50].inputs else "east output"
            self.assertTrue(any(p.startswith(f"{side} ({b.x},{b.y}):") and
                                p.endswith(f"[{b.params[0]}]") for p in tile.ports))
        self.assertEqual(min(b.x for b in tile.buildings), 0)
        self.assertEqual(min(b.y for b in tile.buildings), 0)

    def test_dual_stations_and_matrix_output_ends(self):
        # Five unique cargo types fit in one ILS but require two PLS.
        self.assertEqual(row(*args(10)).counts[2104], 1)
        self.assertEqual(row(*args(10, "pls")).counts[2103], 2)
        tile = row(*args(75, "none", 2))
        self.assertEqual(tile.counts[2013], 14)
        self.assertEqual({p.split()[0] for p in tile.ports if "output" in p}, {"east", "west"})
        with self.assertRaisesRegex(ValueError, "two"):
            row(*args(75, count=3))

    def test_six_socket_assembler_positions(self):
        tile = row(*args(39))
        sockets = {}
        for arm in (b for b in tile.buildings if b.item == 2013):
            if arm.filter_id:
                facility = tile.buildings[arm.input]
                slot, x, y = arm.input_from_slot, arm.x, arm.y
            else:
                facility = tile.buildings[arm.output]
                slot, x, y = arm.output_to_slot, arm.x2, arm.y2
            # Native socket positions in metres, relative to a north-facing assembler.
            sockets[slot] = (round((x - facility.x) * 1.2579, 3),
                             round((y - facility.y) * 1.2579, 3))
        self.assertEqual(sockets, {0: (-1, 1.1), 1: (0, 1.1), 2: (1, 1.1),
                                   6: (1, -1.1), 7: (0, -1.1), 8: (-1, -1.1)})

    def test_every_frame_and_bank_width(self):
        # Includes six-lane routing, asymmetric footprints, rotated refineries,
        # both lab layouts and multi-output machines that need filter sorters.
        for recipe in (1, 66, 5, 50, 7, 10, 39, 16, 23, 24, 40, 74, 104, 9, 75):
            for station in ("none", "pls", "ils"):
                for count in (1, 2 if recipe == 75 else 7):
                    with self.subTest(recipe=recipe, station=station, count=count):
                        tile = row(*args(recipe, station, count))
                        self.check_power_and_spacing(tile)
                        labels = self.trace_belts(tile, RECIPES[recipe])
                        self.check_sorters(tile, labels, RECIPES[recipe], count)

    def check_power_and_spacing(self, tile):
        poles = [b for b in tile.buildings if b.item == 2201]
        for a, b in zip(poles, poles[1:]):
            distance = hypot(a.x - b.x, a.y - b.y) * 1.2579
            self.assertTrue(3.5 <= distance <= 22.5)
        centers = set()
        for b in tile.buildings:
            self.assertTrue(0 <= b.x < tile.width and 0 <= b.y < tile.height)
            if b.item != 2013:
                self.assertNotIn((b.x, b.y), centers)
                centers.add((b.x, b.y))
            if b.item not in (2003, 2201):
                nearest = min(hypot(b.x - p.x, b.y - p.y) for p in poles)
                self.assertLessEqual(nearest * 1.2579, 10.5)

    def trace_belts(self, tile, recipe):
        """Recover every cargo line from directed links, independent of list order."""
        bs = tile.buildings
        belts = {i for i, b in enumerate(bs) if b.item == 2003}
        incoming = Counter(bs[i].output for i in belts if bs[i].output in belts)
        self.assertTrue(all(n == 1 for n in incoming.values()))
        labels = {}
        for start in belts - incoming.keys():
            route = []
            i = start
            while i in belts:
                self.assertNotIn(i, labels)
                labels[i] = None
                route.append(i)
                nxt = bs[i].output
                if nxt in belts:
                    self.assertEqual(bs[i].output_to_slot, 1)
                    self.assertTrue(0.8 < hypot(bs[i].x - bs[nxt].x, bs[i].y - bs[nxt].y) < 1.1)
                i = nxt
            first, last = bs[start], bs[route[-1]]
            signal, = [bs[j].params for j in route if bs[j].params]
            item = signal[0]
            self.assertIn(item, recipe.inputs | recipe.outputs)
            labels.update(dict.fromkeys(route, item))
            if tile.ports:
                self.assertEqual((first.input, last.output), (-1, -1))
                continue
            demand = item in recipe.inputs
            self.assertEqual((first.input >= 0, last.output >= 0), (demand, not demand))
            hub = bs[first.input if demand else last.output]
            self.assertIn(hub.item, (2103, 2104))
            slot = first.input_from_slot if demand else last.output_to_slot
            port = 192 + 4 * slot
            params = hub.params
            self.assertEqual(params[port], 1 if demand else 2)
            if demand:
                self.assertEqual(params[(params[port + 1] - 1) * 6], item)
            self.assertIn((item, 2 if demand else 1), zip(params[:30:6], params[1:30:6]))
            # At zero yaw, the 12 sockets start on the north face at its
            # rightmost position and proceed counterclockwise.
            d, t = 2.1464, (1 - slot % 3) * 0.9985
            dx, dy = ((t, d), (-d, t), (-t, -d), (d, -t))[slot // 3]
            end = first if demand else last
            self.assertAlmostEqual(end.x - hub.x, dx, places=3)
            self.assertAlmostEqual(end.y - hub.y, dy, places=3)
        self.assertEqual(labels.keys(), belts)
        return labels

    def check_sorters(self, tile, labels, recipe, count):
        uses = defaultdict(dict)
        for arm in (b for b in tile.buildings if b.item == 2013):
            demand = arm.input in labels
            machine, belt = (arm.output, arm.input) if demand else (arm.input, arm.output)
            item = labels[belt]
            self.assertIn(item, recipe.inputs if demand else recipe.outputs)
            self.assertEqual(arm.filter_id, 0 if demand else item)
            self.assertEqual((arm.input_to_slot, arm.output_from_slot), (1, 0))
            self.assertEqual(arm.input_from_slot if demand else arm.output_to_slot, -1)
            slot = arm.output_to_slot if demand else arm.input_from_slot
            self.assertNotIn(slot, uses[machine])
            uses[machine][slot] = item
            dx, dy = arm.x2 - arm.x, arm.y2 - arm.y
            self.assertEqual(arm.params, (round(hypot(dx, dy)),))
            self.assertTrue(1 <= arm.params[0] <= 3)
            self.assertEqual(arm.yaw, degrees(atan2(dx, dy)) % 360)
            self.assertEqual(arm.yaw2, arm.yaw)
            node = tile.buildings[belt]
            px, py = (arm.x, arm.y) if demand else (arm.x2, arm.y2)
            self.assertAlmostEqual(py, node.y)
            self.assertLess(abs(px - node.x), 0.5)
            offset = round((px - node.x) * (20 if node.yaw == 90 else -20))
            self.assertEqual(arm.input_offset if demand else arm.output_offset, offset)
        self.assertEqual(len(uses), count)
        for i, sockets in uses.items():
            b = tile.buildings[i]
            self.assertEqual(b.recipe, recipe.id)
            self.assertCountEqual(sockets.values(), recipe.inputs | recipe.outputs)
            if recipe.kind == "lab":
                self.assertEqual(b.params, (1, 0))
            self.assertEqual(b.yaw, 90 if recipe.kind == "refinery" else 0)

    def test_reject_infeasible_requests(self):
        for size in (-1, 0, True, MAX_COUNT + 1):
            with self.assertRaises(ValueError):
                estimate(*args(1, count=size))
        for invalid in (args(1, "auto"), args(58), args(121),
                        (RECIPES[50], *args(1)[1:])):
            with self.assertRaises(ValueError):
                row(*invalid)


class LabStackTests(unittest.TestCase):
    def test_vertical_links_modes_and_ground_only_sorters(self):
        heights = (15, 6)
        for lab in (2901, 2902):
            settings = dict(lab_layers=heights, upgrades=Upgrades(6, 3, 6),
                            spray=Spray(3, "speed", "ils", True))
            inputs = RECIPES[9], MACHINES[lab], MACHINES[2003], MACHINES[2014], "ils", 2
            tile = row(*inputs, **settings)
            score = estimate(*inputs, **settings)
            self.assertEqual(score.counts, Counter(b.item for b in tile.buildings))
            self.assertEqual(score.capacity, tile.capacity)
            self.assertEqual(tile.counts[lab], 21)
            self.assertEqual(tile.counts[2014], 7)  # six production arms and one self-feed
            towers = defaultdict(list)
            for idx, b in enumerate(tile.buildings):
                if b.item == lab:
                    towers[b.x, b.y].append(idx)
                if b.item == 2014:
                    for target in (b.input, b.output):
                        if tile.buildings[target].item == lab:
                            self.assertEqual(tile.buildings[target].z, 0)
            self.assertEqual(tuple(map(len, towers.values())), heights)
            for tower in towers.values():
                for level, idx in enumerate(tower):
                    b = tile.buildings[idx]
                    self.assertEqual((b.recipe, b.params, b.z), (9, (1, 1), 3 * level))
                    self.assertEqual((b.input, b.output), (tower[level - 1] if level else -1, -1))
                    self.assertEqual((b.input_from_slot, b.output_from_slot), (15, 15))
                    self.assertEqual((b.input_to_slot, b.output_to_slot), (14, 14))

    def test_arm_limit_is_local_to_each_tower(self):
        inputs = RECIPES[9], MACHINES[2901], MACHINES[2001], MACHINES[2011]
        level = Upgrades(station_stacking=3, vertical_construction=6)
        # Plain inputs: one Mk.I arm at reach two limits one tower to 45.
        # Four-high station inputs can instead use that arm, leaving the
        # shortest arm for the unstacked output (90). A second tower with
        # only two labs adds 40, not another 90 or spare capacity for tower 1.
        for station, expected in (("none", 85), ("ils", 130)):
            self.assertEqual(capacity(*inputs, station, 2, upgrades=level, lab_layers=(5, 2)), expected)
        tile = row(*inputs, "pls", 1, upgrades=level, lab_layers=(15,))
        arm, = [b for b in tile.buildings if b.item == 2011 and b.filter_id == 6001]
        self.assertEqual((tile.capacity, arm.params), (90, (1,)))

    def test_universe_matrix_has_one_output_belt_per_base(self):
        # Each tower independently fills one unstacked Mk.I output belt.
        level = Upgrades(station_stacking=3, vertical_construction=6)
        inputs = RECIPES[75], MACHINES[2902], MACHINES[2001], MACHINES[2013], "ils", 2
        tile = row(*inputs, upgrades=level, lab_layers=(15, 15), spray=Spray(3, "speed", "ils"))
        self.assertEqual(tile.capacity, 720)
        self.assertEqual(tile.counts[2902], 30)
        self.assertEqual(tile.counts[2013], 14)
        self.assertEqual(tile.counts[2313], 6)

    def test_balanced_options_cover_exhaustive_small_height_choices(self):
        # Every omitted distribution must be dominated by an emitted one,
        # including across the reach limit where a partial final tower helps.
        for recipe, model, level in ((9, 2901, Upgrades()), (18, 2901, Upgrades(1, 2, 1)),
                                     (75, 2902, Upgrades(0, 3, 1))):
            cap = min(4, level.lab_cap)
            setup = RECIPES[recipe], MACHINES[model], MACHINES[2001], MACHINES[2011], "pls"
            candidates = []
            for count in (1, 2, 3):
                options = list(lab_options(*setup, count, upgrades=level, max_lab_height=cap))
                if recipe == 75 and count == 3:
                    self.assertEqual(options, [])
                    continue
                for layers, score in options:
                    self.assertEqual(len(layers), count)
                    self.assertLessEqual(max(layers) - min(layers), 1)
                    self.assertLessEqual(max(layers), cap)
                    actual = estimate(*setup, count, upgrades=level, lab_layers=layers)
                    self.assertEqual(score, actual)
                    candidates.append(score)
                for layers in product(range(1, cap + 1), repeat=count):
                    brute = estimate(*setup, count, upgrades=level, lab_layers=layers)
                    self.assertTrue(any(s.capacity >= brute.capacity and
                                        s.width * s.height <= brute.width * brute.height and
                                        Counter(s.counts) <= Counter(brute.counts)
                                        for s in candidates), (recipe, layers))

    def test_height_validation(self):
        for layers in ((0,), (4,), (True,), (1, 1), [2]):
            with self.subTest(layers=layers), self.assertRaises(ValueError):
                row(*args(9), lab_layers=layers)
        with self.assertRaises(ValueError):
            estimate(*args(1), lab_layers=(1,))
        with self.assertRaises(ValueError):
            list(lab_options(*args(9), max_lab_height=4))
