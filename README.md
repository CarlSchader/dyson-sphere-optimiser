# Dyson Sphere Program blueprint optimiser

Generate vanilla **factory** blueprints for a product and target rate. The default
builds only the final recipe, supplied by an Interstellar Logistics Station (ILS).
Run from this directory with Python 3.11+; there are no runtime dependencies.

```sh
python -m dsp 'Circuit Board' --rate 120
```

This prints a build list, flows per minute and a `BLUEPRINT:` line. Copy the
**entire line**, including the final checksum, into DSP's blueprint import UI.
This example needs 120 Iron Ingots and 60 Copper Ingots per minute. It places
one assembler, belts, sorters, a Tesla Tower and a configured ILS. Connect the
power grid, add logistics drones, supply the ingots and collect the boards.

For just the string, or to build the smelters too:

```sh
python -m dsp 'Circuit Board' --rate 120 --format blueprints > circuit.txt
python -m dsp 'Circuit Board' --rate 120 --inputs raw --combine
```

The second factory takes 120 Iron Ore and 60 Copper Ore per minute. `--combine`
packs all its rows into **one paste**. Without it you get one blueprint for each
recipe, in supplier-first order. Stamp each as many times as the report says.
`--format report` hides the strings; `--format blueprints` gives only the
combined paste or one line per **distinct row**, not per repetition.

## Choose what to build

```sh
# Build processors and their immediate suppliers, but import the next layer.
python -m dsp Processor --rate 60 --inputs 2 --station pls

# Build down to ores except for a component you already manufacture elsewhere.
python -m dsp Processor --rate 60 --inputs raw --import 'Microcrystalline Component'

# Early-game row: no logistics station; the report labels belt endpoints.
python -m dsp 'Circuit Board' --rate 90 --research early --station none

# Select the fire-ice recipe; plan to remove surplus hydrogen.
python -m dsp Graphene --rate 60 --recipe Graphene=32
```

- `--inputs direct` (default) means one production level. A positive integer sets
  the depth; `raw` goes to externally extracted resources. Shared ingredients
  are expanded by their shortest distance from the target, then aggregated.
- Repeat `--import ITEM` to stop expansion at selected items. `--supply ITEM=RATE`
  also makes the item external and caps its **net** input rate. Unspecified
  external inputs are unconstrained. Co-products offset internal demand;
  drain any remaining surplus or the producing machines can stall.
- Use English item names or numeric item IDs. `--recipe ITEM=ID` selects an
  alternate recipe, not an item ID. Otherwise standard unlocked recipes take
  precedence over alternatives. Use `python -m dsp --list recipes` to inspect
  the catalog; `--list items`, `--list equipment` and `--list techs` also work.

## Research and station settings

`--research late` is the default: normal late-game machines and ILS, not special
Dark Fog equipment. `early` has basic Mk.I equipment and no stations, `mid` has
Planetary Logistics Stations (PLS), and `all` includes special unlocks. These
are presets, not save imports. See [research, resources and data sources](docs/research.md).

```sh
python -m dsp Processor --research mid --unlock-tech 1605 --mass-construction 3
python -m dsp 'Iron Ingot' --research late --lock-tech 'Interstellar Logistics System'
python -m dsp 'Circuit Board' --rate 240 --use 'Assembler 2' --cap 'Sorter 2' --cap 'Belt 1'
```

- Repeat `--unlock-tech` or `--lock-tech` by technology name or ID to change
  individual unlocks, not whole prerequisite trees. Locks apply last.
  `--mass-construction 1` through `6` sets the building limit **per paste**.
- `--use` forces an unlocked production machine, belt or sorter; `--cap` limits
  the maximum speed in its class without unlocking it. Use at most one
  restriction per class. Other classes are still optimized.
- `--station auto` prefers ILS, then PLS, then `none` according to research.
  Explicit `ils` or `pls` must be unlocked. `none` exposes west inputs and
  east outputs, with a second output on the west for two-lab Universe Matrix
  rows. The report lists endpoints relative to the southwest corner.
  **You must connect these belts**, including between stages.

## Objectives and constraints

```sh
python -m dsp 'Circuit Board' --rate 5000 --optimize footprint --format report
python -m dsp 'Iron Ingot' --rate 120 --optimize power --format report
python -m dsp Processor --inputs raw --optimize throughput --budget 1000 --format report
python -m dsp 'Circuit Board' --optimize throughput --supply 'Copper Ingot=75/2'
```

`--rate` defaults to 60 items/min and accepts decimals or fractions. The first
three objectives meet at least that rate. `--budget` counts **all** placed
buildings, even belt segments, across every paste. It does not include manual
connections or logistics vehicles. If the target is infeasible under your
limits, the optimizer reports an error instead of reducing the rate.

| `--optimize` | What is optimized |
| --- | --- |
| `buildings` (default) | Fewest total buildings. |
| `footprint` | Smallest sum of repeat rectangles in grid cells, including clearance. |
| `power` | Lowest installed working kW plus station standby, excluding charging and transport. |
| `throughput` | Highest sustainable target rate under `--budget`, `--supply`, or both. Omit `--rate`. Ties favor fewer buildings. |

The search compares unlocked production machine tiers, feasible row lengths
(up to 40 machines) and their required repeat counts. Universe Matrix needs
six inputs, so it gets one or two labs per row with dedicated end belts
(`--research all`). Each recipe gets **one repeatable row design**; a shorter
final row isn't mixed in.

The fastest allowed belt draws no power. The fastest allowed sorter maximizes
capacity at unchanged size. Power optimization also considers slower sorters.
Capacity accounts for the recipe, machines, each shared belt and sorter reach.
The solver uses exact fractions, checks whole-row throughput breakpoints and
can trade limited building spend between stages for power or footprint.
It does not search every possible factory geometry, recipe mix or station mode.

## Placement and limits

- Use flat, clear ground near the equator with rows running east–west. The
  report gives center-to-center repeat pitch for identical rows, including
  station clearance. For example, repeat ILS rows at least 27 cells apart
  north–south. Connect **each row** to power, even for a combined paste.
- Small station factories can use `--combine`. Packing is a separate step
  bounded to 480 by 84 cells centered on the equator and the per-paste
  research limit. If packing fails, omit `--combine` and place separate rows.
- Stations use local demand/supply, plus remote demand/supply for ILS. These
  settings also trade intermediates with the wider network. For an isolated
  raw chain, isolate that network or change remote intermediate slots to
  storage as needed. Add drones, vessels and warpers where appropriate.
- Rates assume sustained supply, output removal, enough power and adequate
  logistics capacity. They are planning targets, not in-game throttles. The
  model uses unstacked belts, one machine layer, no proliferation bonuses and
  no simulation of vessel travel, drone loading, charging or terrain.
- Extraction and charging full accumulators are external. Stochastic
  fractionation and feedback oil recipes need different layouts and are not
  generated. Locked or unsupported requests fail with an explanation.
- Targets vanilla `0.10.35.29659`. See [format, independent checks and third-party
  notices](docs/blueprint-format.md). Offline validation is not an in-game test.

## Python API

```python
from dsp import RESEARCH, generate

research = RESEARCH["mid"].with_technologies(1605)
factory = generate("Circuit Board", 120, research=research, inputs="raw",
                   station="auto", optimize="power", caps=["Sorter 2"])
print(factory.rate, factory.plan.imports, factory.plan.surplus)  # item IDs, exact rates
print(factory.counts, factory.footprint, factory.power_kw)
for module in factory.modules:
    print(module.repeat, module.row.ports, module.blueprint)
print(factory.combined_blueprint())  # alternative: one paste for a small station factory
```

`generate` also accepts `imports=[...]`, `recipes={item: recipe_id}`,
`supply={item: rate}`, `budget=...`, `use=[...]` and `mass_construction=...`.
Invalid or infeasible requests raise `ValueError`. For a command outside the
checkout, install with `python -m pip install .` in a virtual environment and
use `dsp-opt` instead of `python -m dsp`. Run the tests with `python -m unittest`.
