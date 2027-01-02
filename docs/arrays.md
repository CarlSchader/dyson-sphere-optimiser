# Parallel production lines

With `--max-stations` and joint search, the optimizer also considers **arrays**:
several production lines sharing the same station hardware, not separate
station stamps placed next to each other. Most arrays use one ILS or PLS,
with up to twelve physical ports. [Universe Matrix](universe.md) uses two
production stations for its seven cargo types. `--search rows` opts out.
A station cap is sufficient to run the throughput objective without a
building or supply cap.

```sh
python -m dsp Processor --optimize throughput --station ils --max-stations 1 \
  --proliferator 3 --warpers auto --format report
python -m dsp 'Iron Ingot' --optimize throughput --max-stations 1 --format report
python -m dsp 'Titanium Ingot' --optimize throughput --max-stations 1 --format report
```

## Paired box-fed smelters

`--station box` uses a separate, station-free array search for smelting
recipes with one ingredient and one product. No station cap is needed.
The default `--search joint` compares these designs with ordinary rows.
Use `--search rows` to keep the single-row layout.

```sh
python -m dsp 'Iron Ingot' --rate 360 --optimize footprint --station box --dense \
  --proliferator 3 --cap belt1 --cap sorter1 --cap 'Arc Smelter'
```

This uses **one Iron Ore requester**. One belt serves the first row, turns
around the far end of the bank and feeds the second row on its way back.
The ore passes through one coater before any pickup. The two rows share a
separate, coated output belt. The spray requester fits in the unused input
position. The 16 × 11 selection contains five Arc Smelters, two coaters and
three distributors. At 360 ingots/min it needs 288 ore/min, within a single
Mk.I belt's 360/min limit. The return belt, not the ore feed, is full.

Sharing depends on the recipe, pile height, depot connection and equipment,
not the product name. For example, with the same caps, one Stone belt can
serve 225 Glass/min but not 226. A splitter under a depot releases unstacked
cargo; with a sorter-fed depot the extractor's rate and pile limit apply as
well. A through belt does not itself require Splitter research. The search
retains independent feeds when they serve more machines or score better.

```sh
python -m dsp Steel --rate 720 --optimize footprint --station box --dense \
  --proliferator 3 --spray-mode extra --spray-delivery box \
  --cap belt2 --cap sorter2 --cap 'Arc Smelter'
```

This makes **one 57 × 15 selection** (61 × 18 repeat pitch) with 29 Arc
Smelters and 364 buildings. Fifteen smelters face fourteen across a single
Steel return belt. Their output sorters are staggered so every arm unloads
onto a different belt cell. The machines could make 725 Steel/min with
Mk.III extra products, but the unstacked Mk.II output belt caps the design
at **720/min**. Empty the Steel supply box fast enough to keep it moving.

With the above caps, one shared feed can make up to 300 Steel/min.
At 600 Steel/min, two feeds suffice for twelve smelters each. At 720/min the array needs
1,728 ingots/min, more than two unstacked belts can carry. Each outside
lane is then split into two separate runs supplied from opposite ends.
The four requesters serve groups of 8, 7, 7 and 7 smelters; the runs stop
at their final pickup, without crossing or merging. Only the centre return
serves both rows. One additional box supplies 40.8 Mk.III proliferator/min
to the four input coaters and the output coater. Replacing the sorter cap
with `--use 'Pile Sorter'` at full research lets **one** piled Mk.II feed
supply all 29 machines and reduces the five coaters to two.

The search tries up to 40 machines per bank, costs each [depot connection](blueprint-format.md#box-transfers)
and checks the individual feed limits before applying the common output and
spray limits. `--dense` and `--compact` can shorten the coater approaches
and turn the spray ramp along the row. Restricted research, a tighter budget
or a different latitude may require repeats. Multi-ingredient smelter recipes
such as Titanium Alloy retain the ordinary row layout.

## How to read the result

With full research and direct inputs, the first example uses one ILS and
240 Re-composing Assemblers. Each of four lines takes two ingredient belts and
returns one Processor belt. Each ingredient belt provides 7,200 items/min;
there are two Circuit Boards and two Microcrystalline Components per cycle.
That permits 3,600 cycles/min per line. Mk.III extra products turns those
cycles into **4,500 Processors/min per line**, or **18,000/min** overall.
The four return belts are *rated* at 28,800/min; the larger number is not
the production rate. Supply 28,800/min of each component and keep the
requester box supplied with 1,260/min of Proliferator Mk.III. This includes
coating all 18,000 outgoing Processors, which does not boost their production.
Use `--spray-target inputs` to omit the four return coaters and reduce demand
to 960/min. The ILS can request warpers in a regular slot without using a
thirteenth port.

Other direct examples with all research, one ILS, and no spray:

| Product | Ingredient ports | Return ports | Product/min |
| --- | ---: | ---: | ---: |
| Iron Ingot | 6 | 6 | 43,200 |
| Titanium Ingot | 8 | 4 | 28,800 |
| Processor | 8 | 4 | 14,400 |
| Electric Motor | 9 | 3 | 10,800 |
| Electromagnetic Matrix | 8 | 4 | 28,800 |
| Antimatter (74) | 4 | 4 + 4 Hydrogen | 5,280 |
| Deuterium (`--recipe Deuterium=40`) | 6 | 6 | 15,840 |
| [Deuterium (115)](fractionation.md) | 5 | 5 | 27,720 expected |
| Strange Matter (104) | 9 | 3 | 495 |
| Refined Oil (16) | 4 | 4 + 4 Hydrogen | 3,000 |

The titanium array puts one ore belt on each outer edge of a three-belt
bundle. Each bank draws only from its own ore belt, while both banks put
material onto the common ingot belt. A plain pair of ore and ingot belts
would leave half the ingot belt unused. A product-heavy recipe can use the
reverse arrangement. A repeated belt needs a new **port**, not another
storage slot for the same item.

These are gross production rates into station buffers. Connect power, keep
imports flowing and outputs moving, and remove **all** surplus, including
filtered co-products. Vessel and drone availability, warper traffic, travel
times, station charging, transient belt starvation and storage overflow are
not simulated. Use flat terrain near the equator, long axis east–west, and
respect the displayed repeat pitches unless targeting a [specific latitude](latitude.md)
or a [pizza slice](pizza.md); then use the reported placement instructions.

## Miniature Particle Colliders

```sh
python -m dsp Antimatter --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --compact --warpers auto --proliferator 3 --spray-delivery auto
```

Four **independent** lines of 22 colliders use all twelve ports. Each line
consumes 2,640 Critical Photons/min and returns 2,640 Antimatter/min and
2,640 Hydrogen/min **on separate filtered belts**. The station therefore
receives **10,560 Antimatter/min**, plus the same amount of Hydrogen.
Provide an outlet for both or production will stall. Select Hydrogen with
`--recipe Hydrogen=74` to count it as the target instead.

Mass-energy Storage (74) permits speedup, not extra products. Each collider
performs 60 cycles/min with Mk.III speedup, 30 without it. Coating the
inputs and both outputs takes **528 Mk.III cans/min** from a single
requester box. Supply logistics bots and an in-range proliferator provider.
The ILS requests warpers in regular storage. Forcing `--spray-delivery ils`
under the same station cap reserves an outgoing port for canisters, leaving
room for three lines and 7,920 Antimatter/min. For the [tall compact layout](compact.md#particle-colliders),
place the cursor **exactly on the equator** unless a different `--latitude`
was requested and validated. Do not rotate the stamp. `--search rows` retains the
ordinary single-row alternative: 40 colliders at 4,800/min, no array to fold.

The input belt can be the limiting factor **before** line length. With the
same options, Deuterium uses six two-belt lines with 15 colliders apiece:
7,200 Hydrogen/min per line already fills a four-high Mk.III feed. Total
output is **21,600 Deuterium/min**. With `--spray-mode speed`, Strange Matter
uses three four-belt lines with 22 colliders each, returning **990/min**.
For the Deuterium collider example, pin `--recipe Deuterium=40`.
Joint search also considers [Hydrogen fractionation](fractionation.md),
whose output is an expected average and whose net Hydrogen cost is lower.

## Placement and capacity model

- `dsp/_fanout.py` enumerates compatible assignments of station sockets to
  parallel arms. It anchors a central east line and tries subsets with a
  central west line and outer lines above or below it, normally twelve cells
  away. North and south approaches turn east or west; west-facing lines rotate both axes
  and their sockets. The four-belt case has a separate west approach to
  clear the outside bend. Two-, three- and four-belt bundles permit at most
  six, four or three arms respectively, before service ports. No two cargo
  paths can take the same port or ground cell.
- `dsp/array_lines.py` explores machine counts on a bank up to 200 cells
  long, stopping at saturation. Assemblers and smelters can use two
  staggered banks for two or three lanes or one bank between two pairs of
  belts for four lanes. A second three-lane option duplicates the limiting
  side of a two-material recipe as described above. Two- and three-lane
  chemical production and ordinary three-lane Plasma Refining use a single
  wide bank (up to 25 plants). Collider banks use a nine-cell pitch and up
  to 22 machines, with both asymmetric housing and offset sorter sockets
  rotated on reversed passes. A [compaction pass](compact.md) can reroute
  eligible lines without changing quantities, service roles or co-product
  flows. Pinned X-ray Cracking and Reformed Refinement use [separate seeded banks](refinery.md)
  with internal priority returns; only net overflow reaches the station.
  [Three-lane matrix arrays](compact.md#stacked-matrix-labs) permit up to
  33 ground-level lab bases per straight arm, with tower heights limited by
  Vertical Construction and `--max-lab-height`. Folding counts the bases,
  not the floors. Both Matrix Labs and Self-evolution Labs use two input
  belts and one return per line for the first five science recipes.
- [Universe Matrix](universe.md) has six ingredients. Its separate array
  generator shares two production hubs across multiple towers, with a
  continuous output collector for each bank. These aren't three-lane folds.
- [Research-mode science arrays](science.md) (`--science`) feed 1 to 5
  matrix belts into research-mode Matrix Labs (`recipe=0, params=(2, 0)`)
  with zero output belts, supporting up to 12 arms on one ILS for white
  science and up to 2 arms for all five colored matrices.
- [Critical Photon arrays](photons.md) (`Critical Photon`) place facing
  pairs or single rows of Ray Receivers (`2208`, `params=(1208,)`) T-merging
  unstacked port-0 photon taps into shared return belts, with optional
  shared lens trunks and concentric `--polar` rings across Bands 4–7.
- Material permutations are compared for the actual local sorter reaches,
  directions, [stack levels](research.md) and adjusted quantities. A
  shared belt is charged once across the full arm. Duplicated outer belts
  are capped separately for their own bank. Each physical facility contributes
  to power and cost; upper labs use only the base's sorters. The station
  approaches, power bridges and far ends are all part of the construction
  bill. The factory solver applies the per-paste limit to the complete stamp.
- `dsp/arrays.py` prices full port bundles, including any auxiliary service.
  Each tested array uses the same line design and length on every arm.
  It can discard an approach when another for the same arms and services
  takes no more buildings or space at any line length. It does not combine
  arbitrary different-size lines, solve every path around the station, or
  try every possible use for spare ports. A station-capped plan can still
  use ordinary rows, [spatial modules](spatial.md), or [direct transfer
  groups](shared.md). These remain alternatives for unsupported arrays,
  including four-lane chemical plants and most recipes with four or more
  ingredients. The search is bounded; the global gap is unknown.

## Shared services

Every selected physical lane crosses a coater on the station side of all
its machines: before the first pickup on an ingredient feed, after the last
discharge on a return. Duplicate belts and co-products use separate coaters;
fully pre-coated ingredients don't need another one. A stage inheriting its
entire bonus with no local coating needs no spray source or self-loop.
`dsp/array_spray.py` feeds the local coaters from **one** source
via elevated transverse belts, routed around the south edge for a second
crossing. Its cap applies to the whole array, including any box extraction
or self-feed constraint. The logistics option can reuse a matching station
with a free storage slot and a clear belt approach. For example, [Energy
Exchangers](charging.md) can feed spray from the spare upper east port
alongside the two cargo belts. A busy port or a self-spray loop can require
a north approach instead. An additional spray hub, when needed, counts
against `--max-stations` too. External
spray and distributor delivery free the cargo station's ports. Follow the
[priming and hookup instructions](blueprint-format.md).

With `--latitude`, that service can change which arrays fit. Even two extra
rows at the spray inlet can shift the cursor relative to the whole factory,
putting a distant bank across a tropic or out of reach of its power towers.
Straight arrays place requester boxes beyond the actual cargo and warper
fittings. With two spray crossings the planner tries feeding from either
side, and turns the elevated belt just south of the occupied approaches.
It uses the original longer route if neither side has a clear powered site.
This does not require `--compact`. For a single eastern spray bus without
self-spray the latitude search also tries an alternative approach from a
free station port or a box. In throughput runs,
automatic delivery maximizes production first, so an exposed inlet can win
if the search finds no equally productive automated layout within the limits.
Fixed-rate runs still minimize their requested cost (buildings, footprint
or power).

```sh
python -m dsp Processor --optimize throughput --research all-no-fog-machines \
  --station ils --max-stations 1 --proliferator 3 --warpers auto --latitude -40
```

Here three lines of 90 Mk.III assemblers return **10,125 Processors/min**.
The ILS requests both ingredients and warpers. A requester box supplies
**708.75 Mk.III cans/min** to all nine coaters, leaving no manual spray inlet.
At `--latitude 60`, two shorter lines return **3,975/min** instead.

[Warper service](warpers.md) is checked separately for every ILS, even a
spray-only ILS. A manual feed or distributor uses an incoming port and may
reduce the number of full arms. For example, forcing `--warpers box` in the
iron example leaves five complete lines producing 36,000/min. See [station
allocation](station-allocation.md) for repeated stamps, simultaneous caps,
and the throughput tie-breaks. At equal maximum throughput, `--warpers auto`
on ILS factories first favors fewer manual hookups across automatic services.
Remaining automatic spray ties prefer a free slot and port on the production
hub, then a requester box, then a separate hub, then a manual inlet. The optional [compaction pass](compact.md)
can then refold eligible station arrays without changing their rates.

`tests/test_arrays.py`, `tests/test_collider_arrays.py` and the lab, chemical
and refinery compaction tests read back saturated arrays, follow all twelve
chains to their actual station sockets, and check power, per-belt loads,
services and construction limits.
Representative long, mirrored, sprayed and stacked exports also passed
independent DSP Workshop decoding and placement diagnostics including
repeated stamps and narrowest grid spacing through 15.12° latitude.
These are offline checks, not in-game tests.
