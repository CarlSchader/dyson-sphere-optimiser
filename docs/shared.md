# Direct-transfer groups in joint search

`--search joint` can build several recipes in one stamp. A sorter transfers a
specific intermediate directly from its producer's output socket to a consumer's
input socket. There is **no belt to connect and no logistics trade** for that
transfer. The stamp can be the whole factory or part of a larger chain.
`--intermediates auto` keeps a complete direct-transfer factory. For larger
chains it can instead [route the intermediate belts](intermediates.md).
Use `--intermediates native` to compare the original groups and independent rows.

```sh
python -m dsp 'Circuit Board' --inputs raw --rate 120 --research late --format report
python -m dsp 'Circuit Board' --inputs raw --rate 180 --research late --station none
python -m dsp 'Circuit Board' --inputs raw --rate 150 --research late \
  --proliferator 3 --spray-target inputs --spray-mode extra --spray-recipe 1
python -m dsp Gear --inputs raw --rate 90 --proliferator 3 --spray-target outputs --spray-recipe 5
python -m dsp Processor --inputs raw --rate 60 --research late --intermediates native --format report
```

With `--research late`, the first example uses **25 buildings** instead
of the separate rows' 89. One ILS demands iron and copper ores and supplies
circuit boards. Two smelters transfer ingots to the assembler; a single Tesla
tower covers the group. The second example places three smelters on different
faces of one assembler. Feed **both** labelled iron-ore inputs, 90/min each,
plus 90/min copper ore, and drain the 180/min board output. Allow extra space
for manual connections. The reported repeat pitch covers the placed equipment,
not user-supplied connections. A belt-only group can expose ports on any side.

## What is searched

- `dsp/shared.py` enumerates connected pairs and triples of single-output
  smelting and assembly recipes. A hidden supplier must be the sole source of
  its item, have exactly one consumer recipe in the group and send that recipe
  its entire output. The supplier and consumer need not be adjacent in the
  planner's stage list. For instance, a processor factory can merge iron
  smelting with board assembly while still sending copper ingots to **both**
  boards and microcrystalline components from a separate copper module.
- Each group is normalized to one unit of its terminal output. The optimizer
  compares non-overlapping choices with ordinary and spatial modules, scaling
  by the total terminal demand. A shared `Module` has one `parts` entry per
  `stages` entry, in the same order. `row.capacity` is terminal items/min
  per paste, not recipe cycles/min. The bill counts each actual placement once,
  including all copies, sorters, belt nodes, towers and any spray hardware.
- Try one or two machines per recipe, at most four total. `dsp/shared_routes.py`
  places each machine next to an already placed neighbour, branching over
  cardinal directions. All required neighbours must be four cells apart along
  an axis. The square facilities are rotationally symmetric: the front is
  oriented towards the first product exit and the socket numbers are rotated
  accordingly. For unsprayed groups the search removes equivalent rotations
  and reflections of the machine graph.
- Each external input and output gets its own belt per machine, up to four
  lines per group. Without a station the solver tries two-node stubs on
  outward faces. With a station it ranks hub positions whose nearest machine
  is six cells away in Chebyshev distance. It tries the first eight by summed
  Manhattan distance to the machines requiring external lines. For each
  distinct routing order it runs a multi-source breadth-first search from
  unused station ports to free machine sockets. Paths stay within a two-cell
  border around the occupied area, avoid direct arms and never share a cell.
  Only one shortest path per extension is tried, without rerouting earlier
  commitments. A free tower site must cover the hub, machines and arm contacts.
- **A direct sorter cannot coat its cargo.** If an intermediate must be
  coated as an output or as an input, or the consumer needs a coated supply
  to earn a bonus, those stages require a belt or an external handoff. With
  a tier and the default `--spray-target both` this rules out direct sorters across
  any selected intermediate. A scoped input-only policy can still paint ore
  before smelting. A scoped output-only policy can paint completed gears
  after unloading, without awarding their assembler a bonus for doing so.
- Where local coating is needed, up to three external belts cross a western
  strip. The machine centres span at most eight cells north–south. Coaters
  share an elevated supply, with a tower at the crossing linked to the group.
  Ingredients pass the strip before pickup; products pass it after discharge
  and before returning to the station or exposed belt end. The canisters are
  external even when the same item is made in the factory. A machine using
  pre-coated inputs can inherit a bonus without its own local spray feed.
  Different stages can use different effects at one tier.

## Rates, checks and limits

Each stage uses one machine tier and one sorter tier for its external belts
and outgoing direct links. Machines of that stage split the work equally.
Every consumer receives an equal share from every local producer of the
required item, via a separate filtered sorter for each pair. This is a
steady-state flow assumption, not an in-game priority or throttling control.
The calculation checks every physical arm, every external belt, machine
speeds and the spray supply against those flows. A machine-to-belt arm has
reach one; a direct arm at this pitch has reach two. For example, one Mk.I
sorter on a direct iron-to-steel link carries 45 ingots/min, limiting a single
pair to 15 steel/min even with faster smelters.

[Research levels](research.md) apply to the source of each transfer:

- Only belts leaving a PLS or ILS get its configured stack height. Exposed
  inputs assume single cargo. A direct sorter does **not** pick up a belt
  stack, even when both machines are next to a fully upgraded station.
- A machine output belt can stack only with an appropriately upgraded pile
  sorter. The solver checks both directional arm capacity and belt capacity.
  For example, three belts per craft from a 3x assembler can exceed the
  360 items/min of a single-height Mk.I output belt. A two-high output line
  can carry the full 540/min if both the gear and ingot inputs keep up.
- Coaters charge working power for the actual cargo stack, not the height of
  the spray supply. A self-coater uses the canister stack, which may come from
  a separate station, an exposed belt or a different sorter on a depot.

For a fixed routed group the capacity is the minimum of independent limits.
For power, the solver considers each attainable rate breakpoint and picks
the cheapest eligible machine/sorter pair per stage at that rate. For the
other objectives, the sorter with the highest limiting transfer rate suffices
because all sorter tiers have identical geometry. The group search keeps
non-dominated belt/area choices. It stops after the bounded
embeddings, hub choices and routing orders above. Recipe and spray policy
budgets apply separately.

`tests/test_shared.py` compares a two-machine gear group with an exhaustive
power-tier oracle and a lower bound over **all** station sites on its ring.
Even ignoring obstacles the two belts require at least eight nodes; the
solver achieves the resulting 15-building bound for that restricted geometry.
Tests also decode links, socket rotations, power and station settings.
Representative exports were checked offline using the [independent blueprint
reader and placement diagnostics](blueprint-format.md), not pasted in-game.

These checks do **not** prove an unrestricted optimum. The search omits, among
other possibilities, different centre spacings, off-axis arms, irregular load
splits, inter-group direct links, larger merged groups, co-product merges and
costlier detours that might enable better global routing. The general
optimality gap is unknown.
