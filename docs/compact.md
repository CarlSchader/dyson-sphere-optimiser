# Compact production arrays

`--compact` and `--dense` are optional **second passes**. The optimizer
first solves the normal production and layout problem, including the station
and building budgets. Only then does it try other physical routes for each
selected [parallel array](arrays.md) or [seeded refinery loop](refinery.md).
The original stamp is always a candidate.
Neither option is needed to get the full production rate.
[Box-fed smelter pairs](arrays.md#paired-box-fed-smelters) and ordinary
closed box rows can also shorten their belts and turn the spray feed
sideways. `--combine` can then [fit those rows around each other](#combined-box-factories).

```sh
python -m dsp 1126 --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --proliferator 3 --spray-delivery belt \
  --warpers auto --compact --format report
```

This Casimir Crystal example pins an exposed spray belt to compare the same
hardware. Automatic delivery instead picks a requester box at the same rate.
Omit `--compact` or replace it with `--dense` to compare. In Python use
`generate(..., compact=True)` or
`generate(..., compact="dense")`; the default is `False`.

| Choice | Tight selection | Empty ground cells | Width–height gap | Buildings |
| --- | --- | ---: | ---: | ---: |
| Original | 245 × 41 | 7,735 | 204 | 2,071 |
| `--compact` | 63 × 63 | 1,260 | 0 | 2,428 |
| `--dense` | 80 × 42 | 869 | 38 | 2,196 |

All three return **2,250/min** to one ILS. They have 81 Mk.III assemblers,
324 pile sorters, nine ingredient feeds and three product returns, each
carrying 750 crystals/min. The twelve coaters use 487.5 Proliferator Mk.III
per minute from one external belt, including the three output coaters for
the default `both` target. The ILS requests warpers in its fifth regular
slot. With `--spray-target inputs` the same output uses nine coaters and
450 cans/min. Spraying only the outputs of this direct recipe doesn't boost
production. Supply materials and power and keep draining the station;
transport delays are not simulated.

## Chemical plants

```sh
python -m dsp Graphene --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --compact --warpers auto --proliferator 3 \
  --spray-mode speed --spray-delivery auto --recipe Graphene=32 --format report
```

The fire-ice recipe has **two outputs**. Each of four lines takes 6,000
Fire Ice/min and returns 6,000 Graphene/min and 3,000 Hydrogen/min on
separate filtered belts. Keep draining **both** outputs. All twelve ports
are occupied; the ILS can request warpers in storage, while one requester
box supplies 1,000 Mk.III cans/min to the twelve coaters. Keep that box
stocked and powered. The 24,000/min Graphene figure counts only Graphene,
not Hydrogen or the unused capacity of the four return belts.

| Choice | Tight selection | Empty ground cells | Buildings |
| --- | --- | ---: | ---: |
| Original | 427 × 30 | 7,418 | 3,179 |
| `--compact` | 84 × 84 | 1,534 | 3,277 |
| `--dense` | 190 × 31 | 847 | 2,791 |

The 84-cell square contains all 100 Quantum Chemical Plants and 44 Tesla
Towers. Each 25-plant line makes three passes of nine, eight and eight
plants. Alternating their orientation pairs the backs of adjacent plants,
leaving the sorter sockets facing the belts. `--dense` instead places four
straight, closely spaced lines on the same side of the hub. With
`--compact --budget 3179`, two passes fit in 112 × 56 cells instead of the
square. All these choices keep the same production and service requirements.

## Stacked matrix labs

```sh
python -m dsp 'Electromagnetic Matrix' --optimize throughput --station ils \
  --max-stations 1 --research all-no-fog-machines --dense --warpers auto \
  --proliferator 3 --spray-mode speed --spray-delivery auto
```

One ILS serves four independent lines. Each line has **12 ground bases**, each
supporting a tower **15 Matrix Labs high**. With Mk.III speedup, the 180 labs
on each line deliver 7,200 blue matrices/min, filling a four-high Mk.III
return belt. Supply the entire factory with **28,800 Magnetic Coils/min** and
**28,800 Circuit Boards/min**. Eight input belts and four product belts use all
twelve station ports. Warpers use regular ILS storage. Although **one of
five storage slots is free**, a spray belt from the station would need a
thirteenth physical port. Automatic delivery therefore uses a requester box
for **1,440 Proliferator Mk.III/min**. Supply logistics bots and an in-range
provider.

To supply everything from the ILS, replace `--spray-delivery auto` with
`--spray-delivery ils` in the command above. The station now requests
**1,080 Mk.III cans/min** through its remaining storage slot and sends them
to the nine coaters on one outbound belt. That leaves room for three whole
production lines, returning **21,600 matrices/min**. The station uses ten
ports: six ingredients, three returns and one spray feed. The two spare
ports cannot serve another three-belt line.

| Choice | Tight selection | Repeat pitch | Empty ground cells | Buildings |
| --- | --- | --- | ---: | ---: |
| Original | 173 × 30 | 176 × 38 | 2,858 | 2,071 |
| `--dense` | 76 × 37 | 77 × 39 | 605 | 1,913 |
| `--compact` | 56 × 64 | 56 × 68 | 1,141 | 2,210 |

`--dense` puts all four straight lines on the same side of the station, with
five cells between adjacent tower centres and power poles behind the labs.
`--compact` instead turns each line back on itself after six towers, using
six-cell spacing and poles in the gaps. That layout is closer to square,
but its longer belts cost more buildings. Both still return **28,800
Electromagnetic Matrices/min**. Use the **repeat pitch**, not the tight
selection dimensions, to leave clearance between neighboring stamps.

Only the bottom lab accepts sorters. Extra floors increase the number of
machines, power and building cost, **not** the number of belts or sorter
connections. This example has 720 labs but only 48 sets of three cargo
sorters, plus one sorter for the requester box. A fold preserves the sequence
of tower heights along each line. For example, `--max-lab-height 8` can
maintain the same rate with 23 towers per line: 19 eight-high followed by
four seven-high. The stack stays upright when the next pass reverses
direction. Every upper lab is linked to the one directly below it.

This folding pattern applies to three-lane matrix production (blue through
green) with either lab tier. The six-input [Universe Matrix](universe.md)
array has its own two-station routes. It tightens the gaps between tower
pairs and banks without folding the six ingredient belts. In the linked
example, `--dense` changes the selection from 462 × 50 to 432 × 44,
keeping the same 180 towers, three collectors and 21,600 matrices/min.
Its short end-unloading row remains available and is not an array.
[Research-mode lab arrays](science.md) (`--science`) have their own
compaction pass for 1–5 input belts and zero outputs, preserving tower height
sequences and research mode `(2, 0)` on every layer. A cap on tower
height, locked research, a building budget or a different delivery method
can change the winning line or prevent a fold. Always paste the entire
vertical stack, not just its visible ground footprint.

## Particle colliders

```sh
python -m dsp Antimatter --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --compact --warpers auto --proliferator 3 \
  --spray-delivery auto
```

At full speed, four [collider lines](arrays.md#miniature-particle-colliders)
share one ILS. The same 88 machines turn **10,560 Critical Photons/min** into
**10,560 Antimatter/min and 10,560 Hydrogen/min** in all three layouts.
Drain both outputs. All twelve cargo ports are occupied; the ILS stocks
warpers internally, and a requester box requires logistics bots and a nearby
provider of **528 Proliferator Mk.III/min**.

| Choice | Tight selection | Empty ground cells | Buildings |
| --- | --- | ---: | ---: |
| Original | 421 × 30 | 6,474 | 3,103 |
| `--compact` | 93 × 104 | 2,926 | 3,648 |
| `--dense` | 211 × 37 | 1,652 | 3,069 |

The balanced option turns each 22-machine line into three passes of 8, 7
and 7 machines. The collider's side sockets are offset toward one end; on a
reversed pass the socket offsets rotate with the hull. Critical Photons go
out from the station, while the independently filtered Hydrogen and Antimatter
belts run back through each bend. The dense option instead arranges four
straight lines on one side of the station. `--mass-construction 4` limits
the stamp to 3,600 buildings, so the squarest option is too expensive; two
passes per line fit in 120 × 73 cells with 3,300 buildings at the same rate.

**Place the tall 93 × 104 selection's cursor exactly on the equator (row 0).**
Its repeat pitch is 93 × 105. Keep the east–west orientation; do not rotate
or repeat toward the poles. If `--latitude` is set, follow the signed cursor
in the report instead. These taller folds require a successful [physical
fit](latitude.md) on the actual row, including sorter contacts, station
mouths, power links and collision clearance. This is an offline check, not a
live paste test: inspect the preview on clear ground. `--combine` can reuse
one such validated stamp unchanged. It does not enable taller multi-stamp
packing. If that packing fails, use separate blueprints.

## Plasma Refining

The [ordinary recipe 16 example](refinery.md#ordinary-plasma-refining-is-not-a-loop)
uses one ILS, 100 Oil Refineries, twelve coaters and a spray requester. With
Mk.III speedup each of its four independent lines takes 1,500 Crude Oil/min,
returns 1,500 Refined Oil/min and separately returns 750 Hydrogen/min.
Compaction does **not** combine the two product belts or recirculate hydrogen.

| Choice | Tight selection | Empty ground cells | Buildings |
| --- | --- | ---: | ---: |
| Original | 427 × 30 | 8,298 | 3,179 |
| `--compact` | 84 × 71 | 1,438 | 3,220 |
| `--dense` | 112 × 48 | 970 | 3,034 |

Here the balanced choice makes three passes (9, 8 and 8 refineries) per
line. The dense choice uses two passes (13 and 12), fewer belts and a
smaller total area. Without spray the same 100 refineries return half the
products; `--compact` still fits them in an 84 × 71 selection. These are
ordinary input/output routes, distinct from [seeded refinery loops](refinery.md).

## What changes

- The original station, supplies, machine bank sizes, sorter reaches, recipe,
  effects, labels and repeat counts are retained. The routes, poles, exposed
  connection coordinates and which port carries each material can change.
  **Read the new port coordinates before connecting belts.** Extra belt
  nodes can cost more buildings even in a much smaller rectangle.
- `dsp/compact_arrays.py` tries placing all arms east of the station, splitting
  the outer approaches between the north and south sides. West sockets turn
  around the hub before heading east. It rejects shared approach cells,
  occupied service ports, insufficient delivery and unlinked tower networks.
  Selected input and output paths cross a single transverse spray belt on
  the station side of all machine contacts. The raised supply can end at the
  last coater's upper pickup.
- `dsp/folds.py` splits each selected arm into balanced passes. It tries up
  to twelve passes in each folding direction subject to the available
  machine count and the equatorial strip. Opposing machine pairs stay
  together; an odd extra machine stays on its original bank. The serpentine
  turns use one nested U per lane, with the next bank rotated 180 degrees.
  Every input continues outwards along its own belt, while every output
  follows the same route in reverse. There are no new merges or unconnected
  ends at the bends. In the 63-cell square each of three lines visits three
  passes of nine assemblers each.
- The array pass supports two- to four-lane smelting, assembly and collider
  lines, two- or three-lane chemical plants, and three-lane Plasma Refining
  and matrix labs. Chemical and ordinary refinery passes have a seven-cell
  plant pitch instead of eight. The short approach leaves five straight
  cargo cells per coater; a separate spray station or self-coating
  loop keeps the longer approach. Each line uses the same pass counts.
  Moving the lines to one side can improve the shape even with one straight
  run per line. Separately, [seeded refinery loops](refinery.md#bounds-and-compaction)
  can fold each bank into two or three passes, retaining its own priority
  split, recycle path and startup method. [Fractionator banks](fractionation.md)
  can tighten machine and lane spacing while retaining a fresh top-up before
  every machine and the same circulation paths. Opposed banks keep both
  collectors, the elevated distribution belt and each priority return when
  shortening the approach and reducing column pitch. Conventional station
  rows and direct-transfer groups keep their original layouts. A service conflict, facility or
  building limit, or no qualifying improvement can also leave a stamp unchanged.
  Ordinary replacements must fit within 480 by 84 cells. Only individually
  checked collider folds can use a taller repeat pitch (up to 120 rows),
  as described above. The normal multi-module packing limit stays unchanged.

## Combined box factories

```sh
python -m dsp 'Space Warper' --recipe 'Space Warper=79' --rate 60 --inputs 4 \
  --station box --intermediates box --optimize footprint --proliferator 3 --spray-mode extra \
  --cap belt3 --cap 'Pile Sorter' --cap assembler2 --cap 'Arc Smelter' \
  --cap 'Chemical Plant' --warpers auto --dense --combine
```

This example pins `--intermediates box` to show packing of independent rows.
Omit it to [connect the seven intermediate products by belt](intermediates.md).
The eight-stage box-only factory uses **464 buildings**, with a single
Graphite requester for the Diamond smelters. The `--dense` selection is
**25 × 43** cells. Replace `--dense` with `--compact` for a more square
**36 × 32** selection at the same 60 Space Warpers/min. The modules still
exchange cargo by bot; their belts never connect to one another.

- Within ordinary side-loading box rows, the compact pass tries a shorter
  approach to the first sorter and leaves just one belt node beyond the last
  contact. If the spray box can use existing power, its approach can turn
  sideways instead of adding height. The normal row remains an alternative.
- Across **closed** box modules, `--combine` with either compact flag or
  `--optimize footprint` compares the usual padded shelves with several
  strip widths, placements and quarter-turn orientations. The search reserves
  building footprints, both ends of sorter arms, raised belts and power-pole
  spacing, so a neighboring module can occupy a free corner without intruding
  on the machinery. It checks the combined placement, including the requested
  latitude. Open service belts and station rows retain shelf spacing.
- `--dense` and footprint-only packing minimize the exported selection area;
  `--compact` also penalizes a large width–height difference. This bounded
  search happens **after** graph selection. Increasing `--search-budget`
  explores more recipe and spray plans, not more packing positions.

The combined box report gives the actual selection dimensions and area.
Individual module pitches and Python's `result.footprint` still describe
separate stamps, not the size of the packed selection. Use the exported
orientation and check the paste preview on clear ground.

## How shapes are compared

`dsp/compactness.py` measures **tight** spans using the actual blueprint
selection, including both sorter ends. Repeat pitch also reserves clearances
and can be larger: the original Casimir stamp has pitch 248 × 43 rather than
245 × 41. Shape is measured separately per stamp, before optional packing.

Occupied ground cells are a union of integer cell centres inside the modeled
footprints, clipped to the selection. The masks use equatorial building
colliders, a cross for the station base, and sampled ground-level sorter
spans. Ground belts and poles occupy one rounded cell each. Elevated belts,
upper labs and distributors on boxes do not occupy additional ground. Empty
cells are the remainder, **not** a guarantee that another facility will fit.

A replacement must reduce tight area without increasing empty cells, the
absolute difference between spans, or repeat-pitch area. It may not change
production or service roles. When scoring, ground occupancy credit is capped
at the original so extra belts cannot earn points. `--dense` minimizes this
adjusted empty area. `--compact` also charges the squared difference between
spans and extra buildings, favoring a balanced shape. Ties prefer fewer
buildings. The selector compares the eligible choices under the whole
factory's building budget, counting repetitions. It never adds buildings
when the primary objective is `buildings`.

`tests/test_compact_arrays.py`, `tests/test_lab_compaction.py`, `tests/test_collider_arrays.py`,
`tests/test_chemical_compaction.py` and `tests/test_refinery_compaction.py`
decode and trace complete folded routes, including the order of sorter
contacts and both directions of coating.
The examples also passed independent offline placement and path checks,
including compressed repeat seams. This is a bounded geometry search, not
an in-game paste test or proof of optimal shape.
