"""Synthetic DSP prefixes only: no player data or game save is bundled."""

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dsp import Upgrades, dumps_research, generate, generate_science, load_save_research, loads_research
from dsp.cli import main


def _ints(*numbers):
    return struct.pack(f'<{len(numbers)}i', *numbers)


def _save(*, prefs=21, mass=3, speed=8, bad_tech=False):
    """Write nonempty variable-length fields and a deliberately opaque tail."""
    release = {17: 32, 18: 33, 19: 34, 20: 35, 21: 35}[prefs]
    history = {32: 17, 33: 19, 34: 19, 35: 20}[release]
    b = bytearray(b'VFSAVE' + bytes(8))
    b += struct.pack('<i??4iqq', 7, False, True, 0, 10, release, 29000, 1234, 5678)
    b += _ints(5) + b'image'
    account = struct.pack('<iiQ', 0, 1, 123456789) + b'\x81\x01' + b'x' * 129
    b += account + bytes(8) + _ints(13, 23) + account + b'\x06secret'
    b += _ints(10 if release == 35 else 9) + struct.pack('<q4i3i', 0, 0, 10, 32, 25783, 1, 42, 64)
    if release == 35:
        b += _ints(1033)
    b += struct.pack('<if', 1, 1.0) + _ints(2, 3, 4) + b'\1\1\0'
    b += _ints(0) + bytes(36) + struct.pack('<iq', 0, 1234)
    b += _ints(0, 2, 73) + struct.pack('<hhqii', 73, 0, 0, 8, 1) + bytes(601 * 8)
    b += _ints(116, 0, 116, 2, 2) + bytes(16)

    b += _ints(prefs) + bytes(40) + _ints(1, 2, 3, 4)
    if prefs >= 18:
        b += b'\1'
    b += _ints(1, 50, 1) + bytes(7) + _ints(2, 5, 6)
    b += _ints(1, 101) + b'\x06' + '星球'.encode()  # UTF-8 byte length, not character count
    b += _ints(1, 1001, 2, 1, 1101, 1, 4)
    b += struct.pack('<ihh3?hh3?', 1, 0, 3, True, True, False, 0, 1, True, True, True)
    if prefs >= 18:
        b += bytes(9)
    b += bytes(3) + _ints(1, 2) + bytes(3 if prefs >= 18 else 2)
    if prefs >= 21:
        b += _ints(2)
    b += _ints(1, 2, -1) + b'\x03tag' + _ints(1, 1101, -1) + b'\x01a' + _ints(0, 1, 101)
    b += struct.pack('<qqiqi', 1, 2, 3, 4, 5)
    if prefs >= 18:
        b += _ints(1)
    b += _ints(2, 2, 1, 2) + b'\1'
    if prefs >= 19:
        b += b'\1\0'
    if prefs >= 20:
        b += _ints(1, 0, 0)

    # Base recipes, a limited factory, fractionation and one unknown recipe.
    recipes = (1, 2, 3, 4, 5, 6, 50, 8, 9, 10, 45, 51, 55, 56, 84, 85, 86, 93, 110, 115, 162, 99999)
    b += _ints(history, len(recipes), *recipes)
    b += _ints(1, 5201, 1, 2, 1, 4, 1, 4, 1)  # drops, tutorial, feature key and value
    b += _ints(0, 1, 0, 12, 1) + bytes(8)  # journal with one parameter
    techs = {0: False, 1: True, 3306: True, 3904: False}
    for start, last, done in [(2700, 6, mass), (3310, 6, 3), (3700, 6, 4), (3800, 3, 1)]:
        techs.update({start + n: n <= done for n in range(1, last + 1)})
    b += _ints(len(techs))
    for tech, done in techs.items():
        flag = 2 if bad_tech and tech == 3311 else done
        level = tech % 10
        b += struct.pack('<iBiiqqq', tech, flag, level, level, 100 if done else 99, 100, 0)
    b += b'\1' + _ints(3314, 2, 3314, 3802, 3)  # in progress, queue, exploration
    b += _ints((0, 150, 300, 900, 3600, 1048576, 1048576)[mass])
    if history >= 19:
        b += _ints(100)
    b += struct.pack('<ff?iii??', 1.0, 1.0, True, 1, 3, 3, False, True)
    b += struct.pack('<fii', 1.0, 1, 1)
    if history >= 20:
        b += b'\1'
    b += struct.pack('<ffifff?iffifffiii', 1, 1, 5, 1, 1, 1, True, 1, 1, 1, 5, 1, 1, 1, 6, 11, speed + 1)
    b += b'opaque tail'
    struct.pack_into('<q', b, 6, len(b))
    return bytes(b)


class SaveResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.save = Path(tmp.name, 'My game.dsv')
        self.save.write_bytes(_save())

    def cli(self, *args, error=None):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if error:
                with self.assertRaises(SystemExit) as exit_status:
                    main(args)
                self.assertEqual(exit_status.exception.code, 2)
                self.assertEqual(out.getvalue(), '')
                self.assertIn(error, err.getvalue())
            else:
                self.assertEqual(main(args), 0)
        return out.getvalue(), err.getvalue()

    def test_supported_prefixes_only_grant_completed_research(self):
        for prefs in (17, 18, 19, 20, 21):
            with self.subTest(prefs=prefs):
                self.save.write_bytes(_save(prefs=prefs))
                profile = load_save_research(self.save)
                self.assertEqual(profile.limit, 900)
                self.assertEqual(profile.upgrades, Upgrades(3, 1, 4, 8))
                self.assertEqual(profile.machines, {2201, 2901, 2303, 2302, 2001, 2011, 2103, 2314})
                self.assertTrue({110, 115, 162} <= profile.recipes)
                self.assertNotIn(99999, profile.recipes)
                self.assertNotIn(95, profile.recipes)
                self.assertEqual(loads_research(dumps_research(profile)), profile)

    def test_native_exchanger_recipe_unlocks_charge_mode_without_synthetic_id(self):
        self.save.write_bytes(_save().replace(_ints(115, 162, 99999), _ints(115, 162, 77)))
        profile = load_save_research(self.save)
        self.assertIn(2209, profile.machines)
        self.assertNotIn(0, profile.recipes)
        _, report = self.cli('Accumulator (full)', '--rate', '6', '--save', str(self.save), '--format', 'report')
        self.assertIn('Charge mode', report)
        self.assertIn('54 MW of grid surplus', report)

    def test_read_only_and_stops_after_history(self):
        class PrefixOnly(BytesIO):
            def read(self, n=-1):
                if n < 0 or self.tell() + n > len(self.getbuffer()) - len(b'opaque tail'):
                    raise AssertionError('read past research fields')
                return super().read(n)

        with patch.object(Path, 'open', return_value=PrefixOnly(_save())) as opened:
            load_save_research(self.save)
        opened.assert_called_once_with('rb')

    def test_export_and_generation_use_same_research_and_overrides(self):
        source = ('--save', str(self.save))
        raw, err = self.cli(*source, '--export-research')
        self.assertFalse(err)
        self.assertEqual(json.loads(raw)['version'], 2)
        self.assertNotIn('secret', raw)
        self.assertNotIn('123456789', raw)
        saved = self.save.with_suffix('.json')
        saved.write_text(raw, encoding='utf-8')
        options = ('Processor', '--rate', '600')
        blueprint, report = self.cli(*options, *source)
        self.assertTrue(blueprint.startswith('BLUEPRINT:'))
        self.assertIn('PLS', report)
        self.assertEqual((blueprint, report), self.cli(*options, '--research-file', str(saved)))
        self.assertIn('Interstellar Logistics Station (ils, locked)', self.cli(*source, '--list', 'equipment')[0])
        self.cli('Processor', *source, '--station', 'ils', error='locked')
        changed = loads_research(self.cli(*source, '--export-research', '--unlock-tech', '1605',
                                          '--lock-tech', '1604', '--mass-construction', '4',
                                          '--pile-sorter-level', '0')[0])
        self.assertIn(2104, changed.machines)
        self.assertNotIn(2103, changed.machines)
        self.assertEqual((changed.limit, changed.upgrades), (3600, Upgrades(0, 1, 4, 8)))
        self.assertEqual(self.save.read_bytes(), _save())

    def test_research_speed_including_zero_and_science_override(self):
        args = ('--science', '--matrix', 'blue', '--format', 'report', '--save', str(self.save))
        for speed in (0, 8):
            self.save.write_bytes(_save(speed=speed))
            self.assertIn(f'Research Speed L{speed},', self.cli(*args)[1])
            research = loads_research(dumps_research(load_save_research(self.save)))
            self.assertEqual(generate_science('blue', research=research).science.research_speed, speed)
        self.assertIn('Research Speed L2,', self.cli(*args, '--research-speed', '2')[1])

    def test_locked_and_unlimited_blueprints_are_distinct(self):
        for mass in range(7):
            self.save.write_bytes(_save(mass=mass))
            research = loads_research(self.cli('--save', str(self.save), '--export-research')[0])
            self.assertEqual(research.limit, (0, 150, 300, 900, 3600, None, None)[mass])
            if not mass:
                for func, item in [(generate, 'Gear'), (generate_science, 'blue')]:
                    with self.assertRaisesRegex(ValueError, 'Mass Construction I'):
                        func(item, research=research)
                self.assertTrue(self.cli('Gear', '--save', str(self.save), '--mass-construction', '2')[0])

    def test_reject_invalid_profiles_and_ambiguous_sources(self):
        data = json.loads(dumps_research(load_save_research(self.save)))
        for speed in (True, -1, 1.5, '4'):
            data['upgrades']['research_speed'] = speed
            with self.assertRaises(ValueError):
                loads_research(json.dumps(data))
        del data['upgrades']['research_speed']
        with self.assertRaises(ValueError):
            loads_research(json.dumps(data))
        for opts in [('--research-file', 'profile.json'), ('--research', 'all')]:
            self.cli('Gear', '--save', str(self.save), *opts, error='not allowed')
        self.cli('--save', str(self.save.with_name('missing.dsv')), '--export-research', error='missing.dsv')

    def test_bad_or_unsupported_save_does_not_fall_back_to_all(self):
        data = _save()
        truncated = bytearray(data[:-50])
        struct.pack_into('<q', truncated, 6, len(truncated))
        for contents, message in [
            (b'not a save', 'VFSAVE'), (data[:-1], 'length'), (truncated, 'truncated'),
            (data[:14] + _ints(99) + data[18:], 'GameSave version'),
            (data[:28] + _ints(100) + data[32:], 'DSP version'),
            (data[:52] + _ints(-1) + data[56:], 'length'),
            (data.replace(b'\x81\x01xxx', b'\xff' * 5, 1), 'string length'),
            (data.replace(_ints(20, 22, 1, 2, 3), _ints(20, 2**30, 1, 2, 3)), 'collection size'),
            (_save(bad_tech=True), 'technology state'), (_save(speed=-1), 'Research Speed'),
        ]:
            with self.subTest(message=message):
                self.save.write_bytes(contents)
                self.cli('Processor', '--save', str(self.save), error=message)
                self.cli('--save', str(self.save), '--export-research', error=message)
