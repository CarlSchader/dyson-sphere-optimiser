# Research profiles

Use one UTF-8 JSON file per save. The filename is your label; the file describes
which equipment, recipes and upgrades the optimiser may use. It does not read
or modify a game save.

## Save and reuse a snapshot

```sh
python3 -m dsp --research mid --unlock-tech 1605 --mass-construction 4 \
  --vertical-construction 3 --export-research > homeworld.json
python3 -m dsp 'Circuit Board' --rate 120 --research-file homeworld.json
```

`--export-research` takes no product and prints just the resolved JSON. Choose
one starting point: `--research PRESET` **or** `--research-file PATH`. Omitting
both starts from `all`, including all upgrades and Dark Fog unlocks. You can
apply technology, level and Mass Construction overrides to either source.
Write changes to a different filename, since shell redirection truncates the
output file before the program runs:

```sh
python3 -m dsp --research-file homeworld.json --lock-tech 1605 \
  --export-research > outpost.json
```

The profile does **not** record a product, production rate, temporary equipment
caps, a preferred lab height, recipe choices, spray policy or search settings.
Use the same generation options when comparing two runs.

## Version 1: exact snapshot

This small example allows only the equipment needed for a direct Circuit Board
row with a PLS, and only recipe 50. It cannot manufacture the ingredients.

```json
{
  "version": 1,
  "machines": [2003, 2013, 2103, 2201, 2304],
  "recipes": [50],
  "limit": 900,
  "upgrades": {
    "pile_sorter": 0,
    "station_stacking": 0,
    "vertical_construction": 2
  }
}
```

All fields are required. `machines` and `recipes` contain unique integer IDs
from `--list equipment` and `--list recipes`, respectively. Equipment and
crafting permissions are independent: being allowed to place an assembler
doesn't require permission to craft assemblers. The four auxiliary items in
`--list equipment` are an exception: Splitter (2020), Depot Mk.I (2101),
Logistics Distributor (2107) and Spray Coater (2313) are enabled by recipes
87, 86, 122 and 109, respectively. Don't add these item IDs to `machines`.
`limit` is the positive maximum building count **per paste**, or `null` for
unlimited. Mass Construction levels 5 and 6 both resolve to `null`.

The three integer levels are Pile Sorter Upgrade (0–6), Logistics Station
Integrated Logistics (0–3), and Vertical Construction (0–6), respectively.
These are **levels**, not stack heights. They do not unlock the underlying
buildings. See [research and rate assumptions](research.md).

Exports always use this form, with sorted IDs. Preset changes do not alter an
exact snapshot. If a future catalog no longer recognizes an ID, loading fails
rather than silently changing the saved set.

## Version 1: hand-written preset overrides

For a shorter file that intentionally tracks a preset, supply `version` and
`base` instead of the full snapshot. All other fields below are optional.

```json
{
  "version": 1,
  "base": "mid",
  "unlock": [1605, "High-Strength Titanium Alloy"],
  "lock": [1202],
  "mass_construction": 4,
  "upgrades": {"vertical_construction": 3}
}
```

`base` is `early`, `mid`, `late`, `all` or `all-no-fog-machines`. The last is
identical to `"base": "all", "lock": [1901, 1902, 1903]`: it keeps all upgrade
levels and the unlimited facility limit, but omits the three Dark Fog production
machines and their crafting recipes. `unlock` and `lock` use technology
IDs or names from `--list techs`, not recipe IDs. The loader applies unlocks,
then locks, then any explicit levels. `mass_construction` is a level from 1
to 6; omitted levels keep the resolved setting. As with CLI overrides, this
changes the named unlocks, not a full prerequisite tree.

Do not mix the two formats. Unknown fields, duplicate JSON keys, repeated or
conflicting references to the same technology, unknown IDs, unsupported
versions and booleans in place of integers are errors.

## Python

```python
from pathlib import Path
from dsp import RESEARCH, dumps_research, generate, loads_research

path = Path('homeworld.json')
state = RESEARCH['mid'].with_technologies(1605).with_upgrades(vertical_construction=3)
path.write_text(dumps_research(state), encoding='utf-8')
restored = loads_research(path.read_text(encoding='utf-8'))
assert restored == state
result = generate('Circuit Board', 120, research=restored)
```

The helpers work with JSON strings, not file paths. Invalid profiles raise
`ValueError`.
