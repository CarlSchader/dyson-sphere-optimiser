import json
import unittest
from unittest.mock import patch

from dsp import RESEARCH, Research, Upgrades, dumps_research, loads_research


class ProfileTests(unittest.TestCase):
    def test_presets_export_deterministically_without_preset_link(self):
        for name, original in RESEARCH.items():
            with self.subTest(preset=name):
                text = dumps_research(original)
                obj = json.loads(text)
                self.assertEqual(set(obj), {'version', 'machines', 'recipes', 'limit', 'upgrades'})
                self.assertEqual(obj['version'], 1)
                self.assertEqual(obj['machines'], sorted(original.machines))
                self.assertEqual(obj['recipes'], sorted(original.recipes))
                self.assertEqual(obj['limit'], original.limit)
                with patch.dict(RESEARCH, {}, clear=True):
                    restored = loads_research(text)
                self.assertEqual(restored, original)
                self.assertEqual(dumps_research(restored), text)

    def test_exact_state_preserves_independent_equipment_and_custom_limits(self):
        for limit in (None, 1, 578):
            for pile_level in range(7):
                original = Research(frozenset({2302, 2011, 2201, 2001}), frozenset({1, 3}),
                                    limit, Upgrades(pile_level, pile_level % 4, 6 - pile_level))
                obj = json.loads(dumps_research(original))
                obj['machines'].reverse()
                self.assertEqual(loads_research(json.dumps(obj)), original)
        empty = Research(frozenset(), frozenset(), None)
        self.assertEqual(loads_research(dumps_research(empty)), empty)

    def test_compact_overrides_are_resolved_before_export(self):
        for name, preset in RESEARCH.items():
            self.assertEqual(loads_research(json.dumps({'version': 1, 'base': name})), preset)
        profile = loads_research('''{
            "version": 1, "base": "mid",
            "unlock": [1605, "High-Strength Titanium Alloy", 3313, 3802],
            "lock": ["High-Speed Assembling Processes"],
            "mass_construction": 5, "upgrades": {"pile_sorter": 2}
        }''')
        expected = RESEARCH['mid'].with_technologies(1605, 1414).without_technologies(1202)
        self.assertEqual(profile, Research(expected.machines, expected.recipes, None, Upgrades(2, 2, 2)))
        self.assertNotIn(2014, profile.machines)  # upgrade levels do not unlock equipment
        self.assertNotIn('base', json.loads(dumps_research(profile)))
        self.assertEqual(loads_research(dumps_research(profile)), profile)

    def test_requires_every_exact_field_and_all_levels(self):
        data = json.loads(dumps_research(RESEARCH['late']))
        for key in data:
            with self.subTest(key=key), self.assertRaises(ValueError):
                loads_research(json.dumps({k: v for k, v in data.items() if k != key}))
        for key in data['upgrades']:
            partial = {k: v for k, v in data['upgrades'].items() if k != key}
            with self.subTest(key=key), self.assertRaises(ValueError):
                loads_research(json.dumps(data | {'upgrades': partial}))

    def test_invalid_json_versions_and_duplicates(self):
        for text in ('', '[', '[]', 'null', '{}', None, b'{}',
                     '{"version":1,"version":1,"base":"mid"}',
                     '{"version":1,"base":"mid","upgrades":{"pile_sorter":1,"pile_sorter":2}}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                loads_research(text)
        for version in (None, True, 1.0, '1', 2, -1):
            with self.subTest(version=version), self.assertRaises(ValueError):
                loads_research(json.dumps({'version': version, 'base': 'early'}))

    def test_invalid_exact_state(self):
        data = json.loads(dumps_research(RESEARCH['late']))
        for changes in [
            {'base': 'late'}, {'include': []}, {'unlock': [1605]}, {'machines': [1001]},
            {'machines': [2001, 2001]}, {'machines': '2001'}, {'recipes': [99999]},
            {'recipes': [1, 1]}, {'recipes': [True]}, {'recipes': [1.0]}, {'recipes': ['1']},
            {'recipes': [[]]}, {'recipes': None}, {'limit': False}, {'limit': 0}, {'limit': 1.5},
            {'upgrades': data['upgrades'] | {'typo': 1}},
            {'upgrades': data['upgrades'] | {'station_stacking': 4}},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                loads_research(json.dumps(data | changes))
        with self.assertRaises(ValueError):
            dumps_research(Research(frozenset(), frozenset({True}), None))
        with self.assertRaises(ValueError):
            dumps_research(data)

    def test_duplicate_technology_aliases_and_cross_action_conflicts(self):
        base = {'version': 1, 'base': 'mid'}
        for edits in [
            {'unlock': [1202, 'High-Speed Assembling']}, {'lock': [1605, '1605']},
            {'unlock': [3313, 'Pile Sorter Upgrade Lv.3']},
            {'unlock': [1605], 'lock': ['Interstellar Logistics System']},
        ]:
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, 'duplicate or conflicting'):
                loads_research(json.dumps(base | edits))

    def test_invalid_compact_state(self):
        base = {'version': 1, 'base': 'mid'}
        for changes in [
            {'base': 'not a preset'}, {'base': {}}, {'limit': 900}, {'mass_construction': 7},
            {'mass_construction': True}, {'unlock': 1605}, {'unlock': [True]}, {'lock': [{}]},
            {'lock': ['unknown']}, {'unlock': [999999]}, {'unlock': [1202, 1202]},
            {'upgrades': []}, {'upgrades': {'pile_sorter': None}}, {'upgrades': {'unknown': 1}},
            {'upgrades': {'vertical_construction': False}}, {'upgrades': {'station_stacking': -1}},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                loads_research(json.dumps(base | changes))
