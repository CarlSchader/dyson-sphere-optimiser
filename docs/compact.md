# Folding a station array

`--compact` and `--dense` are optional **second passes**. The optimizer
first solves the normal production and layout problem, including the station
and building budgets. Only then does it try other physical routes for each
selected [parallel array](arrays.md) or [seeded refinery loop](refinery.md).
The original stamp is always a candidate.
Neither option is needed to get the full production rate.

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
  --spray-delivery auto --recipe Graphene=32 --format report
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
| Original | 427 × 43 | 12,971 | 3,193 |
| `--compact` | 84 × 84 | 1,533 | 3,278 |
| `--dense` | 190 × 31 | 846 | 2,792 |

The 84-cell square contains all 100 Quantum Chemical Plants and 45 Tesla
Towers. Each 25-plant line makes three passes of nine, eight and eight
plants. Alternating their orientation pairs the backs of adjacent plants,
leaving the sorter sockets facing the belts. `--dense` instead places four
straight, closely spaced lines on the same side of the hub. With
`--compact --budget 3193`, two passes fit in 112 × 56 cells instead of the
square. All these choices keep the same production and service requirements.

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
- The array pass supports smelting and assembly with two to four lanes,
  and chemical plants with two or three lanes. Chemical passes have a
  seven-cell plant pitch instead of eight. The short approach leaves five
  straight cargo cells per coater; a separate spray station or self-coating
  loop keeps the longer approach. Each line uses the same pass counts.
  Moving the lines to one side can improve the shape even with one straight
  run per line. Separately, [seeded refinery loops](refinery.md#bounds-and-compaction)
  can fold each bank into two or three passes, retaining its own priority
  split, recycle path and startup method. Ordinary plasma refining, lab
  towers, conventional rows and direct-transfer groups keep their original
  layouts. A service conflict, facility or building limit, or no qualifying
  improvement can also leave a stamp unchanged.
  Replacements must fit within the 480 by 84 equatorial bounds.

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

`tests/test_compact_arrays.py` and `tests/test_chemical_compaction.py`
decode and trace complete folded routes, including the order of sorter
contacts and both directions of coating.
The examples also passed independent offline placement and path checks,
including compressed repeat seams. This is a bounded geometry search, not
an in-game paste test or proof of optimal shape.
