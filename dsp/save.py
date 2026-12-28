"""Read the research prefix of a vanilla DSP .dsv, not the galaxy or factories.

The file is a sequence of versioned, little-endian records, not a container
with a history offset. Walk the prefix in order and reject unknown layouts.
See docs/profiles.md for the format references and supported versions.
"""

from pathlib import Path
import struct
from typing import BinaryIO

from .catalog import MASS_LIMITS, RECIPES, Research, _BASE, _equipment
from .upgrades import UPGRADE_IDS, Upgrades

# Real saves can exceed a gigabyte. Only the screenshot, achievement samples
# and small UI/history collections should precede the end of this read.
_MAX_PREFIX = 64 * 1024 * 1024
_MAX_ENTRIES = 65_536
_TECH = struct.Struct('<iBiiqqq')  # ID, unlocked, current/max level, hashes, cost, tick


class _Reader:
    def __init__(self, file: BinaryIO):
        self.file = file
        self.size = file.seek(0, 2)
        file.seek(0)

    def _check_length(self, length: int) -> None:
        end = self.file.tell() + length
        if length < 0 or end > _MAX_PREFIX:
            raise ValueError('invalid length in save prefix')
        if end > self.size:
            raise ValueError('truncated save')

    def read(self, length: int) -> bytes:
        self._check_length(length)
        data = self.file.read(length)
        if len(data) != length:
            raise ValueError('truncated save')
        return data

    def skip(self, length: int) -> None:
        self._check_length(length)
        self.file.seek(length, 1)

    def integer(self) -> int:
        return int.from_bytes(self.read(4), 'little', signed=True)

    def version(self, section: str, *supported: int) -> int:
        value = self.integer()
        if value not in supported:
            raise ValueError(f'unsupported {section} version {value}')
        return value

    def count(self) -> int:
        n = self.integer()
        if not 0 <= n <= _MAX_ENTRIES:
            raise ValueError(f'invalid save collection size {n}')
        return n

    def array(self, width: int = 4) -> None:
        self.skip(self.count() * width)

    def string(self) -> None:
        # BinaryWriter prefixes UTF-8 strings with a 7-bit encoded byte count.
        # Skip names and filters without decoding or retaining them.
        size = 0
        for shift in range(0, 35, 7):
            byte = self.read(1)[0]
            size |= (byte & 127) << shift
            if byte < 128:
                self.skip(size)
                return
        raise ValueError('invalid string length in save')


def _account(r: _Reader) -> None:
    r.version('AccountData', 0)
    r.skip(12)  # platform and player ID
    r.string()


def _header(r: _Reader) -> None:
    if r.read(6) != b'VFSAVE':
        raise ValueError('not a vanilla DSP save (expected VFSAVE)')
    if int.from_bytes(r.read(8), 'little') != r.size:
        raise ValueError('save length mismatch; check for a truncated or in-progress save')
    r.version('GameSave', 7)
    r.skip(2)  # sandbox and peaceful flags
    major, minor, release, build = struct.unpack('<4i', r.read(16))
    if (major, minor) != (0, 10) or not 32 <= release <= 35:
        raise ValueError(f'unsupported DSP version {major}.{minor}.{release}.{build}')
    r.skip(16)  # ticks
    r.skip(r.integer())  # screenshot
    _account(r)
    r.skip(8)  # Dyson sphere energy
    r.version('GameData', 13)
    r.skip(4)  # patch
    _account(r)
    r.string()  # game name
    desc = r.version('GameDesc', 9, 10)
    r.skip(44 if desc == 9 else 48)  # creation, galaxy, player and resource settings
    r.array()  # theme IDs
    r.skip(3)  # achievement, peaceful and sandbox flags
    r.version('CombatSettings', 0)
    r.skip(9 * 4 + 4 + 8)  # combat sliders, goal level, tick


def _achievements(r: _Reader) -> None:
    r.version('GameAchievementData', 0)
    for _ in range(r.count()):
        achievement = r.integer()
        if achievement == 73:  # fractionator: 600 samples and a correction per factory
            r.skip(16)
            r.array(601 * 8)
        elif achievement == 116:  # mecha shield resistance history
            r.skip(12)
            r.array(8)


def _preferences(r: _Reader) -> None:
    version = r.version('GamePrefsData', 17, 18, 19, 20, 21)
    r.skip(40 + 16 + (version >= 18))  # camera, reform brush and bury-veins flag
    r.array(8)  # replicator multipliers
    r.skip(7)  # detail toggles
    r.array()  # tutorials
    for _ in range(r.count()):  # renamed stars and planets
        r.skip(4)
        r.string()
    r.array(8)  # pick filters
    r.array()  # enemy drop bans
    r.array()  # tracked clusters
    r.skip(18)  # upgrade and dismantle tools
    if version >= 18:
        r.skip(9)  # blueprint options
    r.skip(3 + 8 + (version >= 18) + 2)  # editor, construction and sandbox options
    if version >= 21:
        r.skip(4)
    r.version('ControlPanelFilter', 1)
    r.skip(8)
    r.string()
    r.array()  # item filters
    r.skip(4)
    r.string()
    r.skip(4)
    r.array()  # expanded control panel entries
    r.skip(32)  # station and dispenser pairings
    if version >= 18:
        r.skip(4)  # Dark Fog monitor
    r.skip(4)  # goal panel
    r.array()  # marker colors
    r.skip(1)  # dashboard
    if version >= 19:
        r.skip(2)  # signal picker toggles
    if version >= 20:
        r.skip(12)  # additional UI state in 0.10.35


def _history(r: _Reader) -> Research:
    version = r.version('GameHistoryData', 17, 19, 20)
    recipes = set()
    for _ in range(r.count()):
        rid = r.integer()
        if rid <= 0 or rid in recipes:
            raise ValueError('invalid or duplicate unlocked recipe ID')
        recipes.add(rid)
    if not _BASE <= recipes:
        raise ValueError('missing starting recipes in save')
    r.array()  # enemy drops
    r.array()  # tutorials
    r.array()  # feature flags
    r.array(8)  # feature values
    r.version('JournalSystem', 0)
    for _ in range(r.count()):
        r.version('JournalData', 0)
        r.skip(4)  # pattern
        r.array(8)

    # Even a locked upgrade has a current level in TechState. Count only
    # completed IDs, never the queue, uploaded hashes or obsolete 330x techs.
    techs = {}
    for _ in range(r.count()):
        tech, unlocked, *_ = _TECH.unpack(r.read(_TECH.size))
        if tech < 0 or tech in techs or unlocked not in (0, 1):
            raise ValueError('invalid or duplicate technology state')
        techs[tech] = unlocked
    if not UPGRADE_IDS.keys() <= techs.keys() or 2701 not in techs:
        raise ValueError('missing vanilla upgrade states')
    r.skip(1 + 4)  # lab management and current research
    r.array()  # research queue
    r.skip(4)  # universe exploration
    # Mass Construction V and VI use a large internal ceiling instead of
    # the optimizer's None. Before level I, blueprints are locked (zero).
    mass = max((n for n in MASS_LIMITS if techs.get(2700 + n)), default=0)
    limit = MASS_LIMITS.get(mass, 0)
    stored_limit = r.integer()
    if (limit is not None and stored_limit != limit) or (limit is None and stored_limit <= MASS_LIMITS[4]):
        raise ValueError('inconsistent Mass Construction limit')
    if version >= 19:
        r.skip(4)  # separate foundation limit
    r.skip(9 + 14)  # solar and sorter settings
    r.skip(12 + (version >= 20))  # construction drones
    r.skip(24 + 1 + 4 + 16)  # logistics drones, vessels and couriers
    r.skip(8 + 8)  # mining, storage and lab height
    speed = r.integer()  # effective multiplier, including the base 1x
    if speed < 1:
        raise ValueError('invalid Research Speed multiplier')

    known = frozenset(recipes.intersection(RECIPES))  # excludes e.g. fractionation (115)
    research = Research(_equipment(known), known, limit, Upgrades(research_speed=speed - 1))
    return research.with_technologies(*(i for i in UPGRADE_IDS if techs[i]))


def load_save_research(path: str | Path) -> Research:
    """Extract the optimizer's research snapshot without modifying the game save."""
    with Path(path).open('rb') as file:
        reader = _Reader(file)
        try:
            _header(reader)
            _achievements(reader)
            _preferences(reader)
            return _history(reader)
        except ValueError as exc:
            raise ValueError(f'Cannot read DSP save {path}: {exc}') from None
