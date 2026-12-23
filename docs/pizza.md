# Repeat a station factory around a hemisphere

`--pizza` generates **one blueprint for one wedge** of a standard radius-200 planet. It selects machine counts, station modules and repeats against the space in that wedge. Belts, sorters and their two endpoints stay in one latitude band. Separate modules exchange cargo by logistics station, not by a belt crossing a tropic. For a single blueprint centered *at a particular latitude* instead, use [`--latitude`](latitude.md).

```sh
# One of 20 northern wedges: maximize finished Boards per minute at default research.
python -m dsp 'Circuit Board' --pizza --optimize throughput > north.txt 2> north-report.txt
# Generate a separate southern wedge, even if the targets are identical.
python -m dsp 'Circuit Board' --pizza --optimize throughput --hemisphere south > south.txt
# Fixed target including all upstream production, no more than four stations per wedge.
python -m dsp Processor --inputs raw --rate 60 --pizza --max-stations 4 > processor.txt
# Use a narrower wedge and smaller stations; return only the report on stderr.
python -m dsp 'Iron Ingot' --pizza --slices 40 --station pls --optimize throughput --format report
```

## Pasting and repeating

1. Open the blueprint in game. Use a clear, buildable site; the solver does not see terrain, veins, obstacles or existing buildings. Start at the **equator** and a longitude that is a major-grid meridian in *all* included bands (e.g. 0° longitude). The blueprint's cursor is the **west, equator corner**, not its midpoint. Place that cursor on the intersection. The default file extends north; `--hemisphere south` extends south from the same equator. Keep the exported orientation. Do not rotate, mirror or drag an equatorial module into another ring.
2. To paste the next identical copy, move the cursor **east along the equator** by the repeat **pitch**, sharing the previous copy's eastern boundary. At 20 slices this is **50 small cells**, or ten five-cell segments, **not 51** (the selection includes both boundary lines). After twenty pastes the last eastern edge meets the original western edge. You need *one paste per wedge*, not separate pastes of its internal modules. Paste the southern file separately with the same set of meridians. If the ghost is red, check the equator corner, hemisphere, orientation, buildable ground and occupied area before overriding anything.
3. Supply power, station logistics and the listed items; handle all surplus. Populate ships, drones, distributors and warpers as needed. A PLS wedge needs same-planet logistics or a separately supplied landing hub. Distributed power, travel times, recharge times and mining/shipping capacity are not supplied or guaranteed by the plan. Follow the report's instructions for any one-time feedback seed; it is not steady production or a continuous import. Try one wedge and its neighbour in a spare save before covering a planet.

| Slices per hemisphere | Advance east at equator | Band pitches (small cells, equator first) | Poleward edge |
|---:|---:|---|---:|
| 2 | 180° | 500 / 400 / 300 / 250 | 64.8° |
| 4 | 90° | 250 / 200 / 150 / 125 | 64.8° |
| 5 | 72° | 200 / 160 / 120 / 100 | 64.8° |
| 10 | 36° | 100 / 80 / 60 / 50 | 64.8° |
| **20** | **18°** | **50 / 40 / 30 / 25** | **64.8°** |
| 40 | 9° | 25 / 20 / 15 | 55.8° |

The first ring has 200 native longitude **segments**, or 1,000 small build cells around the whole parallel. The next rings have 160, 120 and 100 segments. Ring heights are 80, 50, 25 and 25 rows. Forty copies stop at the third ring: a 12.5-cell fourth-ring pitch cannot repeat on integer grid points. The poles are not included; for concentric polar-ring Critical Photon farms across Bands 4–7, see [`--polar`](photons.md). The [grid model](latitude.md) and [native area record conventions](blueprint-format.md#latitude-and-multi-area-pizza-slices) give the exact geometry.

## Reading the result

- `--rate`, `--supply ITEM=RATE`, `--budget`, `--max-stations` and the research building limit all apply to **one complete slice**. The bill includes its belt nodes, auxiliary services and every installed repeat. Do not read a per-slice supply as a planet-wide supply. Hemisphere and equal-production planet figures are projections: repeat the stock, production, power and transport as well as the buildings. Generate and check the opposite hemisphere before using its totals.
- For example, the first command currently returns **56,520 Boards/min** with **2,216 buildings and five ILS**, using all four rings (1,130,400/min if twenty copies receive full supply). At 60/min the raw Processor example fits four station modules and 101 buildings: feed 120 Iron Ore, 180 Copper Ore and 480 Silicon Ore/min. These are feasible search results with the listed settings, not promised maxima for all versions and configurations.
- `--optimize throughput` prioritizes the final net export rate. Equal rates compare automatic spray sources, then nominal module footprints and building count. The sum of those module repeat pitches is **not occupied wedge area**: rotations and shared empty station-clearance margins change how they pack. A physically empty band can be legitimate. Products, co-products, recycle and seed are accounted separately. Surplus can block the factory if it is not removed.
- In Python, use `generate(..., pizza=True, slices=20, hemisphere='north')`. `result.placements` has a band, integer translations and the physically fitted row for **each copy**. Internal stamps may differ by latitude or rotation; `result.modules` describes the hardware and its aggregate scheduled production. Export the complete `result.combined_blueprint()`, not individual `module.blueprint` strings. Empty rings stay in the native area table.

## What the bounded solver does

`dsp/pizza.py` measures each candidate from its actual building and sorter poses, tries four cardinal rotations and samples station shelves in each band. Longitude translations can share unused parts of nominal repeat pitches. Clearance-inclusive rectangles must stay inside a single ring, without overlap, and leave meridian and tropic seams clear. Station centres have a separate spherical exclusion check within, between, and across repeats of the wedge; an equator margin separates northern and southern stations. Each tested row must retain its priced sorter reach, belt and port graph, power coverage, building count and capacity at its actual latitude. Merely fitting an estimated rectangle is not enough.

`dsp/pizza_allocation.py` chooses a partition covering every active recipe exactly once; a shared group cannot claim an intermediate already made by another chosen group. It normalizes group capacity to final products/minute and checks complete combinations in placement order. A stamp that fits alone can still fail with its neighbours. For throughput, the homogeneous-group search tries exact fractional bottleneck rates subject to supply and installed resources. A direct, single-stage job can add up to two further stamp designs in unused sites without moving the first choice, changing spray source or exceeding caps. Production is split across those designs in proportion to their installed capacity; it is not counted once per design.

This is not arbitrary polygon packing or proof of a planetary optimum. Large families are sampled (typically 8–20 designs per group), and each rate search can stop after 1,024 states or 96 failed joint packings. Tiny menus of up to 12 alternatives exhaustively compare group cuts against the available pose oracle; that oracle itself uses only sampled shelves and greedy packing orders. `--search-budget` separately controls how many recipe/proliferation policies to consider; it does not make placement exhaustive. Full raw chains with many spray policies can take substantially longer than direct products. On failure try fewer slices (a wider wedge), smaller PLS where appropriate, fewer stages, a lower fixed target or less restrictive caps. No belts may be left for external spray, warpers or startup, and `--compact`/`--dense` are separate from wedge packing.

Regression tests reconstruct station positions from native area records, including all meridian neighbours and the opposite equator seam. Representative exports have also been checked with independent blueprint readers and spherical geometry diagnostics. These are offline checks, **not an in-game paste test**.
