"""Versioned JSON for one save's research, independent of search preferences."""

from dataclasses import replace
import json

from .catalog import MASS_LIMITS, RESEARCH, Research
from .upgrades import Upgrades

_LEVELS = ('pile_sorter', 'station_stacking', 'vertical_construction')
_SNAPSHOT_LEVELS = {1: _LEVELS, 2: (*_LEVELS, 'research_speed')}


def dumps_research(research: Research) -> str:
    """Serialize resolved unlocks, not a reference to a mutable preset definition."""
    if not isinstance(research, Research):
        raise ValueError('expected a Research profile')
    # Keep existing preset/profile exports byte-for-byte compatible. A save
    # can also specify Research Speed and a locked (zero) blueprint limit.
    version = 2 if research.upgrades.research_speed is not None or research.limit == 0 else 1
    return json.dumps({
        'version': version,
        'machines': sorted(research.machines),
        'recipes': sorted(research.recipes),
        'limit': research.limit,
        'upgrades': {key: getattr(research.upgrades, key) for key in _SNAPSHOT_LEVELS[version]},
    }, indent=2, allow_nan=False)


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'duplicate research field {key!r}')
        obj[key] = value
    return obj


def _fields(obj, name, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError(f'{name} must be a JSON object')
    unknown = set(obj).difference(required, optional)
    missing = set(required).difference(obj)
    if unknown:
        raise ValueError(f'unknown {name} field: {min(unknown)!r}')
    if missing:
        raise ValueError(f'missing {name} field: {min(missing)!r}')


def _ids(data: dict, key: str) -> frozenset[int]:
    values = data[key]
    if not isinstance(values, list) or any(type(i) is not int for i in values):
        raise ValueError(f'{key} must be an array of integer IDs')
    ids = frozenset(values)
    if len(ids) != len(values):
        raise ValueError(f'duplicate ID in {key}')
    return ids  # Research validates against the respective catalog.


def _from_base(data: dict) -> Research:
    _fields(data, 'research', ('version', 'base'), ('unlock', 'lock', 'upgrades', 'mass_construction'))
    base = data['base']
    if not isinstance(base, str) or base not in RESEARCH:
        raise ValueError(f'unknown research preset: {base!r}')
    research = RESEARCH[base]
    empty = Research(frozenset(), frozenset(), None)
    seen = set()
    for action in ('unlock', 'lock'):
        techs = data.get(action, [])
        if not isinstance(techs, list) or any(type(t) not in (int, str) for t in techs):
            raise ValueError(f'{action} must be an array of technology names or IDs')
        for tech in techs:
            # Resolve aliases with the catalog itself, including upgrade IDs.
            change = empty.with_technologies(tech)
            if change in seen:
                raise ValueError(f'duplicate or conflicting technology: {tech!r}')
            seen.add(change)
        if action == 'unlock':
            research = research.with_technologies(*techs)
        else:
            research = research.without_technologies(*techs)

    if 'mass_construction' in data:
        level = data['mass_construction']
        if type(level) is not int or level not in MASS_LIMITS:
            raise ValueError('mass_construction must be an integer from 1 to 6')
        research = replace(research, limit=MASS_LIMITS[level])
    levels = data.get('upgrades', {})
    _fields(levels, 'upgrades', (), _LEVELS)
    return replace(research, upgrades=replace(research.upgrades, **levels))


def loads_research(text: str) -> Research:
    """Load a complete snapshot or a preset plus overrides. See docs/profiles.md."""
    if not isinstance(text, str):
        raise ValueError('research profile must be JSON text')
    try:
        data = json.loads(text, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f'invalid research JSON: {exc}') from exc
    if not isinstance(data, dict):
        raise ValueError('research profile must be a JSON object')
    version = data.get('version')
    if type(version) is not int or version not in _SNAPSHOT_LEVELS:
        raise ValueError('research version must be the integer 1 or 2')
    if version == 1 and 'base' in data:
        return _from_base(data)
    _fields(data, 'research', ('version', 'machines', 'recipes', 'limit', 'upgrades'))
    if version == 1 and data['limit'] == 0:
        raise ValueError('a locked blueprint limit requires a version 2 profile')
    _fields(data['upgrades'], 'upgrades', _SNAPSHOT_LEVELS[version])
    return Research(_ids(data, 'machines'), _ids(data, 'recipes'), data['limit'],
                    Upgrades(**data['upgrades']))
