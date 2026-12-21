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
packs all its modules into **one paste**. Without it you get one blueprint per
module, in supplier-first order. Stamp each as many times as the report says.
`--format report` hides the strings; `--format blueprints` gives only the
combined paste or one line per **distinct module**, not per repetition.

Try the broader layout search on the same raw-material factory:

```sh
python -m dsp 'Circuit Board' --rate 120 --inputs raw --search joint
```

Instead of three independent rows (89 buildings), this finds a 25-building
module with both smelters transferring directly into the assembler. It is a
better candidate, **not a proof of global optimality**.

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
- Use English item names or numeric item IDs. `--recipe ITEM=ID` pins a
  **recipe ID**, even in joint search. Otherwise the default row search favors
  standard unlocked recipes. Use `python -m dsp --list recipes` to inspect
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
  Explicit `ils` or `pls` must be unlocked. `none` exposes labeled belt ends.
  **You must connect these belts**, including any exposed intermediates.
  Follow the report: spatial layouts expose both inputs and outputs on the
  west, while shared layouts can use multiple sides.

## Proliferation

```sh
# Mk.III extra products everywhere; supply spray by the production stations.
python -m dsp 'Circuit Board' --rate 500 --inputs raw --proliferator 3 --spray-mode extra

# Only recipe 50; a distributor on a depot supplies the self-spray loop.
python -m dsp 'Circuit Board' --inputs raw --proliferator 2 --spray-mode extra --spray-recipe 50 --spray-delivery box --self-spray

# Force speedup and expose a separate proliferator belt.
python -m dsp Processor --rate 700 --proliferator 3 --spray-mode speed --spray-delivery belt

# Optimize the mode of each stage subject to the ore supply.
python -m dsp 'Circuit Board' --rate 1800 --inputs raw --proliferator 3 --spray-mode auto --supply 'Iron Ore=1200' --format report
```

- `--proliferator 1`, `2` or `3` selects the tier. Omit it to disable spraying.
  The default `--spray-mode auto` compares **off, extra products and speedup**
  per stage. A forced mode applies everywhere unless you repeat `--spray-recipe`
  to specify a subset. `extra` rejects speed-only recipes; check `--list recipes`.
- Coaters cover every ingredient of each sprayed stage. The planner recalculates
  the entire chain, not just the final machine count. The first example consumes
  320 Iron Ore, 160 Copper Ore and **18 Proliferator Mk.III per minute**.
  Coater spray is always an **external consumable**, even with `--inputs raw`.
  Cap it with e.g. `--supply 'Proliferator Mk.III=18'`. The cap includes any
  other external demand for the same item.
- `--spray-delivery auto` matches the production station, or uses a belt for
  stationless production. `ils` / `pls` use a free slot or an additional hub;
  supply drones and power even if production itself is belt-only. `box` needs
  logistics **bots** and an in-range supplying distributor. For `belt`, feed
  each marked ground inlet from the north.
- Supply ordinary canisters and fill the spray line **before** starting cargo.
  `--self-spray` adds an actual coater and return loop. After priming, net
  sprays per supplied item are 12 / 27 / 74 instead of 12 / 24 / 60. Startup
  inventory is not included. See [tier effects and calculations](docs/research.md#proliferation)
  and [spray hookups](docs/blueprint-format.md#proliferator-hookups).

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
| `power` | Lowest installed working kW including spray effects, coaters and station/distributor standby; excludes charging and transport. |
| `throughput` | Highest sustainable target rate under `--budget`, `--supply`, or both. Omit `--rate`. Ties favor fewer buildings. |

Throughput is **unbounded** if a feasible plan bypasses every capped input
and there is no building budget. For example, auto mode can avoid a spray-only
cap by not spraying; a fire-ice recipe can avoid a sulfuric acid cap. Add
`--budget`, pin a route or constrain an ingredient all plans consume.

## How far does the search go?

```sh
python -m dsp Processor --rate 30 --inputs raw --search joint --combine
python -m dsp Graphene --rate 240 --search joint --proliferator 3 --search-budget 32 --format report
```

- `--search rows` (default) compares machine tiers and repeatable rows of 1–40
  machines. Universe Matrix needs six inputs and uses one or two labs per row
  with dedicated output belts (`--research all`). The fastest allowed belt draws
  no power. The fastest allowed sorter maximizes capacity at unchanged size;
  power optimization also considers slower sorters.
- `--search joint` keeps those options and also searches alternative recipes,
  machine placements, orientations and belt routes. It can serve multiple
  machines from the same line, and transfer intermediates directly between
  recipes. See [spatial search](docs/spatial.md) for the bounded placement
  search (up to 20 assemblers/smelters, 1–3 inputs and one output) and
  [shared modules](docs/shared.md) for connected groups of 2–3 stages and up to
  four machines. Internal products can be hidden in a group only when all
  demand stays inside it. Multiple disjoint groups may be selected together.
- For each material balance, the optimizer uses exact fractions, checks machine,
  sorter, belt and spray capacities, and compares feasible partitions and
  repetition counts. It can trade building spend between stages under a cap.
  Each selected module has **one repeatable design**; no shorter final stamp.
- `--search-budget N` limits **recipe graph / spray mode plans**, not buildings
  or individual placements. The default is 64. It interleaves alternative
  graphs with baseline, mixed and neighboring spray policies, then exhausts
  the remaining mode combinations if the budget allows. The report gives
  counts, truncation status, selected recipe IDs and active spray modes. A
  capped item absent from one candidate consumes zero there. A truncated search
  can miss an applicable input, a better plan or even the only feasible plan.
- The result is **best found**, not a global optimum. Even if graph and mode
  choices are exhausted, placement and routing remain bounded. The search does
  not mix primary recipes for one item, change the selected station policy,
  or explore all possible terrain, belt networks and building arrangements.

## Placement and limits

- Use flat, clear ground near the equator with rows running east–west. The
  report gives repeat pitches including station clearance. Connect **each
  module** to power, even for a combined paste. Separate port coordinates
  start at the southwest corner of the reserved tile. Subtract the reported
  selection offset to get coordinates from the pasted selection's southwest
  corner. Combined port coordinates already use the selection origin.
- Small station factories can use `--combine`. Packing is a separate step
  bounded to 480 by 84 cells centered on the equator and the per-paste
  research limit. If packing fails, omit `--combine` and place separate rows.
- Stations use local demand/supply, plus remote demand/supply for ILS. These
  settings also trade intermediates with the wider network. For an isolated
  raw chain, isolate that network or change remote intermediate slots to
  storage as needed. Add drones, vessels and warpers where appropriate.
- Rates assume sustained supply, output removal, enough power and adequate
  logistics capacity. They are planning targets, not in-game throttles. The
  model uses unstacked belts and one machine layer; it does not simulate
  vessel travel, drone loading, bot range, charging or terrain.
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
Use `proliferator=3`, `spray_mode="auto"`, `spray_recipes=[50]`,
`spray_delivery="box"`, `self_spray=True`, `search="joint"` and
`search_budget=64` for the corresponding CLI controls. Inspect `factory.search`
for coverage and `factory.spray_rate` for external coater demand. A module's
`stages` contain aggregate rates across its repetitions. For a shared module,
`parts` lists its equipment and `row.capacity` is terminal items/min per stamp;
for other modules capacity is recipe cycles/min per stamp.

Invalid or infeasible requests raise `ValueError`. For a command outside the
checkout, install with `python -m pip install .` in a virtual environment and
use `dsp-opt` instead of `python -m dsp`. Run the tests with `python -m unittest`.
