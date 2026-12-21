import unittest
from dataclasses import replace
from fractions import Fraction as F

from dsp.catalog import MACHINES, RESEARCH, UPGRADE_TITLES
from dsp.proliferation import Spray
from dsp.upgrades import UPGRADE_IDS, Upgrades


class UpgradeTests(unittest.TestCase):
    def test_native_level_limits_and_presets(self):
        self.assertEqual([Upgrades(vertical_construction=n).lab_cap for n in range(7)],
                         [3, 5, 7, 9, 11, 13, 15])
        self.assertEqual([Upgrades(station_stacking=n).station_stack for n in range(4)], [1, 2, 3, 4])
        self.assertEqual([(Upgrades(n).pile_load, Upgrades(n).pile_unload) for n in range(7)],
                         [(2, 1), (2, 2), (3, 2), (3, 3), (4, 3), (4, 4), (4, 4)])
        self.assertEqual({name: r.upgrades for name, r in RESEARCH.items()}, {
            'early': Upgrades(), 'mid': Upgrades(0, 0, 2), 'late': Upgrades(5, 0, 5),
            'all': Upgrades(6, 3, 6), 'all-no-fog-machines': Upgrades(6, 3, 6),
        })
        for fields in ({'pile_sorter': -1}, {'pile_sorter': 7}, {'station_stacking': 4},
                       {'vertical_construction': 7}, {'station_stacking': True}, {'pile_sorter': 1.0}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                Upgrades(**fields)

    def test_independent_research_fields_and_incremental_upgrades(self):
        early = RESEARCH['early']
        custom = early.with_upgrades(pile_sorter=4, station_stacking=2, vertical_construction=3)
        self.assertEqual(custom.machines, early.machines)  # levels do not unlock hardware
        self.assertEqual(custom.recipes, early.recipes)
        self.assertEqual(custom.limit, early.limit)
        self.assertEqual(custom.upgrades, Upgrades(4, 2, 3))
        self.assertEqual(custom, early.with_technologies('3314', 3802, 'Vertical Construction (Lv.3)'))
        self.assertEqual(custom.without_technologies('Pile Sorter Upgrade 2').upgrades, Upgrades(1, 2, 3))
        self.assertEqual(custom.with_technologies(1605).upgrades, custom.upgrades)
        self.assertEqual(custom.with_technologies(1605).without_technologies(1605), custom)
        self.assertEqual(custom.with_upgrades(pile_sorter=0).upgrades, Upgrades(0, 2, 3))
        for i, title in UPGRADE_TITLES.items():
            self.assertEqual(early.with_technologies(i), early.with_technologies(title))
        self.assertEqual(len(UPGRADE_IDS), 15)
        with self.assertRaises(ValueError):
            early.with_technologies(3305)  # legacy Mk.III cargo stacking, not the modern pile sorter
        with self.assertRaises(ValueError):
            replace(early, upgrades={'pile_sorter': 2})

    def test_ordinary_arms_move_existing_piles_only(self):
        u = Upgrades(pile_sorter=6, station_stacking=3)
        belt = MACHINES[2002]
        for i in (2011, 2012, 2013):
            arm = MACHINES[i]
            for reach in range(1, 4):
                for station in ('ils', 'pls', 'none'):
                    h = 4 if station != 'none' else 1
                    self.assertEqual(u.belt_rate(belt, arm, station, True), 12 * h)
                    self.assertEqual(u.sorter_rate(arm, reach, station, True), arm.speed * h / reach)
                    self.assertEqual(u.belt_rate(belt, arm, station, False), 12)
                    self.assertEqual(u.sorter_rate(arm, reach, station, False), arm.speed / reach)
                    self.assertEqual(u.direct_rate(arm, reach), arm.speed / reach)
        self.assertEqual(u.return_rate(MACHINES[2011], 2, 4), 3)
        for reach in (True, 0, 4):
            with self.assertRaises(ValueError):
                u.direct_rate(MACHINES[2011], reach)

    def test_pile_and_station_are_distinct_sources(self):
        belt, pile = MACHINES[2003], MACHINES[2014]
        # No way to obtain four-high station input just by researching pile sorting.
        p = Upgrades(pile_sorter=5)
        self.assertEqual(p.belt_rate(belt, pile, 'ils', True), 30)
        self.assertEqual(p.belt_rate(belt, pile, 'none', False), 120)
        s = Upgrades(station_stacking=3)
        self.assertEqual(s.belt_rate(belt, pile, 'ils', False), 30)
        self.assertEqual(s.belt_rate(belt, pile, 'ils', True), 120)
        self.assertEqual(s.sorter_rate(pile, 2, 'ils', True), F(80, 3))
        self.assertEqual(p.sorter_rate(pile, 1, 'pls', False), F(80, 3))
        self.assertEqual(p.sorter_rate(pile, 2, 'none', False), 16)
        self.assertEqual(Upgrades().sorter_rate(pile, 3, 'none', False), pile.speed / 3)
        ultimate = Upgrades(pile_sorter=6, station_stacking=3)
        for reach in range(1, 4):
            self.assertEqual(ultimate.sorter_rate(pile, reach, 'ils', True), 120)
            self.assertEqual(ultimate.sorter_rate(pile, reach, 'none', False), 120)
            self.assertEqual(ultimate.direct_rate(pile, reach), 120)
            self.assertIsInstance(ultimate.sorter_rate(pile, reach, 'none', False), F)
        self.assertEqual(ultimate.belt_rate(belt, pile, 'none', True), 30)

    def test_coater_draw_follows_the_cargo_not_its_consumable(self):
        u = Upgrades(pile_sorter=3, station_stacking=3)
        counts = {2313: 3, 2014: 1}
        # No self-loop, so three ingredient coaters. Spray canister delivery
        # from ILS/box cannot increase power on unstacked *ingredient* belts.
        s = Spray(3, 'extra', 'ils')
        self.assertEqual(u.spray_power_extra(counts, 'none', s), 0)
        self.assertEqual(u.spray_power_extra(counts, 'pls', s), 3 * 270)
        # With a self-loop only two of the three coaters see ingredient belts.
        for source, height in (('ils', 4), ('pls', 4), ('box', 3), ('belt', 1)):
            spray = replace(s, delivery=source, self_spray=True)
            self.assertEqual(u.spray_stack(MACHINES[2014], source), height)
            for station, ing_height in (('ils', 4), ('none', 1)):
                self.assertEqual(u.spray_power_extra(counts, station, spray),
                                 90 * (2 * (ing_height - 1) + height - 1))
        mixed = replace(s, delivery='box', self_spray=True)
        self.assertEqual(u.spray_power_extra(counts, 'none', mixed, sorter=MACHINES[2011]), 0)
        self.assertEqual(u.spray_power_extra(counts, 'none', mixed, sorter=MACHINES[2014]), 180)
        self.assertEqual(u.spray_power_extra(counts, 'pls', None), 0)

    def test_output_and_supply_coaters_see_their_actual_source_stacks(self):
        u = Upgrades(pile_sorter=3, station_stacking=3)
        ordinary, pile = MACHINES[2011], MACHINES[2014]
        # Three four-high ingredient belts, two product belts and one return
        # loop. The unloading sorter need not match the box extractor.
        counts = {2313: 6, 2011: 3, 2014: 4}
        spray = Spray(3, 'extra', 'box', True, target='both')
        for feed, unload, extra in ((pile, ordinary, 990), (ordinary, pile, 1170),
                                    (pile, pile, 1350), (ordinary, ordinary, 810)):
            with self.subTest(feed=feed.id, unload=unload.id):
                self.assertEqual(u.spray_power_extra(counts, 'ils', spray, sorter=feed,
                                                     output_coaters=2, output_sorter=unload), extra)
        # The four output lines all draw for three-high piles, even though
        # the output-only producer itself receives no crafting benefit.
        output = Spray(3, 'off', 'belt', target='outputs')
        for station in ('none', 'ils'):
            self.assertEqual(u.spray_power_extra({2313: 4}, station, output, sorter=pile,
                                                 output_coaters=4), 720)
            self.assertEqual(u.spray_power_extra({2313: 4}, station, output, sorter=ordinary,
                                                 output_coaters=4), 0)
        self.assertEqual(u.spray_power_extra({}, 'ils', spray), 0)
        for invalid in (-1, True, 6):
            with self.assertRaises(ValueError):
                u.spray_power_extra(counts, 'ils', spray, output_coaters=invalid)
