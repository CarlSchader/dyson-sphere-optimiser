# Research profiles

Choose **one** starting point: `--save PATH` for a game save, `--research-file PATH`
for a UTF-8 JSON profile, or `--research PRESET`. Without any of these the CLI
uses `all`, including Dark Fog unlocks. Technology and level overrides apply
after loading the chosen source.

## From a game save

Save the game first. On Windows the usual location is
`Documents\Dyson Sphere Program\Save`. Quote paths containing spaces. The
file can also be copied to another machine; the game need not be running.

```sh
python -m dsp Processor --save "My game.dsv" --rate 600
python -m dsp --save "My game.dsv" --list equipment
python -m dsp --save "My game.dsv" --export-research > research.json
python -m dsp Processor --research-file research.json --rate 600
```

`--save` opens the file **read-only**, with no mods or extra dependencies. It
reads the save prefix up to the research settings, skipping the screenshot,
account names and IDs. It does not load the factories or validate the rest of
the world. The exported JSON contains no player identity or save path. Use a
**different file** for redirection: your shell truncates its destination before
the program starts. Re-export after researching new technologies, or use the
`.dsv` directly each time.

- The saved recipe list determines the available recipes and equipment. Only
  recipes in this tool's vanilla catalog are imported. Queued or partially
  researched upgrades do not grant unlocks.
- Pile Sorter, station stacking, Vertical Construction, Mass Construction and
  [Research Speed](science.md) are taken from the save. Before Mass Construction I
  you can export or list research but cannot generate blueprints. To plan ahead,
  override the cap with e.g. `--mass-construction 2`.
- The reader targets uncompressed `VFSAVE` files from vanilla **0.10.32–0.10.35**
  with supported internal record versions. It has been checked against sample
  saves from **0.10.35.29104** and **0.10.35.29151**, not every patch. Mods that
  change the format or item IDs are unsupported. Unknown layouts and malformed
  research records produce an error rather than falling back to `all`.

Format references: [0.10.32](https://github.com/qhgz2013/dsp_save_parser/blob/df316ecd0e825f62349346dd58339231f87e32fe/dsp_save_parser/save_format.txt),
[0.10.33](https://github.com/qhgz2013/dsp_save_parser/blob/139367a2094b72f97f4ecfc2514212f6e49f4e9d/dsp_save_parser/save_format.txt),
[0.10.34](https://github.com/qhgz2013/dsp_save_parser/blob/5c00fc6e19ff492a9114bbcd1e58f467b2ef72dc/dsp_save_parser/save_format.txt)
and [0.10.35](https://github.com/Joker1718/dsp_save_parser/blob/091935c343ad5b73b414352f42bcfc5ccee90927/dsp_save_parser/dsp_save_parser/save_format.txt).
`dsp/save.py` implements only the prefix reader; no third-party parser or game save is bundled.

## Save and reuse a snapshot

```sh
python3 -m dsp --research mid --unlock-tech 1605 --mass-construction 4 \
  --vertical-construction 3 --export-research > homeworld.json
python3 -m dsp 'Circuit Board' --rate 120 --research-file homeworld.json
```

`--export-research` takes no product and prints just the resolved JSON.
Write changes to a different filename:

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

Exports from presets and version 1 profiles retain this format, with sorted
IDs. Preset changes do not alter an exact snapshot. If a future catalog no
longer recognizes an ID, loading fails rather than changing the saved set.

## Version 2: game research snapshot

Exports from `--save` use the exact snapshot format above with `"version": 2`
and one more required field in `upgrades`: `research_speed`. This is the
completed Research Speed level, including zero. `null` requests the legacy
matrix-based estimate for profiles without a known level. A version 2 `limit`
may also be `0` (blueprints locked), distinct from `null` (unlimited).
Use `--science --research-speed N` to override the level for one run.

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
from dsp import dumps_research, generate, load_save_research, loads_research

path = Path('homeworld.json')
state = load_save_research('My game.dsv')
path.write_text(dumps_research(state), encoding='utf-8')
restored = loads_research(path.read_text(encoding='utf-8'))
assert restored == state
result = generate('Circuit Board', 120, research=restored)
```

`load_save_research` accepts a path. The JSON helpers work with strings.
Invalid formats raise `ValueError`; filesystem errors raise `OSError`.
