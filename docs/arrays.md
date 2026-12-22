# Parallel lines on one station

With `--max-stations` and joint search, the optimizer also considers **arrays**:
several independent production lines connected to the same ILS or PLS, not
separate station stamps placed next to each other. This lets the factory use up
to twelve physical cargo ports. `--search rows` opts out. A station cap is
sufficient to run the throughput objective without a building or supply cap.

```sh
python -m dsp Processor --optimize throughput --station ils --max-stations 1 \
  --proliferator 3 --warpers auto --format report
python -m dsp 'Iron Ingot' --optimize throughput --max-stations 1 --format report
python -m dsp 'Titanium Ingot' --optimize throughput --max-stations 1 --format report
```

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

## Placement and capacity model

- `dsp/_fanout.py` enumerates compatible assignments of station sockets to
  parallel arms. It anchors a central east line and tries subsets with a
  central west line and outer lines twelve cells north or south. North and
  south approaches turn east or west; west-facing lines rotate both axes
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
  wide bank (up to 25 plants). A [chemical compaction pass](compact.md#chemical-plants)
  can reroute those same plants around nested belt turns, without changing
  the selected quantities, service roles or co-product flows. Pinned X-ray
  Cracking and Reformed Refinement use [separate seeded banks](refinery.md)
  with internal priority returns; only net overflow reaches the station.
  Three-lane matrix lines permit up to 33 grounded lab towers per arm, with
  balanced heights limited by research and any requested `--max-lab-height`.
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
  including colliders, four or more ingredients, four-lane chemical plants
  and Universe Matrix. The search is bounded; the global gap is unknown.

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
when a regular slot and clear north port are available. Otherwise it needs
a dedicated spray hub, which counts against `--max-stations` too. External
spray and distributor delivery free the cargo station's ports. Follow the
[priming and hookup instructions](blueprint-format.md).

With `--latitude`, that service can change which arrays fit. Even two extra
rows at the spray inlet can shift the cursor relative to the whole factory,
putting a distant bank across a tropic or out of reach of its power towers.
For a single eastern spray bus without self-spray, the search also tries a
shorter approach from a free production-station port or a requester box. It
places the ramp beyond the actual cargo and warper fittings, prices the new
belts and poles, and rechecks the entire stamp. This does not require
`--compact`; the original approaches remain available. In throughput runs,
automatic delivery maximizes production first, so an exposed inlet can win
if the search finds no equally productive automated layout within the limits.
Fixed-rate runs still minimize their requested cost (buildings, footprint
or power).

```sh
python -m dsp Processor --optimize throughput --research all-no-fog-machines \
  --station ils --max-stations 1 --proliferator 3 --warpers auto --latitude -40
```

Here two lines of 99 Mk.III assemblers return **7,425 Processors/min**. The
same ILS requests both ingredients, warpers and **519.75 Mk.III cans/min**.
Its seventh used port feeds all six coaters, leaving no manual spray inlet.
At `--latitude 60`, one line fits and returns **3,712.5/min** instead.

[Warper service](warpers.md) is checked separately for every ILS, even a
spray-only ILS. A manual feed or distributor uses an incoming port and may
reduce the number of full arms. For example, forcing `--warpers box` in the
iron example leaves five complete lines producing 36,000/min. See [station
allocation](station-allocation.md) for repeated stamps, simultaneous caps,
and the throughput tie-breaks. At equal maximum throughput, automatic spray
delivery prefers a free slot and port on the production hub, then a requester box,
then a separate hub, then a manual inlet. The optional [compaction pass](compact.md)
can then refold eligible station arrays without changing their rates.

`tests/test_arrays.py` and `tests/test_chemical_compaction.py` read back
saturated arrays, follow all twelve chains to their actual station sockets,
and check power, per-belt loads, services and construction limits.
Representative long, mirrored, sprayed and stacked exports also passed
independent DSP Workshop decoding and placement diagnostics including
repeated stamps and narrowest grid spacing through 15.12° latitude.
These are offline checks, not in-game tests.
