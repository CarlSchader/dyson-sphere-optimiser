# Universe Matrix: six feeds, one collector per bank

`Universe Matrix` (recipe 75, item 6006) is white science. It is not the
`Matrix Lab` building. Each ordinary craft takes one of each colored matrix
and one Antimatter, turning **six** distinct inputs into a seventh item. Even
an unproliferated line cannot fit those seven types in a single five-slot ILS.

```sh
python -m dsp 'Universe Matrix' --optimize throughput --station ils \
  --max-stations 2 --research all-no-fog-machines --dense \
  --warpers auto --proliferator 3 --spray-mode speed --spray-delivery auto
```

The example makes **21,600 Universe Matrices/min** with 180 towers, each 15
Matrix Labs high (2,700 labs total). It needs **21,600/min of each** of the
five colored matrices and Antimatter, and **2,520 Proliferator Mk.III/min**.
The two production stations handle everything, including spray and warpers.
No external belt or requester box is required for this example. Set up the
suppliers and check the paste on powered, clear terrain near the equator.

## What the two stations do

The array uses **two production stations**, not one production station and a
spray-only satellite. A bank is a group of lab towers served by its own six
input belts and one continuous output belt. Three ingredient types come from
the west hub and three from the east. Tower bases withdraw from all six,
using three sorter sockets on each long side of the row. Each base also
unloads matrices onto the collector. Upper labs only connect to the lab
directly underneath. Facing output sorters on neighboring towers unload on
distinct ground-level cells. The collector passes over the northern inputs,
descends into the next gap, then returns to the west. No cargo merges are
counted as additional belts.

| Station | Inbound production belts | Outbound ingredient belts | Other belt ports | Regular storage |
| --- | ---: | ---: | --- | --- |
| West | 3 white-matrix returns | 9 | none | Blue, red, yellow, white, warpers |
| East | 0 | 9 | 1 outbound spray | Purple, green, Antimatter, Mk.III, warpers |

Each bank has 60 towers. The Mk.III speed effect takes a standard Matrix Lab
from 4 crafts/min to 8, so each fully stacked tower contributes 120/min.
That fills one four-high Mk.III collector at **7,200/min** per bank. Every
bank has its own six matching inputs at that rate. No more banks fit this
routing: the west hub already uses all 12 of its belt ports.

All **21** cargo belts have a spray coater. The first 18 coat incoming
materials; the three on the output belts coat matrices *after* the last
machine discharge. One elevated supply line connects both sides. That line
draws cans from the eastern ILS in stacks; one unstacked manual Mk.III belt
only supplies 1,800 cans/min and cannot sustain this particular rate. With
`--spray-target inputs` instead, the 18 input coaters use 2,160 cans/min
at the same output. `--warpers auto` uses the fifth storage slot in each
ILS and assumes [Logistics Carrier Engine Lv.4](warpers.md). A forced belt
or box for warpers uses an inlet at each station and can leave space for
only two complete banks.

The return to the west is only **one product belt per bank**. A station belt
leaving either hub is a feed, never additional output. Import all six materials,
keep removing white matrices and make sure each station has power, drones,
vessels and adequate supply. If the chosen stamp declares an exposed service,
connect the marked inlet. An automatic station hookup does not imply that bot,
drone or vessel travel times have been simulated.

## Shape and construction

| Choice | Tight selection | Repeat pitch | Empty ground cells | Buildings |
| --- | --- | --- | ---: | ---: |
| Original | 462 × 50 | 479 × 50 | 9,762 | 15,410 |
| `--dense` | 432 × 44 | 449 × 44 | 6,246 | 14,705 |
| `--compact` | 432 × 48 | 449 × 48 | 7,944 | 14,743 |

All three produce the same 21,600/min. Unlike the [three-lane lab fold](compact.md#stacked-matrix-labs),
this design leaves the six incoming belts straight and tightens the spacing
between pairs of towers and between banks. The collector keeps its two
independent ground contacts inside each pair. `--compact` values the balance
between the two dimensions, so it can use a taller layout than `--dense`.
Neither promises a square. Leave room for the full pitch when repeating.

## Search and limits

- Use joint search with a station limit. The ordinary end-unloading design
  stays available for short lines, scarce supplies and tight building limits.
  `--search rows` deliberately uses that older family only: it unloads from
  the two exposed ends rather than sharing one collector among many bases.
  On the quoted settings, `--search rows` gives 240/min on two towers in
  327 buildings. The same small row remains feasible with `--budget 327`.
- The array needs matching station heads. An ILS or PLS pair can share one
  same-kind spray feed; cross-kind station delivery falls back to ordinary
  rows where feasible. Explicit `box` needs an unlocked Depot Mk.I and
  Logistics Distributor, bots and a nearby provider. The example above
  uses neither a box nor a dedicated third station.
- The planner reserves stations and all other buildings per **complete**
  stamp and counts them again for every repetition. Mass Construction applies
  separately to each paste. Reducing the allowed tower height can also reduce
  the possible throughput; installing more floors does not add sorter sockets.
  The full-speed example needs Mass Construction V or VI. Two or three ILSs
  fit only one station pair. With four ILSs the planner can return a design
  to repeat twice for 43,200/min. Use separate pastes if the pair of stamps
  exceeds the packing limits. `--combine` packs whole stamps; it doesn't add
  towers or change the station budget. With a hard resource limit the
  initial search also tries the tighter geometry, without requiring the
  `--dense` flag. For example, `--budget 14705` still reaches 21,600/min
  with both ILSs supplying all services. At `--budget 900` one bank of
  eight towers produces 960/min. The optimizer can choose a different
  service source to satisfy a limit, so consult the report.
- Input belts, unloaders, collector capacity, proliferator availability and
  actual per-tower processing speed all limit output. `--spray-target outputs`
  by itself gives no speed bonus to a lab with ordinary imported ingredients.
- `--compact` and `--dense` reroute a selected array only if a compatible
  replacement keeps its rates, tower heights and services and fits the same
  caps. They do not create stations or increase production. A short or
  constrained design can remain unchanged. Check the reported repeat pitch
  and service locations rather than relying on a screenshot or object count.
- As with other [station arrays](arrays.md), placement and alternative recipe
  search are bounded. Validation is offline; check the preview on clear
  buildable terrain before pasting. A requested [latitude](latitude.md) or
  [pizza slice](pizza.md) restricts which complete stamps fit.
