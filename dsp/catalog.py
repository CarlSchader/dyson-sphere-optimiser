"""Vanilla production and construction unlocks. See docs/research.md for sources."""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from ._data import ITEMS, RECIPE_DATA, SPEED_ONLY, TECH_DATA


@dataclass(frozen=True)
class Machine:
    id: int
    model: int
    kind: str
    speed: Fraction  # crafting multiplier, or unstacked items/s at one grid
    kw: int  # working draw, except for station standby (charging is variable)


@dataclass(frozen=True)
class Recipe:
    id: int
    kind: str
    seconds: Fraction
    inputs: dict[int, int]
    outputs: dict[int, int]
    name: str = ""
    productive: bool = True  # native flag: can apply the extra-products effect


RECIPES = {
    i: Recipe(i, kind, Fraction(ticks, 60), consumed, produced, name, i not in SPEED_ONLY)
    for i, (kind, ticks, consumed, produced, name) in RECIPE_DATA.items()
}

# No cargo stacking bonuses. Pile Sorter uses the base single-grid offload
# rate (800/min), not a theoretical fully upgraded stack transfer rate.
MACHINES = {
    machine.id: machine
    for machine in (
        Machine(2001, 35, "belt", Fraction(6), 0),
        Machine(2002, 36, "belt", Fraction(12), 0),
        Machine(2003, 37, "belt", Fraction(30), 0),
        Machine(2011, 41, "sorter", Fraction(3, 2), 18),
        Machine(2012, 42, "sorter", Fraction(3), 36),
        Machine(2013, 43, "sorter", Fraction(6), 72),
        Machine(2014, 483, "sorter", Fraction(40, 3), 144),
        Machine(2103, 49, "pls", Fraction(0), 60),
        Machine(2104, 50, "ils", Fraction(0), 60),
        Machine(2201, 44, "power", Fraction(0), 0),
        Machine(2302, 62, "smelter", Fraction(1), 360),
        Machine(2315, 194, "smelter", Fraction(2), 1440),
        Machine(2319, 457, "smelter", Fraction(3), 2880),
        Machine(2303, 65, "assembler", Fraction(3, 4), 270),
        Machine(2304, 66, "assembler", Fraction(1), 540),
        Machine(2305, 67, "assembler", Fraction(3, 2), 1080),
        Machine(2318, 456, "assembler", Fraction(3), 2700),
        Machine(2308, 63, "refinery", Fraction(1), 960),
        Machine(2309, 64, "chemical", Fraction(1), 720),
        Machine(2317, 376, "chemical", Fraction(2), 2160),
        Machine(2310, 69, "collider", Fraction(1), 12000),
        Machine(2901, 70, "lab", Fraction(1), 480),
        Machine(2902, 455, "lab", Fraction(3), 1920),
    )
}

# Optional spray infrastructure. Their crafting recipes carry the research gate;
# keep them separate from production machine / equipment tier choices.
AUX_MACHINES = {m.id: m for m in (
    Machine(2101, 51, "box", Fraction(0), 0),
    Machine(2107, 371, "distributor", Fraction(0), 18),  # standby, excludes bot charging
    Machine(2313, 120, "coater", Fraction(0), 90),
)}

STATION_SLOTS = {"pls": 4, "ils": 5}
STATION_STORAGE = {"pls": 5000, "ils": 10000}
MASS_LIMITS = {1: 150, 2: 300, 3: 900, 4: 3600, 5: None, 6: None}


def _key(text: str) -> str:
    return re.sub(r"[\s._()-]+", "", text.casefold())


_ITEM_NAMES = {_key(name): i for i, name in ITEMS.items()}
_ITEM_NAMES.update({
    "ils": 2104, "pls": 2103, "opticalgratingcrystal": 1014,
    "spiniformstalagmitecrystal": 1015, "logisticsvessel": 5002,
    "motor": 1203, "turbine": 1204, "graphite": 1109, "sulphuricacid": 1116,
})
for _tier, _roman in enumerate(("i", "ii", "iii"), start=1):
    for _name, _base in (("belt", 2000), ("conveyorbelt", 2000), ("sorter", 2010),
                         ("assembler", 2302), ("assemblingmachine", 2302), ("proliferator", 1140)):
        for _suffix in (str(_tier), f"mk{_tier}", f"mk{_roman}"):
            _ITEM_NAMES[_name + _suffix] = _base + _tier
for _id, _color in enumerate(("blue", "red", "yellow", "purple", "green", "white"), start=6001):
    for _noun in ("science", "matrix", "cube"):
        _ITEM_NAMES[_color + _noun] = _id


def item_id(name: str | int) -> int:
    """Resolve an English item name, common alias, or verified numeric ID."""
    if isinstance(name, str):
        if name.strip().isdecimal():
            name = int(name)
        else:
            key = _key(name)
            found = _ITEM_NAMES.get(key) or _ITEM_NAMES.get(key.removesuffix("s"))
            if found is not None:
                return found
    if type(name) is int and name in ITEMS:
        return name
    raise ValueError(f"Unknown item: {name!r}")


TECHNOLOGIES = {name: recipes for _, name, _, recipes in TECH_DATA}
TECH_IDS = {i: name for i, name, _, _ in TECH_DATA if i is not None}
_TECH_NAMES = {_key(name): name for name in TECHNOLOGIES}
_TECH_NAMES.update({
    "basicassembling": TECH_IDS[1201], "highspeedassembling": TECH_IDS[1202],
    "reclamation": TECH_IDS[1415], "upgradedlogisticssystem": TECH_IDS[1602],
    "highdensitycontrolledannihilation": TECH_IDS[1904],
})


def _unlocks(techs: tuple[str | int, ...]) -> frozenset[int]:
    result = set()
    for tech in techs:
        if isinstance(tech, str) and tech.strip().isdecimal():
            tech = int(tech)
        name = _TECH_NAMES.get(_key(tech)) if isinstance(tech, str) else TECH_IDS.get(tech)
        if name is None:
            raise ValueError(f"Unknown crafting technology: {tech!r}")
        result.update(TECHNOLOGIES[name])
    return frozenset(result)


def _equipment(recipes: frozenset[int]) -> frozenset[int]:
    return frozenset(i for r in recipes for i in RECIPES[r].outputs if i in MACHINES)


@dataclass(frozen=True)
class Research:
    """Allowed equipment and recipes, plus the facility limit per paste.

    Tech changes affect exactly those unlocks, not the whole prerequisite tree.
    Machines can also be restricted independently of their crafting recipes.
    """

    machines: frozenset[int]
    recipes: frozenset[int]
    limit: int | None

    def __post_init__(self) -> None:
        if self.limit is not None and (type(self.limit) is not int or self.limit < 1):
            raise ValueError("Blueprint facility limit must be a positive integer or None")
        if not self.machines.issubset(MACHINES):
            raise ValueError("Unknown machine in research")
        if not self.recipes.issubset(RECIPES):
            raise ValueError("Unknown recipe in research")

    def with_technologies(self, *techs: str | int) -> Research:
        added = _unlocks(techs)
        return Research(self.machines | _equipment(added), self.recipes | added, self.limit)

    def without_technologies(self, *techs: str | int) -> Research:
        removed = _unlocks(techs)
        return Research(self.machines - _equipment(removed), self.recipes - removed, self.limit)


# Recipes available before research; the four presets are cumulative.
_BASE = frozenset({1, 2, 3, 4, 5, 6, 50})
RESEARCH: dict[str, Research] = {}
_recipes = _BASE
for _preset, _level in (("early", 1), ("mid", 3), ("late", 4), ("all", 6)):
    _recipes |= frozenset(r for _, _, tier, ids in TECH_DATA if tier == _preset for r in ids)
    RESEARCH[_preset] = Research(_equipment(_recipes), _recipes, MASS_LIMITS[_level])
