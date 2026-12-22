# Dyson Sphere Program blueprint optimiser

Generate vanilla **factory** blueprints for a product and target rate. By default,
**joint search** compares recipes and layouts for the final production step,
assuming **all research** and an Interstellar Logistics Station (ILS). Run from
this directory with Python 3.11+; there are no runtime dependencies.

```sh
python -m dsp 'Circuit Board' --rate 120
```

Generation writes **only raw `BLUEPRINT:` lines to stdout**. The build list,
flows per minute and placement instructions go to **stderr**. Copy the
**entire blueprint line**, including the final checksum, into DSP's import UI.
This example needs 120 Iron Ingots and 60 Copper Ingots per minute. It places
one assembler, belts, sorters, a Tesla Tower and a configured ILS. Connect the
power grid, keep logistics drones and vessels in your inventory for
auto-replenishment, supply the ingots and collect the boards.

Redirect or pipe stdout without filtering out the report:

```sh
# Save the blueprint and report separately.
python -m dsp 'Circuit Board' --rate 120 > circuit.txt 2> report.txt

# Pipe the blueprint to another program; the report stays on the terminal.
python -m dsp 'Circuit Board' --rate 120 | tee circuit.txt

# Include the smelters too.
python -m dsp 'Circuit Board' --rate 120 --inputs raw
```

The raw factory takes 120 Iron Ore and 60 Copper Ore per minute. Joint search
finds a 25-building module with both smelters transferring directly into the
assembler. For comparison, `--search rows` uses three independent rows (89
buildings). This example packs those rows into **one paste**:

```sh
python -m dsp 'Circuit Board' --rate 120 --inputs raw --search rows --combine
```

Normally you get one line per **distinct module**, in supplier-first order.
Stamp each as many times as the report says. With `--combine` or `--pizza`
stdout contains one line. `--format both` is the default; `--format blueprints`
suppresses the report and `--format report` writes only to stderr (use
`2> report.txt` to save it). `--help`, `--list` and `--export-research` write
their results to stdout. Invalid requests leave stdout empty.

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
  **recipe ID**. Joint search can select rare-resource alternatives. Use
  `--search rows` to keep the standard unlocked recipes unless pinned.
  Inspect the catalog with `python -m dsp --list recipes`; `--list items`,
  `--list equipment` and `--list techs` also work.
- For **research-mode Matrix Labs** that consume matrices to generate hashes
  instead of crafting items, use `--science` (default: white `Universe Matrix`)
  with optional `--matrix`, `--research-speed` and `--hashes-per-matrix`. See
  [research-mode science arrays](docs/science.md).

## Latitude and repeatable pizza slices

On a standard terrestrial planet, choose **one** placement mode or omit both
for the original equatorial layouts.

```sh
python -m dsp --list bands
python -m dsp 'Circuit Board' --rate 120 --latitude -40
python -m dsp Processor --optimize throughput --max-stations 1 --research all-no-fog-machines --proliferator 3 --warpers auto --latitude 60
```

`--latitude` targets the **paste cursor** in degrees, positive north and
negative south. Put the center cursor of **each stamp** on the reported row
without rotating it. For example, −40° snaps to row −111 (39.96° S) in the
160-segment band. Longitude is up to you. The string records the band, not a
GPS position. The search checks actual footprints, sorter reach, station
spacing and power at that location; it can choose a different design. The
Processor example fits **3,712.5/min** at row +167, with one ILS supplying
both proliferator and warpers. If a stamp crosses a tropic, move the target
farther inside a band or choose a smaller layout. `--combine`
rechecks the whole pack at the specified cursor and may fail even when the
individual stamps fit. See [grid rows and physical scale](docs/latitude.md).

```sh
# One northern slice: maximize returns within its geometry alone.
python -m dsp 'Circuit Board' --pizza --optimize throughput > north.txt

# Generate the opposite side explicitly, not by flipping the first paste.
python -m dsp 'Circuit Board' --pizza --hemisphere south --optimize throughput > south.txt

# Ten wider slices per hemisphere; include the suppliers inside this slice.
python -m dsp Processor --pizza --slices 10 --inputs raw --rate 60
```

`--pizza` emits **one multi-area blueprint for one wedge**, not a whole
hemisphere. The default is **20 slices per hemisphere**, starting north. A
slice spans 18° of longitude from the equator to 64.8° latitude. The four
bands are 50, 40, 30 and 25 small cells wide. `--slices` accepts 2, 4, 5, 10,
20 or 40; 40 ends one band earlier at 55.8° to keep whole repeat pitches.

- Put the **western cursor corner on the equator** (southwest corner for
  north, northwest for south). Start on a major meridian shared by all bands,
  for example 0° longitude. Keep the orientation. Step east by the
  reported equatorial pitch for each copy, **50 cells** by default, not the
  51 grid positions including both boundary lines. Neighboring slices share
  that meridian. Leave the polar caps free.
- **Rates, supplies, station and building budgets apply to one slice.** The
  entire slice must fit Mass Construction. The first example finds 56,520
  boards/min in five ILS stamps across all four bands. Twenty copies project
  to 1,130,400/min **if** you replicate the materials, power, logistics and
  output removal. Check the southern plan before assuming a planet total.
- Production requires unlocked stations. Independent stamps can rotate within
  their bands; belts do not cross tropics. `--combine` is implicit. Omit
  `--compact`, `--dense`, `--spray-delivery belt`, `--warpers belt` and
  `--startup belt`: slices use their own packing and no exposed belt ends.
  Power every stamp and prime feedback loops as usual. Automatic spray and
  warper service can use requester boxes instead of exposed inlets.
- Packing is a bounded search. Some bands may remain empty. The report shows
  the area of the placed bounding boxes separately from the nominal repeat
  pitches used for scoring. See [packing and placement limits](docs/pizza.md).

These placement checks use offline geometry and blueprint decoders, **not a
live game**. Test the ghost on clear, buildable terrain; for pizza, try the
first two neighboring copies in a spare save before repeating the whole ring.

## Seeded refinery loops

Pin **X-ray Cracking (58)** for Hydrogen or Energetic Graphite, or **Reformed
Refinement (121)** for Refined Oil. Neither route is selected implicitly. Both
need an unlocked refinery, the recipe and Splitter research (recipe 87).

```sh
python -m dsp Hydrogen --recipe Hydrogen=58 --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --dense
python -m dsp 'Energetic Graphite' --recipe 'Energetic Graphite=58' --station none --startup belt
python -m dsp 'Refined Oil' --recipe 'Refined Oil=121' --recipe Hydrogen=16 --inputs raw --startup station --combine
```

The first example returns **4,440 Hydrogen/min** to one ILS. It consumes
4,440 Refined Oil/min and also exports 4,440 Energetic Graphite/min. Four
independent lines discharge 13,320 Hydrogen/min in total, but priority
splitters return 8,880/min to the refineries. Only overflow is available to
export. Drain both products so the machines don't stall.

**Prime every loop once.** Use Hydrogen for cracking or Refined Oil for
reformation. Two units on each loop can start one refinery. For one batch in
every refinery, supply two per machine (148 per loop, 592 total in the first
example). Allow extra for belt and machine buffers. Startup stock is separate
from steady inputs and is never credited as output.

- `--startup manual` (default): load the refinery inputs or their return belts
  by hand. With spray, fill the spray line first and seed upstream of its coater.
- `--startup belt`: pulse each labeled starter inlet, then **disconnect** it.
- `--startup station`: hand-fill the recycled item's existing supply slot or
  temporarily request a batch, then restore Supply. Enable **one startup port
  at a time** and verify each loop circulates; a single pile can all go down
  one branch. Disable each listed startup output port or remove its first belt
  segment after priming, on every stamp. Leave normal product returns connected.
  Do not keep importing the seed.

With `--inputs raw`, upstream co-products can supply some of the target. In
that last example, Plasma Refining supplies 40 of the 60 Refined Oil/min and
Reformed Refinement adds 20 net. Input coating must cover the recycle stream
on every lap; output coating happens **after** the split. These recipes allow
speedup, not extra products. See [physical routing](docs/refinery.md) and
[material balances](docs/research.md#seeded-refinery-loops).

## Research and station settings

`--research all` is the default for generation, catalog listings and profile
exports. It includes Dark Fog equipment, maximum upgrades and unlimited
facilities per paste. `--research all-no-fog-machines` keeps all upgrades and
other unlocks, but excludes the Re-composing Assembler, Negentropy Smelter
and Self-evolution Lab (technologies 1901–1903). Use `--research late` for
purple-matrix research with ILS. `early` has basic Mk.I equipment and no stations;
`mid` has Planetary Logistics Stations (PLS). These are presets, not save
imports. See [research, resources and data sources](docs/research.md).

```sh
python -m dsp Processor --research all-no-fog-machines --rate 1200 --format report
python -m dsp Processor --research mid --unlock-tech 1605 --mass-construction 3
python -m dsp 'Iron Ingot' --research late --lock-tech 'Interstellar Logistics System'
python -m dsp 'Circuit Board' --rate 240 --use 'Assembler 2' --cap 'Sorter 2' --cap 'Belt 1'
```

- Repeat `--unlock-tech` or `--lock-tech` by technology name or ID to change
  individual unlocks, not whole prerequisite trees. Locks follow unlocks;
  explicit numeric level overrides apply last. `--mass-construction 1` through
  `6` sets the building limit **per paste**.
- `--use` forces an unlocked production machine, belt or sorter; `--cap` limits
  the maximum speed in its class without unlocking it. Use at most one
  restriction per class. Other classes are still optimized.
- `--station auto` prefers ILS, then PLS, then `none` according to research.
  Explicit `ils` or `pls` must be unlocked. `none` exposes labeled belt ends.
  **You must connect these belts**, including any exposed intermediates.
  Follow the report: spatial layouts expose both inputs and outputs on the
  west, while shared layouts can use multiple sides.

### Research profiles and physical stacking

Save the research for one game as JSON, then reuse it instead of `--research`:

```sh
python -m dsp --research mid --unlock-tech 1605 --vertical-construction 1 --export-research > save.json
python -m dsp 'Electromagnetic Matrix' --rate 140 --research-file save.json --format report
```

This builds seven labs in two towers, four and three high. `--export-research`
prints just the resolved equipment, recipes, facility limit and upgrade levels;
search preferences such as `--use`, `--cap` and `--max-lab-height` are not saved.
You can also write a compact `save.json` by hand. This resolves to the same
research as the export above:

```json
{"version": 1, "base": "mid", "unlock": [1605], "upgrades": {"vertical_construction": 1}}
```

See [profile format and overrides](docs/profiles.md). These JSON files are not
native game saves.

```sh
python -m dsp 'Iron Ingot' --rate 1200 --use 'Belt 1' --pile-sorter-level 5 --station-stacking 3 --format report
python -m dsp 'Universe Matrix' --rate 60 --research all --use 'Matrix Lab' --vertical-construction 6 --max-lab-height 15 --format report
```

- `--pile-sorter-level 0..6` sets pickup and unload capabilities, not the
  equipment unlock. Ordinary Mk.I–III sorters can take existing belt stacks
  but do not form stacks from machine outputs. The obsolete Mk.III stacking
  upgrade is not modeled. Some pile sorter rates are conservative estimates;
  see [research data and assumptions](docs/research.md).
- `--station-stacking 0..3` sets actual station outputs to 1–4 items per cargo.
  Exposed incoming belts are counted as singles. Output belts depend on the
  machine's sorter, not station research. Direct transfers have no station
  boost. Coater power reflects the stack being sprayed, not just belt count.
- `--vertical-construction 0..6` permits towers of 3, 5, 7, 9, 11, 13 or 15
  labs. `--max-lab-height 1` forces flat labs; larger caps must fit research.
  The search compares balanced tower heights and counts every layer for
  construction and power. Only the base has sorters, so tall stacks can be
  limited by arm reach, belt capacity or proliferator supply.

## Proliferation

```sh
# Mk.III extra products; coat inputs AND outputs throughout the chain.
python -m dsp 'Circuit Board' --rate 500 --inputs raw --proliferator 3 --spray-mode extra

# Coat both smelters' outputs. The board assembler receives coated inputs.
python -m dsp 'Circuit Board' --rate 500 --inputs raw --proliferator 3 --spray-target outputs --spray-recipe 1 --spray-recipe 3 --format report

# Only recipe 50; a distributor on a depot supplies the self-spray loop.
python -m dsp 'Circuit Board' --inputs raw --proliferator 2 --spray-mode extra --spray-recipe 50 --spray-delivery box --self-spray

# Force speedup, coat only incoming ingredients and expose a spray belt.
python -m dsp Processor --rate 700 --proliferator 3 --spray-target inputs --spray-mode speed --spray-delivery belt

# Optimize the mode of each stage subject to the ore supply.
python -m dsp 'Circuit Board' --rate 1800 --inputs raw --proliferator 3 --spray-mode auto --supply 'Iron Ore=1200' --format report
```

- Select `--proliferator 1`, `2` or `3`. With a tier, `--spray-target both`
  is the default: coat inputs and **all outputs**, including intermediates,
  bonus products and by-products. `inputs` or `outputs` coats just that side;
  `none` or omitting the tier disables spraying. Repeat `--spray-recipe ID`
  to restrict **where coaters go**. `--spray-target auto` retains the earlier
  behavior: consider optional input coating per stage with automatic mode.
- `--spray-mode auto` chooses the manufacturing effect, not the coating side.
  It compares speedup and extra products where eligible. `speed` and `extra`
  force an effect on selected stages receiving fully coated ingredients.
  `extra` cannot boost a speed-only recipe. Painting an output **does not boost
  its producer**; a downstream machine receiving all coated ingredients can
  benefit even outside the selected scope, without a new coater. The report
  distinguishes this inherited effect from local spray hardware.
- Coated intermediates aren't charged twice. In the first example, 320 Iron Ore
  and 160 Copper Ore/min become ingots and then boards. Including the final
  boards, 1,580 units/min are painted, costing **79/3 Mk.III cans/min**. Use
  `--spray-target inputs` to leave outputs plain and reduce demand to 18/min.
  Imports are assumed uncoated; mixed pools get proportional credit. A direct
  sorter transfer cannot replace a required coater. Spray is an **external
  consumable** even with `--inputs raw`; `--supply 'Proliferator Mk.III=30'`
  caps its total external use, including any demand as a recipe ingredient.
- `--spray-delivery auto` normally matches the production station, or uses a
  belt for stationless production. With `--max-stations`, it compares the
  matching hub, an unlocked box and an exposed belt for each sprayed module.
  Even without a station cap, ILS throughput runs with `--warpers auto` can
  compare a spray box when storage is tight. `--pizza` compares hubs and
  unlocked boxes only, even without a station cap.
  Explicit `ils` / `pls` require a matching station with a free slot and port
  or an additional hub. Supply drones and power even if production itself is
  belt-only. `box` needs logistics **bots** and an in-range supplying
  distributor. For `belt`, feed each marked ground inlet from the north.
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
| `throughput` | Highest sustainable target rate under `--max-stations`, `--budget`, `--supply`, `--pizza` or any combination. Omit `--rate`. |

Outside pizza mode, throughput is **unbounded** if a feasible plan bypasses
every capped input and neither buildings nor stations are limited. For example, `--spray-target auto`
can avoid a spray-only cap by not spraying; a fire-ice recipe can avoid a sulfuric
acid cap. Add a construction limit, pin a route or constrain an ingredient all
plans consume. Without a station cap or pizza slice, ties favor fewer
buildings after any automatic service preference below.

## Getting more production from each station

```sh
# Maximize sustained returns to one ILS. No rate or building budget required.
python -m dsp Processor --optimize throughput --station ils --max-stations 1 --proliferator 3 --warpers auto

# Same station, but only 14,400 circuit boards/min available.
python -m dsp Processor --optimize throughput --max-stations 1 --proliferator 3 --warpers auto --supply 'Circuit Board=14400' --format report
```

The first example produces **18,000 Processors/min** with all research. The ILS
uses eight ingredient ports and four product returns. Supply 28,800/min of each
component, plus **1,260 Proliferator Mk.III/min via the requester box**
(960/min with `--spray-target inputs`). Each return carries 4,500/min. The four
belts are rated for 28,800/min in total, but the factory sustains only 2½ full
belts of product. The constrained example returns 9,000/min and can reuse an
ILS port for spray. These are flows into station buffers, **not** simulated
interstellar shipping rates.

- `--max-stations N` limits all ILS and PLS in the factory, including auxiliary
  spray hubs and repeated stamps. It requires a production station; `none` is
  not a way around the cap. Fixed-rate objectives keep their usual priorities.
- `--optimize throughput --max-stations N` always maximizes **net output first**.
  With `--warpers auto` on ILS factories, equal rates first favor fewer
  manual hookups across automatic spray and warper feeds combined. Automatic
  spray delivery then prefers reusing a production ILS/PLS, a requester box,
  a dedicated spray station and finally a manual belt. Remaining ties favor
  smaller footprint, then fewer buildings. Explicit delivery selections are
  not overridden. See [station allocation](docs/station-allocation.md) for
  mixed-source scoring.
- Joint search with a station limit or pizza slice also compares [parallel arrays](docs/arrays.md):
  production lines sharing the same hub, or a pair of hubs for
  [Universe Matrix](docs/universe.md). `--search rows` keeps the cap but
  skips arrays, alternative graphs and direct-transfer groups.
- `--warpers auto` supplies **every ILS**, even a spray-only ILS. It uses a
  regular storage slot when possible. In ILS throughput runs, with or without
  `--latitude` or `--max-stations`, a full hub can use a warper requester
  box instead. A labeled belt is still a fallback for tight budgets,
  clearance or locked equipment. Fixed-rate plans keep the smaller manual
  inlet for a full ILS; pizza mode forbids exposed belts. `ils` requires
  compatible storage; `belt` and `box` reserve an inlet port, and `box`
  adds a depot and distributor. PLS-only plans need no warpers; explicit
  delivery requires an ILS. The default is `none`.
- Warper service assumes **Logistics Carrier Engine Lv.4**, not tracked by the
  research profile. Regular storage refills the tank internally. Warper usage
  depends on vessel traffic, not recipe demand, so it is not charged at a fixed
  rate. See [warper setup and prerequisites](docs/warpers.md).

For example, this factory **builds Matrix Labs** rather than making science:

```sh
python -m dsp 'Matrix Lab' --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --dense --warpers auto --proliferator 3 --spray-delivery auto
```

At **1,125 labs/min** all five ILS slots hold manufacturing materials: four
ingredients and the finished labs. Two separate requester boxes supply the
five coaters with **318.75 Mk.III cans/min** and the ILS tank with **Space
Warpers**. Supply logistics bots and an in-range provider for each item.
This 906-building row needs no manual belt. `--dense` has no line to fold
here; it isn't what enables automatic delivery.

If spray fits in the production ILS, only the warper box may be needed:

```sh
python -m dsp 'Titanium Alloy' --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --dense --warpers auto --proliferator 3 --spray-delivery auto --latitude -60
```

This layout returns **3,600 Titanium Alloy/min**. It requests 300 Mk.III
proliferators/min through regular ILS storage and feeds the warper tank
from a separate requester box. Supply logistics bots and an **in-range Space
Warper provider**. The report lists warper hardware separately from spray feeds.

A free storage slot is not enough if all 12 ports are busy:

```sh
python -m dsp 'Energetic Graphite' --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --dense --warpers auto --proliferator 3 --spray-delivery auto
```

At **28,800 Graphite/min**, eight ports feed coal and four return product.
A box supplies 1,440 Mk.III cans/min without occupying a port. Forcing `belt`
keeps that rate but needs a manual hookup. Forcing `ils` makes room for a spray
port, reducing the best rate found to 22,500/min. The box needs a stocked
provider and enough bots to keep up.

## Fold a station array without losing throughput

```sh
python -m dsp 1126 --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --proliferator 3 --warpers auto --compact
```

This returns **2,250 Casimir Crystals/min** from 81 Mk.III assemblers with
12 coaters and 487.5 Mk.III cans/min via a requester box. Omit `--compact` or
replace it with `--dense` to compare the same production plan:

| Second pass | Tight selection | Empty ground cells | Width–height gap | Buildings |
| --- | --- | ---: | ---: | ---: |
| Off (default) | 245 × 43 | 8,218 | 202 | 2,075 |
| `--compact` | 63 × 63 | 1,250 | 0 | 2,432 |
| `--dense` | 80 × 42 | 859 | 38 | 2,200 |

Chemical arrays can fold too. For example, pin the Fire Ice recipe:

```sh
python -m dsp Graphene --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --compact --warpers auto --proliferator 3 --spray-delivery auto --recipe Graphene=32
```

The [chemical layout](docs/compact.md#chemical-plants) folds four lines of 25
Quantum Chemical Plants into an **84 × 84** selection instead of 427 × 43.
Supply 24,000 Fire Ice/min through the ILS and 1,000 Proliferator Mk.III/min
through the requester box. The ILS receives **24,000 Graphene/min** and
**12,000 Hydrogen/min** on separate belts. Keep both outputs moving.

For Antimatter, use a station limit with joint search to enable parallel
collider lines:

```sh
python -m dsp Antimatter --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --compact --warpers auto --proliferator 3 --spray-delivery auto
```

One ILS serves [four lines of 22 colliders](docs/arrays.md#miniature-particle-colliders).
Supply 10,560 Critical Photons/min and 528 Mk.III cans/min. The requester box
needs logistics bots and an in-range proliferator provider. Drain **10,560
Antimatter/min and 10,560 Hydrogen/min** independently. Both use filtered
return belts; only Antimatter counts toward the target rate. `--compact`
changes the 421 × 43 selection to [93 × 104](docs/compact.md#particle-colliders);
`--dense` uses 211 × 37 instead. **Place the tall fold's paste cursor exactly
on the equator (row 0)**, not just near it.
Keep the exported orientation and repeat east–west only. If you use
`--latitude`, instead follow the actual signed cursor row in the report.

For [stacked labs](docs/compact.md#stacked-matrix-labs), the second pass
routes by ground-level tower bases without changing their heights:

```sh
python -m dsp 'Electromagnetic Matrix' --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --dense --warpers auto --proliferator 3 --spray-delivery auto
```

This ILS returns **28,800 blue matrices/min** from four lines of twelve
15-high towers (720 labs). Supply 28,800/min each of Magnetic Coils and
Circuit Boards through the ILS and 1,440 Mk.III cans/min through the
requester box. The ILS has one spare storage slot but **no free belt port**.
The box needs bots and an in-range proliferator provider. Forcing
`--spray-delivery ils` uses that slot and a port for 1,080 Mk.III cans/min,
leaving three lines that return 21,600 matrices/min.
`--dense` moves all four lines to one side of the station: the selection
shrinks from 173 × 43 to **76 × 37** and empty ground drops from 5,109 cells
to **604**. `--compact` instead bends each line into two runs of six towers
for a **56 × 64** selection at the same rate.

White science needs **two production stations**, not a single larger lab row:

```sh
python -m dsp 'Universe Matrix' --optimize throughput --station ils --max-stations 2 --research all-no-fog-machines --dense --warpers auto --proliferator 3 --spray-delivery auto
```

This [Universe Matrix array](docs/universe.md) returns **21,600/min**. One
pair of ILSs serves three banks of 60 towers, 15 Matrix Labs high. Supply
21,600/min **each** of the five colored matrices and Antimatter, plus 2,520
Mk.III cans/min. The eastern ILS also feeds the spray coaters. Both hubs
request warpers in regular storage. `--dense` tightens the selection from
462 × 50 to **432 × 44** without changing production. `--search rows`
retains the simpler two-tower design at 240/min. This large array needs
unlimited facilities per paste; lower construction limits still apply.

For **research-mode science consumption** (labs burning matrices for hashes,
not producing items), use `--science`:

```sh
python -m dsp --science --optimize throughput --station ils --max-stations 1 --research all-no-fog-machines --dense --warpers auto --proliferator 3 --spray-delivery auto
```

This [research-mode array](docs/science.md) feeds 12 double-sided arms
(360 towers × 15 Matrix Labs = 5,400 labs) from one ILS, consuming
**86,400 Universe Matrices/min** for **97,200,000 effective Hash/min**
(1,620,000 Hash/s) at Research Speed L3 and 900 hashes/matrix. One requester
box supplies 1,440 Proliferator Mk.III/min for the +25% extra-hash bonus, and
regular ILS storage handles warpers. `--dense` tightens 207 × 66 to **179 × 74**.
Use `--matrix blue,red,yellow,purple,green` for colored matrices (up to all
five on one ILS). Both Matrix Lab and Self-evolution Lab research at 1× speed.

The second pass also reroutes eligible assembly, smelting, chemical, collider
and refinery lines, including [ordinary Plasma Refining](docs/refinery.md#ordinary-plasma-refining-is-not-a-loop).
`--compact` balances area and squareness; `--dense` prioritizes
unused ground area. Extra belts cannot earn space credit. Both keep throughput and
service roles, respect the building budget and per-paste limits, and retain
the original stamp if no eligible alternative improves it. Read the new belt
hookups after folding. The report measures the actual selection **per stamp**,
not its repeat pitch or the result of `--combine` packing. See [folding and
scoring](docs/compact.md) for the geometry, occupancy and fallback rules.

## How far does the search go?

```sh
python -m dsp Processor --rate 30 --inputs raw --search joint --combine
python -m dsp Graphene --rate 240 --search joint --proliferator 3 --search-budget 32 --format report
```

- `--search rows` compares equipment tiers and repeatable rows of
  1–40 machines or lab towers. Pinned feedback recipes use a dedicated
  single-loop layout instead; joint search with a station cap also compares
  multiple independent loops on one station. For Universe Matrix, ordinary
  rows have one or two towers with dedicated end outputs. Joint search can
  instead connect many towers to the same two production stations.
  The fastest allowed belt draws no power. Sorter comparisons account for both
  directions and actual reach; power optimization includes all allowed tiers.
- `--search joint` (default) keeps those options and searches alternative recipes,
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
  Each group uses **one repeatable design**, except that direct pizza
  throughput can fill gaps with smaller stamps using the same delivery mode.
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

- Use flat, clear ground. By default, stay near the equator with rows
  running east–west. For `--latitude`, `--pizza` or a **tall collider fold**,
  follow the reported cursor and orientation instead. Standalone repeat
  pitches include station clearance. Connect **each module** to power, even
  for a combined paste. Separate port coordinates
  start at the southwest corner of the reserved tile. Subtract the reported
  selection offset to get coordinates from the pasted selection's southwest
  corner. Combined port coordinates already use the selection origin.
- Outside pizza mode, small station factories can use `--combine`. Packing
  is a separate step bounded to 480 by 84 cells, the per-paste research limit
  and any requested latitude band. A *single*, already verified tall
  collider stamp can be exported with `--combine` unchanged, not packed
  with other stamps. If packing fails, omit `--combine` and place separate rows.
- Stations use local demand/supply, plus remote demand/supply for ILS. These
  settings also trade intermediates with the wider network. For an isolated
  raw chain, isolate that network or change remote intermediate slots to
  storage as needed. Supply warpers for interstellar shipments.
- Product and ordinary ingredient slots request **20,000 per item in ILS** or
  **10,000 in PLS**, subject to the save's storage research. Only incoming
  Proliferator Mk.III (**2,000**) and Space Warpers (**500**) use smaller
  buffers. Mk.I and Mk.II inputs and all outputs request maximum storage.
- **Auto-replenishment is on** for station drones, ILS vessels and distributor
  bots, including proliferator and warper delivery. Keep the corresponding
  vehicles in your inventory; blueprints do not supply them. Charging is set
  to the maximum: **300 MW per ILS, 60 MW per PLS, 9 MW per distributor**. These
  are limits, not constant loads. Allow grid headroom for charging peaks; the
  reported power includes standby draw but excludes variable charging.
- Rates assume sustained supply, output removal, enough power and adequate
  logistics capacity. They are planning targets, not in-game throttles. The
  model does not simulate vessel travel, drone loading, bot range, charging
  or terrain. Stack heights are limits; actual loads depend on ongoing flow.
- Extraction and charging full accumulators are external. Stochastic
  fractionation and arbitrary cycles between machines are unsupported. Only
  the explicitly selected positive-return refinery loops above are modeled.
  Locked or unsupported requests fail with an explanation.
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

```python
stamp = generate("Circuit Board", 120, latitude=-40)
print(stamp.latitude.row, stamp.latitude.segments, stamp.modules[0].blueprint)
wedge = generate("Circuit Board", optimize="throughput", pizza=True, slices=20, hemisphere="north")
print(wedge.rate, wedge.hemisphere_rate, wedge.planet_rate)
print(wedge.combined_blueprint())
```

`wedge.pizza` describes the sector. `wedge.placements` contains every actual
copy with its band index (equator first), local offsets, fitted row and
half-open bounding box. A pizza module represents a design, not a standalone
paste: export only `combined_blueprint()`. Rates and counts are per wedge;
`planet_rate` assumes identical production in the opposite hemisphere.

For research-mode Matrix Labs consuming matrices instead of producing items,
use `dsp.generate_science(matrices=None, rate=None, research_speed=None,
hashes_per_matrix=900, ...)`. `result.science` (a `dsp.Science` instance)
reports `matrices`, `research_speed`, `hashes_per_matrix`, `base_hash_rate`,
`hash_rate`, `base_hash_per_sec` and `hash_per_sec`, while
`result.station_flow` reports `delivered`, `feed_ports`, `feed_capacity` and
`feed_equivalents`. See [research-mode documentation](docs/science.md).

`generate` also accepts `imports=[...]`, `recipes={item: recipe_id}`,
`supply={item: rate}`, `budget=...`, `use=[...]` and `mass_construction=...`.
For a seeded refinery, for example, use `generate("Hydrogen", 60,
recipes={"Hydrogen": 58}, startup="manual")`. `factory.seeds` gives the
recommended one-time stock by item across all repetitions; `module.seed` is
per stamp. `module.stage.feedback` describes the recycled item and priority
return. `stage.inputs` and `stage.outputs` are net; use `stage.gross_inputs`
and `stage.gross_outputs` for actual machine transfers per craft.

For station-limited throughput, omit the rate and pass `optimize="throughput"`,
`max_stations=1` and optionally `warpers="auto"`. `factory.stations` counts all
placements. Inspect `factory.station_flow` for `returned`, `product_ports`,
`capacity`, `belt_equivalents` and per-hub port roles. When automatic spray
feeds are ranked for throughput, `factory.auto_feeds` reports the `reused`,
`boxes`, `dedicated` and `exposed` counts including repeated stamps.
Override research with `pile_sorter_level=...`, `station_stacking=...` and
`vertical_construction=...`; `max_lab_height=...` only restricts this search.
`module.lab_layers` gives tower heights, `module.count` includes all labs per
stamp. Use `dsp.dumps_research` and `dsp.loads_research` for JSON profiles.

Use `proliferator=3`, `spray_target="both"`, `spray_mode="auto"`,
`spray_recipes=[50]`, `spray_delivery="box"` and `self_spray=True` for the
corresponding CLI controls. `compact=True` or `compact="dense"` enables a
second pass. Inspect `factory.compaction` for each module's before/after
shape, number of alternatives tested and fallback reason.
The API defaults to `research="all"`, `search="joint"` and `search_budget=64`. Pass
`search="rows"` for ordinary rows only. Inspect `factory.search`
for coverage and `factory.spray_rate` for external coater demand. A module's
`stages` contain aggregate rates across its repetitions. For a shared module,
`parts` lists its equipment and `row.capacity` is terminal items/min per stamp;
for other modules capacity is recipe cycles/min per stamp.

Invalid or infeasible requests raise `ValueError`. For a command outside the
checkout, install with `python -m pip install .` in a virtual environment and
use `dsp-opt` instead of `python -m dsp`. Run the tests with `python -m unittest`.

## License

MIT. See [LICENSE](LICENSE).
