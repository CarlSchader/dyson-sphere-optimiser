# Routed, single-recipe modules

`--search joint` compares ordinary rows with modules that place and orient
machines independently on a grid. Each distinct material has **one shared
belt**, even if machines work from both sides. These modules appear as
`spatial` in the report. [Direct-transfer groups](shared.md) are a separate
option for sharing between recipes.

```sh
python -m dsp 'Circuit Board' --station pls --rate 240 --research late --format report
python -m dsp Gear --station none --rate 240 --research late --format report
python -m dsp 'Electric Motor' --station pls --rate 120 --research late \
  --proliferator 3 --spray-target both --spray-mode speed --format report
```

The first stamp has two assemblers facing each other across three belts.
The second has two facing assemblers and a third facing west at the end of
both belts. **Connect both inputs and outputs on the west** of stationless
spatial modules, as labelled. Ordinary rows also route coated products west,
except for the second tower of a two-base Universe Matrix row. Leave space
for those external connections. The third example needs four cargo lines,
one coater on each, and an extra spray station because the PLS is full.

Examples with `--research late`, direct inputs and a PLS; change `--search`
between `rows` and `joint` (default) to compare. Counts include all repeats.

| Goal | Recipe and constraint | Rows | Joint |
| --- | --- | ---: | ---: |
| Buildings | Circuit Board, 240/min | 55 | 28 |
| Buildings | Electric Motor, 120/min, Mk.III speedup, both sides | 150 | 132 |
| Footprint | Iron Ingot, 900/min | 644 cells | 308 cells |
| Power | Iron Ingot, 130/min, budget 45 | 3,012 kW | 1,248 kW |
| Throughput | Iron Ingot, budget 120 | 1,080/min | 1,920/min |

## Search bounds

- `dsp/_routing.py` searches one to twenty smelters or assemblers of one
  tier, one to three inputs and a single different output. An ILS or PLS
  feeds and collects on its east face; a fourth belt turns from the south
  face. With no station all cargo paths meet the west edge. Measured from
  the first grid column after the leads and optional coating strip, belt
  entrances are at column zero, rows −1 and 0, adding +1 for a third belt
  and −4 for a fourth. Unsupported recipes and sizes still have the normal
  row search, subject to its own restrictions.
- A partial placement grows eastward one machine at a time. It tries every
  integer centre row −4 through +4. The first centre column is 1–6 for
  smelters or 1–7 for assemblers. Later centres advance 0–5 or 0–6 cells,
  respectively. Machine centres must be separated by at least three cells
  for smelters or four for assemblers along at least one axis. A machine
  reserves its central three-by-three box and the projections of its arms.
  Belts may pass under arms but not through machines.
- Each machine can use its north face, south face or both, with up to three
  sorter sockets per face. The solver distributes lanes in entrance order
  over consecutive reaches on the two faces. It permutes distinct socket
  columns for two or three lanes; four lanes use independent permutations
  on each face. Yaw 0 or 180 follows the bank assignment. With at most three
  lanes, a final west-facing machine (yaw 270) can instead terminate all
  paths on consecutive front sockets at reach one.
- Tracks are disjoint ground-level paths. Each next sorter contact is east
  of the previous one on that belt, with a straight horizontal approach
  and, if needed, departure. A breadth-first search runs between those
  reserved cells, within their column interval and rows −5 through +5,
  avoiding obstacles and occupied tracks. The solver tries different lane
  orders until one works, taking one shortest path per gap and not ripping
  up prior runs. Output links are reversed for actual cargo flow. The
  optimizer counts the individual belt nodes, not straight-line distances.
- Candidates are tried in order of existing track length plus a Manhattan
  lower bound for extensions. Per depth, keep up to ten distinct combinations
  of last yaw and largest reach so far on each belt, preferring short
  routed paths within each key. Also retain one short west-facing terminal
  placement. Only nonterminal placements are expanded further. This beam
  and the twenty-machine limit are fixed; `--search-budget` controls
  production policies, **not** the beam.
- `dsp/spatial.py` fits Tesla towers to free interior cells. Starting with
  the leftmost uncovered load, it greedily covers as many remaining loads
  as possible within eight cells, maintaining three-cell separation and
  links of at most seventeen cells. Loads include both arm ends, machines,
  the cargo station and possible input and output coaters. A bare belt layout can
  widen its clearance twice to find tower sites. Unpowered placements are
  rejected. The bill and repeat pitch include towers, station exclusion
  margins and any [spray hardware](blueprint-format.md).

## Rates and verification

For each retained placement, the solver tries **every permutation of items
onto belts**. A machine is limited by its crafting speed and each local
sorter's direction- and reach-specific transfer rate divided by the item's
quantity per craft. The solver adds those individual cycle rates, then caps
the sum by each shared belt and spray delivery. Thus one machine can work
faster than another. For example,
under `--research late --station ils --optimize throughput --budget 20 --use 2315 --use 2011`
a spatial Iron Ingot stamp supports 135/min: one smelter's long arm limits
it to 45/min while the terminal smelter supports 90/min. No belt gets its
capacity counted twice. As with rows, this assumes steady supply, removal
and power, not an in-game priority controller or congestion simulation.

The [research settings](research.md) apply to each physical transfer. The
stamp sets the outgoing station stack size explicitly, including one at
level zero. A larger station stack helps only ingredients actually arriving
from that station. Hand-connected input belts are modeled as single items;
output stack size depends on the sorter unloading the machine, not the
station receiving the goods. For example, eight plane smelters making
Energetic Graphite with Mk.I belts and Mk.III sorters are limited to 180
crafts/min by single-height coal. Two-high PLS output reaches 360 crafts/min;
raising the PLS to four-high cannot raise the 360/min graphite belt limit.

The spray strip reserves five straight cells per coater, on the station side
of every sorter contact. Ingredients cross the strip **before** pickup and
products cross it **after** the last unload. No hardware is installed on
already-coated inputs or on stages inheriting a bonus without local coating.
All four delivery methods and optional self-feed use the same hardware and
startup assumptions as ordinary rows. The southernmost lane needing a coater
determines the elevated feed length. The search keeps the fastest item
assignment at each useful feed length so saving belts can compete with rate.

`tests/test_spatial.py` checks every obstacle pattern between two fixed
endpoints on a three-by-three grid against exhaustive simple-path search.
A separate seven-by-ten reference enumerates one or two smelters on two
straight tracks with side or end sockets, arm clearance and one tower. The
search attains its minima of eight and fourteen buildings. Other tests read
back the blueprint records, check actual paths, power, reach, attachment
and costs, and recompute rates under every lane assignment for selected
layouts. `tests/test_target_layout.py` traces every machine contact toward
its ingredient source or product sink to check coater order and coverage.
Representative exports also passed the independent offline
[placement diagnostics](blueprint-format.md). No in-game paste test is
implied.

These checks are **not a global certificate**. Even within the size bounds,
the beam can discard a better continuation or a placement that would need
fewer towers. The search omits other socket patterns, reverse extensions,
alternate equal-length paths, belt bridges, splitters, multiple belts per
item and many possible station positions. The unrestricted optimality gap
is unknown.
