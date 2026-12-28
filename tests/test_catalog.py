import unittest
from dataclasses import replace
from fractions import Fraction

from dsp.catalog import (
    ITEMS, MACHINES, MASS_LIMITS, RECIPES, RESEARCH, STATION_MAX_STORAGE, STATION_SLOTS, STATION_STORAGE,
    TECH_IDS, TECHNOLOGIES, Research, item_id,
)


class CatalogTests(unittest.TestCase):
    def test_names_and_ids_round_trip(self):
        for i, name in ITEMS.items():
            self.assertEqual(item_id(name), i)
            self.assertEqual(item_id(str(i)), i)
            self.assertEqual(item_id(i), i)
        self.assertEqual(item_id("  circuit_boards  "), 1301)
        self.assertEqual(item_id("high purity silicon"), 1105)
        self.assertEqual(item_id("assembler Mk 3"), 2305)
        self.assertEqual(item_id("Sorter MK.II"), 2012)
        self.assertEqual(item_id("green science"), 6005)
        self.assertEqual(item_id("ILS"), 2104)
        for invalid in (False, "", 1001.0, "-1001", 999999, "circuit"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                item_id(invalid)

    def test_deterministic_recipes_are_complete_and_consistent(self):
        self.assertEqual(len(ITEMS), 175)
        self.assertEqual(set(RECIPES), set(range(1, 163)) - {115})
        families = {m.kind for m in MACHINES.values()}
        for i, recipe in RECIPES.items():
            self.assertEqual(i, recipe.id)
            self.assertIn(recipe.kind, families)
            self.assertIsInstance(recipe.seconds, Fraction)
            self.assertGreater(recipe.seconds, 0)
            self.assertTrue(recipe.name and recipe.inputs and recipe.outputs)
            for item, count in (*recipe.inputs.items(), *recipe.outputs.items()):
                self.assertIn(item, ITEMS)
                self.assertIs(type(count), int)
                self.assertGreater(count, 0)
        self.assertEqual(RECIPES[2].seconds, Fraction(3, 2))
        self.assertEqual(RECIPES[40].seconds, Fraction(5, 2))
        self.assertEqual(RECIPES[50].outputs, {1301: 2})
        self.assertEqual(RECIPES[51].inputs, {1301: 2, 1302: 2})
        self.assertEqual(RECIPES[93].inputs, {1103: 40, 1106: 40, 1303: 40, 1206: 20})
        self.assertEqual(RECIPES[95].inputs, {2103: 1, 1107: 40, 1206: 20})
        self.assertEqual((RECIPES[102].seconds, RECIPES[102].outputs), (24, {6005: 2}))

    def test_model_ids_and_rates(self):
        for i, machine in MACHINES.items():
            self.assertEqual(i, machine.id)
            self.assertIn(i, ITEMS)
            self.assertIsInstance(machine.speed, Fraction)
            self.assertGreater(machine.model, 0)
            self.assertGreaterEqual(machine.kw, 0)
        self.assertEqual([MACHINES[i].speed for i in range(2001, 2004)], [6, 12, 30])
        self.assertEqual([MACHINES[i].speed for i in range(2011, 2015)],
                         [Fraction(3, 2), 3, 6, Fraction(40, 3)])
        self.assertEqual([MACHINES[i].speed for i in range(2303, 2306)],
                         [Fraction(3, 4), 1, Fraction(3, 2)])
        self.assertEqual([MACHINES[i].model for i in (2201, 2103, 2104, 2315, 2014)],
                         [44, 49, 50, 194, 483])
        self.assertEqual([MACHINES[i].kw for i in (2303, 2304, 2305, 2318)],
                         [270, 540, 1080, 2700])
        self.assertEqual(MACHINES[2310].kw, 12000)
        self.assertEqual(MACHINES[2902].speed, 3)

    def test_station_and_paste_limits(self):
        self.assertEqual(STATION_SLOTS, {"pls": 4, "ils": 5})
        self.assertEqual(STATION_STORAGE, {"pls": 5000, "ils": 10000})
        self.assertEqual(STATION_MAX_STORAGE, {"pls": 10000, "ils": 20000})
        self.assertEqual(MASS_LIMITS, {1: 150, 2: 300, 3: 900, 4: 3600, 5: None, 6: None})
        limits = {name: preset.limit for name, preset in RESEARCH.items()}
        self.assertEqual(limits, {"early": 150, "mid": 900, "late": 3600, "all": None, "all-no-fog-machines": None})

    def test_unlock_progression_and_station_gates(self):
        early, mid, late, full = (RESEARCH[name] for name in ("early", "mid", "late", "all"))
        self.assertTrue(early.machines < mid.machines < late.machines < full.machines)
        self.assertTrue(early.recipes < mid.recipes < late.recipes < full.recipes)
        self.assertEqual(early.machines, {2001, 2011, 2201, 2302, 2303, 2901})
        self.assertIn(97, early.recipes)
        self.assertNotIn(51, early.recipes)
        self.assertTrue({2304, 2003, 2013, 2103} <= mid.machines)
        self.assertNotIn(2104, mid.machines)
        self.assertTrue({2305, 2315, 2104, 2014} <= late.machines)
        self.assertNotIn(2318, late.machines)
        self.assertEqual(full.machines, set(MACHINES))
        self.assertEqual(full.recipes, set(RECIPES))

    def test_all_no_fog_machines_removes_exactly_three_production_unlocks(self):
        full = RESEARCH["all"]
        ordinary = RESEARCH["all-no-fog-machines"]
        self.assertEqual(ordinary, full.without_technologies(1901, 1902, 1903))
        self.assertEqual(ordinary.machines, full.machines - {2902, 2318, 2319})
        self.assertEqual(ordinary.recipes, full.recipes - {153, 154, 155})
        self.assertEqual(ordinary.upgrades, full.upgrades)
        self.assertIsNone(ordinary.limit)
        self.assertTrue({75, 156, 162} <= ordinary.recipes)  # white matrix, strange rod, Dark Fog Lens
        self.assertEqual(ordinary.with_technologies(1901, 1902, 1903), full)

    def test_targeted_technology_overrides(self):
        mid = RESEARCH["mid"]
        self.assertEqual(TECH_IDS[1202], "High-Speed Assembling Processes")
        self.assertEqual(TECH_IDS[1605], "Interstellar Logistics System")
        self.assertEqual(TECHNOLOGIES[TECH_IDS[1604]], (92, 93, 94))
        upgraded = mid.with_technologies("Interstellar Logistics System", "High-Strength Titanium Alloy")
        self.assertEqual(upgraded, mid.with_technologies(1605, "1414"))
        self.assertEqual(upgraded.machines - mid.machines, {2104})
        self.assertEqual(upgraded.recipes - mid.recipes, {66, 95, 96})
        self.assertEqual(upgraded.limit, mid.limit)
        self.assertEqual(upgraded.without_technologies(1605, 1414), mid)
        self.assertNotIn(2304, mid.without_technologies("high-speed assembling processes").machines)
        self.assertNotIn(2003, mid.without_technologies(1604).machines)
        self.assertEqual(mid.with_technologies("Holo Beacon"), mid)
        for name in TECHNOLOGIES:
            self.assertEqual(RESEARCH["all"].without_technologies(name).with_technologies(name),
                             RESEARCH["all"])

    def test_invalid_research_rejected(self):
        with self.assertRaises(ValueError):
            RESEARCH["early"].with_technologies("Not a tech")
        with self.assertRaises(ValueError):
            replace(RESEARCH["mid"], limit=-1)
        with self.assertRaises(ValueError):
            Research(frozenset({99999}), frozenset(), None)
        with self.assertRaises(ValueError):
            replace(RESEARCH["late"], recipes=frozenset({115}))
        for field, ids in (("recipes", {True}), ("recipes", {1.0}), ("recipes", [1, True]),
                           ("machines", [2001.0]), ("machines", ""), ("recipes", 1)):
            with self.subTest(field=field, ids=ids), self.assertRaises(ValueError):
                replace(RESEARCH["all"], **{field: ids})

    def test_research_copies_mutable_id_collections(self):
        machines, recipes = {2303}, [5, 50]
        profile = Research(machines, recipes, 150)
        machines.clear()
        recipes.clear()
        self.assertIs(type(profile.machines), frozenset)
        self.assertIs(type(profile.recipes), frozenset)
        self.assertEqual(profile.machines, {2303})
        self.assertEqual(profile.recipes, {5, 50})
