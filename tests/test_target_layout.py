"""Follow the physical belt graph from each arm to the appropriate coating site."""

from collections import Counter
from fractions import Fraction
from itertools import product
import unittest

from dsp import layout, spatial, Upgrades
from dsp.catalog import MACHINES, RECIPES
from dsp.proliferation import Spray


class TargetLayoutTests(unittest.TestCase):
    def check_paths(self, tile, recipe, spray):
        bs = tile.buildings
        self.assertEqual(Counter(b.item for b in bs), tile.counts)
        belts = {i: b for i, b in enumerate(bs) if b.item == 2003}
        prev = {b.output: i for i, b in belts.items() if b.output in belts}
        positions = {(b.x, b.y, b.z): i for i, b in belts.items()}
        self.assertEqual(len(positions), len(belts))
        coaters = {}
        for c in bs:
            if c.item != 2313:
                continue
            center = positions[c.x, c.y, 0]
            self.assertNotIn(center, coaters)
            coaters[center] = c
            # Yaw determines the upper socket. The lower belt may be reversed.
            side = 1 if c.yaw == 90 else -1
            upper = positions[c.x - side, c.y, 1]
            self.assertIn(bs[upper].yaw, (0, 180))
            direction = 1 if bs[center].yaw == 90 else -1
            i = positions[c.x - 2 * direction, c.y, 0]
            for offset in range(-2, 3):
                self.assertEqual(i, positions[c.x + offset * direction, c.y, 0])
                self.assertEqual(bs[i].yaw, bs[center].yaw)
                i = bs[i].output

        arms = Counter()
        hits = set()
        outputs = set()
        for arm in bs:
            if not 2010 < arm.item < 2020:
                continue
            incoming = bs[arm.output].recipe == recipe.id
            if not incoming and bs[arm.input].recipe != recipe.id:
                continue  # box extractor or self-feed
            # From every pickup walk upstream, from every unload walk downstream.
            # A coater on the wrong side of *any* contact fails this check.
            i = arm.input if incoming else arm.output
            seen = set()
            while i in belts:
                self.assertNotIn(i, seen)
                seen.add(i)
                i = prev.get(i, -1) if incoming else bs[i].output
            item, = [bs[i].params[0] for i in seen if bs[i].params]
            self.assertIn(item, recipe.inputs if incoming else recipe.outputs)
            arms[item] += 1
            local = seen & coaters.keys()
            self.assertEqual(len(local), int(spray.coats(recipe, item)))
            hits.update(local)
            if not incoming:
                self.assertEqual(item, arm.filter_id)
                outputs.update(local)
        bases = sum(b.recipe == recipe.id and b.z == 0 for b in bs)
        self.assertEqual(arms, Counter({i: bases for i in recipe.inputs | recipe.outputs}))
        self.assertEqual(len(outputs), tile.output_coaters)
        self.assertEqual(len(coaters) - len(hits), int(spray.self_spray and bool(hits)))

    def test_all_frames_coater_after_every_unload_including_coproducts(self):
        for rid, station, target in product((1, 9, 16, 32, 39, 74),
                                            ('ils', 'pls', 'none'), ('both', 'outputs')):
            recipe = RECIPES[rid]
            machine = next(m for m in MACHINES.values() if m.kind == recipe.kind)
            spray = Spray(3, 'off' if target == 'outputs' else 'speed', 'pls', True, target=target)
            args = recipe, machine, MACHINES[2003], MACHINES[2014], station, 3
            with self.subTest(recipe=rid, station=station, target=target):
                tile = layout.row(*args, spray=spray)
                score = layout.estimate(*args, spray=spray)
                self.assertEqual(score.counts, tile.counts)
                self.assertEqual(score.output_coaters, len(recipe.outputs))
                self.assertEqual(tile.output_coaters, score.output_coaters)
                if station == 'none':
                    self.assertTrue(all(note.startswith('west ') for note in tile.ports))
                self.check_paths(tile, recipe, spray)

    def test_uneven_lab_towers_use_separate_output_coaters(self):
        recipe = RECIPES[75]
        for station, count in product(('ils', 'pls', 'none'), (1, 2)):
            spray = Spray(3, 'speed', 'belt', target='both')
            tile = layout.row(recipe, MACHINES[2902], MACHINES[2003], MACHINES[2014],
                              station, count, spray=spray, upgrades=Upgrades(6, 3, 6),
                              lab_layers=(15, 7)[:count])
            self.assertEqual(tile.output_coaters, count)
            self.assertEqual(tile.counts[2313], 6 + count)
            if station == 'none':
                sides = {note.split()[0] for note in tile.ports if 'output' in note}
                self.assertEqual(sides, {'west', 'east'} if count == 2 else {'west'})
            self.check_paths(tile, recipe, spray)

    def test_credited_lanes_and_spatial_returns(self):
        recipe = RECIPES[50]
        for station in ('none', 'ils', 'pls'):
            args = recipe, MACHINES[2305], MACHINES[2003], MACHINES[2013], station, 3
            for spray in (Spray(3, 'extra', 'box', True, target='both',
                                precoated=((1101, 1), (1104, Fraction(1, 2)))),
                          Spray(3, 'off', 'belt', target='outputs')):
                self.check_paths(layout.row(*args, spray=spray), recipe, spray)
                scores = spatial.candidates(*args, spray=spray)
                self.assertTrue(scores)
                for i, score in enumerate(scores):
                    tile = spatial.row(*args, i, spray=spray)
                    self.assertEqual(tile.output_coaters, 1)
                    self.assertEqual(tile.output_coaters, score.output_coaters)
                    self.assertEqual(tile.counts, score.counts)
                    self.assertEqual(tile.capacity, score.capacity)
                    self.check_paths(tile, recipe, spray)

    def test_inherited_boost_needs_no_local_equipment_or_priming(self):
        recipe = RECIPES[50]
        spray = Spray(3, 'speed', 'box', True, target='none', precoated=((1101, 1), (1104, 1)))
        args = recipe, MACHINES[2303], MACHINES[2003], MACHINES[2014], 'ils', 1
        plain = layout.row(*args)
        boosted = layout.row(*args, spray=spray)
        self.assertEqual(boosted.capacity, plain.capacity * 2)
        self.assertEqual(boosted.counts, plain.counts)
        for tile in (boosted, spatial.row(*args, 0, spray=spray)):
            self.assertFalse(tile.counts.keys() & {2101, 2107, 2313})
            self.assertEqual(tile.output_coaters, 0)
            self.assertNotIn(spray.item, tile.buildings[0].params[:30:6])
            self.assertEqual(next(b.params for b in tile.buildings if b.recipe), (1,))
            self.check_paths(tile, recipe, spray)

    def test_box_limited_capacity_includes_bonus_product_charges(self):
        args = RECIPES[50], MACHINES[2305], MACHINES[2003], MACHINES[2011], 'ils', 40
        # A Mk.I sorter unloads 90 Mk.I canisters/min from the depot. The
        # assembler consumes 3 ingredients and produces 2.25 boosted boards.
        for target, mode, expected in (('inputs', 'extra', 360), ('outputs', 'off', 540),
                                       ('both', 'extra', Fraction(1440, 7))):
            spray = Spray(1, mode, 'box', target=target)
            self.assertEqual(layout.capacity(*args, spray=spray), expected)
