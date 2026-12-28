# Seeded refinery loops

Opt in by pinning X-ray Cracking (58) or Reformed Refinement (121).
Each independent line needs initial stock of the material it recycles, even
when that material is the target. The optimizer does not select these routes
without an explicit recipe override. Unlock the recipe, Oil Refinery and
Splitter (recipe 87). See [material balances and research](research.md#seeded-refinery-loops).

```sh
python -m dsp Hydrogen --recipe Hydrogen=58 --optimize throughput --station ils \
  --max-stations 1 --research all-no-fog-machines --dense
python -m dsp 'Energetic Graphite' --recipe 'Energetic Graphite=58' \
  --station none --startup belt --rate 60 --format report
python -m dsp 'Refined Oil' --recipe 'Refined Oil=121' --recipe Hydrogen=16 \
  --inputs raw --station pls --startup station --rate 60 --format report
```

The first command places one ILS and four independent return lines. Each
has 74 refineries performing 1,110 crafts/min. They collectively unload
**13,320 Hydrogen/min**, recirculate **8,880/min** and send **4,440/min**
to the station. Also supply 4,440 Refined Oil/min and remove 4,440 Energetic
Graphite/min. This is not the summed rating of four output belts. These are
steady-state planning rates; the blueprint neither throttles the machines
nor simulates transport delays or logistics vehicles.

## Ordinary Plasma Refining is not a loop

```sh
python -m dsp 'Refined Oil' --recipe 'Refined Oil=16' --optimize throughput \
  --station ils --max-stations 1 --compact --warpers auto --proliferator 3 --spray-mode speed
```

Recipe 16 takes crude oil and discharges two products. There is **no**
startup stock, priority splitter or internal return. The example uses four
25-refinery lines on one ILS: four Crude Oil feeds, four Refined Oil
returns and four separate Hydrogen returns. Supply
6,000 Crude Oil/min and 250 Mk.III cans/min to produce **6,000 Refined
Oil/min and 3,000 Hydrogen/min**. The spray feed is a requester box, so
provide bots and an in-range proliferator provider. Keep both outputs moving.
Without spray, the same 100 refineries produce 3,000 oil and 1,500 hydrogen
per minute. To count Hydrogen as the target, use `Hydrogen --recipe Hydrogen=16`.

These are [ordinary station arrays](arrays.md). The [compaction pass](compact.md)
can fold the cargo paths while keeping the two unload filters and their
station slots distinct. The startup instructions below apply only to the
explicitly seeded recipes 58 and 121.

## Starting each loop

1. Supply power, enable fresh ingredients and arrange removal of every output.
   If using proliferator, fill the spray lines **before** admitting cargo.
2. Prime **each loop of each repeat separately**, including combined pastes.
   Use Hydrogen for 58 and Refined Oil for 121. Two units in one refinery's
   inputs suffice to start one craft. For a batch in every machine allow two
   per refinery: in the first example, 148 per loop, 592 total. Additional
   stock and time may be needed to fill belts and machine buffers. Seed and
   buffer fill are not steady imports and are not included in supply caps.
3. Use one of the following startup methods and check that each loop keeps
   producing from its own recycled material. **Do not leave a continuous
   seed supply connected.** Keep normal output and overflow routes intact.

| Option | Procedure |
| --- | --- |
| `--startup manual` (default) | Insert the seed directly into a refinery or onto the recycled input belt before its coater, if present. No starter belt or second splitter is built. |
| `--startup belt` | Pulse the labelled one-time inlet on each loop. Remove the temporary feeder once material circulates. Works with or without production stations. |
| `--startup station` | ILS or PLS only. Temporarily close the startup outputs listed in the report. Hand-fill the recycled item's existing **Supply** slot or temporarily request a batch and then restore Supply. Open **one listed port at a time**, verify circulation, then clear that port's output filter or remove its first belt segment. A full pile may otherwise go to only one branch. Repeat for every listed startup port on every stamp. Do not disable the station's normal incoming overflow belts. |

Station seed belts draw from the existing product slot, not a second demand
slot. The low-priority merger favors the actual return, but gaps can still
admit seed until the temporary connection is disabled. Before priming,
there is no net output. Expect a startup transient while the priority branch
fills. Once running, do not let a co-product back up.

## Physical paths and costs

Each refinery unloads the full recurring product onto a common gross belt.
At the head of the bank an unfiltered splitter gives its return branch
output priority. Only the other branch goes to the net output. When a
starter is installed, a **separate** splitter on the return gives input
priority to recirculation over the temporary feed. There is no path from
the seed inlet to the export that bypasses production. The fresh cargo and
independent graphite export have their own belts and filtered unloaders.

Both recipes permit speedup, not extra products. On `inputs` or `both`,
newly discharged material has to be sprayed again on the return belt,
downstream of any seed merger. On `outputs` or `both`, coaters on the
export paths paint only the overflow and any independent co-product, never
the gross discharge. Fully pre-coated external ingredients do not need
another coater. A single canister source serves all selected crossings,
including the internal return crossing. For power, the return uses the pile
height made by the machine's unloading sorter, not the station's stack size.
The source, any self-feed, extra stations and [warper service](warpers.md)
count against the usual limits.

Raw or depth-expanded plans can have **several contributors** to the same
requested output. In the third example, Plasma Refining supplies 40/min of
the 60 Refined Oil/min plus all Hydrogen consumed by Reformed Refinement.
The seeded line exports the remaining 20 oil/min, not the 60/min it unloads
before the split. Startup for that bank remains a separate action. With
mixed imported and locally produced stock the usual [pooled input and spray
assumptions](research.md) apply. Separate recipes cannot be made mutually
self-starting by pinning both sides of an inter-module cycle.

## Bounds and compaction

- `dsp/refinery.py` tries eastward banks with pitches eight and six, up to
  55 and 74 machines respectively, stopping when physical transfer limits
  saturate. It checks every sorter and shared belt at the relevant gross,
  return, fresh or net quantity. The splitter passes whole piles. A station
  stack setting cannot increase the refinery's gross discharge capacity.
- `dsp/refinery_arrays.py` supplies a single bank for exposed layouts and
  ordinary row search. With joint search and a station cap it can connect
  up to four equal banks to a single production hub, or three when each
  needs a fourth port for station startup. It checks disjoint socket
  approaches, reserves any additional service ports, counts every auxiliary
  hub, and respects paste limits. Use the indicated power hookups, repeat
  clearances and external inlets. The [packing limits](blueprint-format.md)
  still apply when combining; use separate stamps if they do not fit.
- The optional [compact or dense pass](compact.md) can fold a selected
  bank into two or three real passes. Each gross, recycle and independent
  line follows nested bends; its identity and machine contacts are preserved.
  In the first example `--dense` changes a 472 × 44 repeat pitch to 254 × 64
  by folding each bank into two passes of 37. The building count rises from
  9,307 to 9,575, with no lost throughput. Tight budgets or an unsupported
  fold can retain the original stamp.

These are bounded alternatives, not an unrestricted optimum. Tests include
serialized splitter/port tracing, station and exposed startup, saturated
arrays, coater placement, and independent DSP Workshop checks of continuous
paths, power and repeated layouts. This is offline validation, not an
in-game startup or transport test.
