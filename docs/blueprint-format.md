# Blueprint export and placement

`dsp/codec.py` writes a vanilla factory blueprint, not a save or sphere design.
The exporter has no third-party runtime dependencies. It targets catalog version
`0.10.35.29659` and uses the game's backwards-compatible record format:

- `BLUEPRINT:0` header, one product icon, fixed .NET timestamp (2026-01-01),
  UTF-8 percent-escaped title and description. The body is Base64 of a gzip
  stream with zero modification time. The uppercase MD5F **file checksum**
  covers the header, opening quote and Base64, excluding the closing quote.
- Little-endian version 1 payload with zero-based building indices and `-1`
  for absent links. The default is a single equatorial area (200 segments)
  with a centered cursor. Both ends of each sorter contribute to the bounding
  box. Single-area normalization moves the layout by integer cells, preserving
  fractional sockets. No foundations or terrain changes are included.
- Each building has a 61-byte record followed by signed 32-bit parameters.
  Belt links point downstream; the first belt leaving a station references its
  source as well. Sorters reference both endpoints. `dsp/stations.py` fills
  2,048 words: storage slots at 0, belt ports at 192, transport settings at 320.
  Outgoing belts select a one-based storage index. Incoming belts are unfiltered.

PLS uses four local slots; ILS uses five with matching local and remote modes.
Each product supply slot and ordinary ingredient demand slot requests the
vanilla maximum (10,000 per PLS item, 20,000 per ILS item). Only demand slots
for Proliferator Mk.III (2,000) and Space Warpers (500) use smaller buffers.
Mk.I and Mk.II use the maximum whether supplied as ingredients or spray stock,
in dedicated or reused stations. All product slots request maximum storage.
Actual storage is limited by capacity research in the destination save.
Drone range is planet-wide; vessels have unlimited range and require warpers
beyond 12 AU. Minimum loads default to 10% for drones and 20% for ILS vessels.

All production and auxiliary stations enable drone auto-replenishment (word
330). ILS also enables vessel auto-replenishment (word 331 is 1 for ILS and
0 for PLS). Station word 320 sets the maximum charging limit: 60 MW for PLS
and 300 MW for ILS. Logistics Distributors on spray and warper depots use
9 MW and bot auto-replenishment (words 2 and 3).
The game stores the charging limits as energy per tick. Power estimates count
standby draw, not the variable charging load. Keep logistics drones, vessels
and bots in your inventory and supply power and warpers as needed.
Surplus must be consumed or removed to prevent production from backing up.

`--combine` normally puts whole rows on shelves, reserving their safe repeat
pitches. With `--optimize footprint`, `--compact` or `--dense`, closed box
factories can also [nest the actual shapes of the modules](compact.md#combined-box-factories).
Station exclusion zones and open service inlets keep their original spacing.
Both packers rebase links and transform both sorter ends. The conservative cap
is 480 by 84 grid cells, **centered on the equator, in the exported orientation**.
If packing or your Mass Construction limit prevents one paste, use the
individual blueprints.
[Internal routing](intermediates.md) happens before packing. A station-fed
chain can use one or more hubs just for imports, surplus, final output and
services. A coated intermediate passes through the original cargo lane,
not station storage. Splitters can branch or merge cargo of the same type;
elevated crossings use separate belt nodes at half-height increments.
`--combine` does not create more links between modules. Connect each bank
to your power grid.

## Energy Exchangers

[Energy exchange](charging.md) uses item 2209, model 45 and one mode word:
`1` charges, `-1` discharges. Neither uses crafting recipe 77. The exchanger
is a power node. A filtered sorter transfers cells between belts; the input
spur enters local port 2 and the opposite port 0 feeds an unstacked
collector. The 11.7 m upper housing sets the minimum pitch, while the
narrower 7.8 m ground body allows belts to run closer. In a balanced arm,
two unfiltered splitters give priority to the output feeding local chargers
and the input from their full-cell return. Only the empty-cell overflow
reaches external storage. Both priorities turn with a west-facing bank.

## Box logistics

```sh
python -m dsp Processor --rate 120 --station box --proliferator 3
python -m dsp 'Circuit Board' --rate 120 --inputs raw --station box --combine
```

Use `--station box` (Python: `station='box'`) for ordinary manufacturing rows
or research-mode labs. This is separate from `--spray-delivery box`, which
only selects the coater supply. `--station auto` still chooses an ILS, PLS
or exposed belts. Box mode requires Depot Mk.I and Logistics Distributor
research, not either type of station.

External cargo uses filtered Depot Mk.I boxes with Logistics Distributors.
Compatible ingredient lanes in one stamp can share a requester; the number
of boxes need not equal the number of rows.
**Request boxes use 4 slots** (including proliferator and warper requesters),
and **supply boxes use 10 slots**. This sets the depot's automation limit,
not an item count. All 30 slots retain the item filter if you raise the limit.

- **Demand** boxes request ingredients. They feed the belt before any input
  coater or machine pickup.
- **Supply** boxes collect products and byproducts after the final machine
  and any output coater. Two-ended Universe Matrix rows have one supply box
  per discharge belt.
- The default proliferator feed uses a separate demand box. Use
  `--spray-delivery belt` to feed only the coaters manually. Research-mode
  labs consume matrices and have no product boxes.

The Processor example requests Circuit Boards, Microcrystalline Components
and Proliferator Mk.III and supplies Processors. For expanded chains,
[intermediate routing](intermediates.md) prefers belted connections within a stamp.
Use `--intermediates belt` to require them or `--intermediates box` to keep
all upstream supply boxes and downstream requesters, even with `--combine`.
Place matching distributors in range on the same planet, bring bots for
auto-replenishment, and drain each output so full boxes do not block the row.
Each distributor uses the 9 MW charging limit.

By default every box, including spray and warper boxes, is set to **Provide
to and collect from Icarus** for its filtered item. Set your inventory logistics
minimum and maximum to control resupply and collection of excess items.
DSP lets items collected from Icarus bypass the depot's automation limit.
Use `--no-icarus` (Python: `icarus_delivery=False`) for box-to-box delivery
only. This changes the distributor's player mode (word 0) from 2 to 0;
its demand/supply role (word 1), item filter and bot refill setting are unchanged.

### Box transfers

A [paired smelter bank](arrays.md#paired-box-fed-smelters) can use one
continuous input belt and one input coater for both rows. In a connected
factory, separate recipes using the same ingredient may instead draw from
one depot on separate cardinal ports. Each port has its own extractor arm
or its own belt socket on the supporting splitter. Each branch retains the
coaters required by its recipe. Sharing never combines canister service
with ingredient demand, or suppliers with requesters.

The report shows **Box transfers** for each row. With Mk.I–III sorters and
Splitter research, the optimizer compares two layouts, including any
proliferator box. The selected objective and limits determine the winner.

- **Sorter:** one filtered, one-grid arm per belt. Each arm must handle
  its belt's demand or production, including any bonus products.
- **Splitter:** the depot sits on a [Splitter](https://dsp-wiki.com/Splitter)
  with a dedicated socket per belt. The distributor sits on the depot. Each belt
  connects directly to the splitter, trading two extra belt nodes per box
  for an unpowered connection and full unstacked belt speed. The machine
  sorters and any self-spray return arm still apply.

Rows using a **Pile Sorter always use sorter transfers**, so the box can
output stacked cargo. Force this with `--use 'Pile Sorter'`, or try
`--cap sorter3` to compare ordinary sorters and splitters. Station stacking
research does not apply. Without Splitter research only sorter transfers
are available. Bot travel, carrying capacity and variable charging power
are not simulated.

Box mode supports `--latitude`, `--combine`, and throughput with `--budget`
or `--supply`. Single-input smelters can use [opposing rows with a shared
output belt](arrays.md#paired-box-fed-smelters). The optimizer can join these
and other production rows with cargo belts, independently of the station
layout search for direct machine-to-machine sorters. Boxes do not
count as stations. Do not use `--max-stations`,
explicit warper feeds, `--pizza`, `--polar`, `--sail`, Ray Receivers or
seeded refinery loops with this mode.

## Latitude and multi-area pizza slices

A single-area blueprint stores the band's longitude segment count, not a
specific latitude or hemisphere. For example, an 800-cell parallel uses
**160 segments**. `encode(..., segments=160)` marks the area accordingly;
it does not adapt machine and belt geometry. Use [latitude-aware placement](latitude.md)
to fit the layout and place its cursor on the reported row.

`encode_slice` takes an already fitted sector and a sequence of placements.
Each placement is a band index (equator first), integer east and north
offsets from the band's southwest cell, and a list of buildings whose links
are local to that stamp. The encoder translates both endpoints together,
retains yaw in either hemisphere, and rebases links by the number of preceding
buildings. It does **not** recenter individual stamps, reflect the southern
layout or join belts across a tropic. Empty bands stay in the area table.

The native table is ordered south to north. Its widest, equatorial area is
both the primary area and cursor target: first for north, last for south.
The cursor is on the **western boundary at the equator**. For 20 wedges per
hemisphere, move the cursor by 50 small equatorial cells for the next paste,
not by the 51 positions in the inclusive selection. Use a common major grid
meridian. All bands share this western edge, so both `tropicAnchor` and
`anchorLocalOffsetX` are zero. Each child references its equatorward neighbor.

| Band (equator first) | Segments | Selection width × height | North Y anchor | South Y anchor |
|---|---:|---:|---:|---:|
| Equatorial root | 200 | 51 × 81 | 0 | 0 |
| Second | 160 | 41 × 50 | 81 | −50 |
| Third | 120 | 31 × 25 | 50 | −25 |
| Fourth | 100 | 26 × 25 | 25 | −25 |

The root includes one **empty equator row**. Northern root placements therefore
start at local Y 1. The southern root starts on planet row −80 and its cursor
is at local Y 80. A full 20-slice sector selects 51 × 181 positions, including
these shared boundaries. The 40-slice variant stops after the third band.

[Solar fields](solar.md) use `encode_solar` with upright model-55 panels,
no recipe, parameters or cargo links, and explicit area ownership. The
inner disk has 4 longitude segments (20 columns) over absolute rows
246–250. All longitudes coincide at the pole; at most one panel occupies
that point. The full 65.16° cap has eight native areas. The cursor offset
is relative to the *primary* area's southern edge: Y is 69 for the north
cap and **−55** for the south. Both are pasted by clicking the pole. A
small cap entirely in the disk includes an empty adjacent area at row
245 for unambiguous snapping. Single-area solar belts instead use the
southwest anchor and the reported placement row.

For [concentric polar rings](photons.md) (`--polar`), `encode_polar` uses the
same south-to-north area-table convention over contiguous Bands 4–7 (segments
`80, 60, 40, 32`, full circumferences `400, 300, 200, 160`, heights `15, 15,
10, 10`). The equatorward-most included ring is the root area, with cursor at
`(0, 0)` in the north or `(0, height − 1)` in the south, and every building
stays strictly within `[0, cells − 1] × [0, height − 1]` with zero
wrap-around belt edges.

The area fields follow the [published binary format](https://github.com/dsp-workshop/blueprint/blob/main/docs/format.md).
Header and anchor conventions were checked against the
[1/20 boundary template](https://www.dysonsphereblueprints.com/blueprints/factory-pizza-pie-1-20th-boundary-template),
[common sector sizes](https://www.dysonsphereblueprints.com/blueprints/factory-common-pizza-slice-sizes),
[a southern example](https://www.dysonsphereblueprints.com/blueprints/factory-1-40th-pizza-slice-carbon-nanotubes-5400pm)
and multi-band game exports in the MIT-licensed direvus collection. Only
format facts are used; these examples are not inputs to the layout solver.

## Priority returns and one-time startup

A positive-feedback refinery sends its **gross** discharge to an unfiltered
Splitter. Its priority outlet goes back to the refineries. Only cargo blocked
from that outlet can take the other branch to storage or the exposed product
belt. An item filter would prevent overflow of the matching item. Input
coating, if requested, happens on the return path before the refineries;
output coating happens on the overflow path, not the gross discharge.

`dsp/splitters.py` uses the flat Splitter (item 2020, model 38) unlocked by
Improved Logistics System (recipe 87). At yaw zero, ports 0 through 3 face
north, east, south and west. The four priority flags follow that order; the
connected belt determines input versus output. The preset mask, preset filter
and item filter are zero. The first two belt nodes sit about 0.199 and 1.073
cells from the center. The [belt reference](https://dspbp.com/en/tips/belts/)
describes priority behavior and transfer of whole cargo stacks.

**Prime each loop separately.** Manual startup puts the recycled ingredient
into refinery inputs. A belt or station starter uses a second Splitter on
the return path. It prioritizes returning cargo over the seed inlet, with
only one outlet, toward the machines. The starter never connects directly to
the overflow splitter. A station starter draws from the same **supply** slot
that receives net production, not a second permanent demand slot.

Supply a finite batch using the reported item and amount. For station startup,
close the indicated starter outputs while loading the slot, restore supply
mode if you temporarily requested stock, then open the starter ports briefly.
After priming, disconnect the external seed belt or disable the station's
starter ports and remove their first belt segments. Leave the regular return
and product belts intact. Priority is **not** an automatic one-shot cutoff.
Allow time and extra stock for belts and machine buffers to fill; startup
inventory is not counted as a steady input or as manufactured output.

## Cargo piles and lab towers

The generated ILS and PLS records explicitly select the modeled outgoing cargo
height, including on separate spray stations. Station parameter 328 is `1`–`4`
for fixed height (`0` in the low-level encoder means *Use Tech Limit*). This
setting applies to all outputs, **not** items being put onto belts by the
machines. Exposed input belts are assumed unstacked. Sorter
records contain only reach and filter information, not a stacking override;
the save's research and the direction of travel determine actual transfer
rates. Match your save to the [research settings](research.md).

Each lab in a tower is a separate facility. The upper records share the
base's position, yaw, recipe and acceleration setting, with a vertical step
of three blueprint levels (four metres). Each links down to the lab just
below it via slots 15 and 14; only the ground lab has external sorters.
Taller towers can therefore be limited by a single set of arms even when the
belts could carry more. The layers count individually toward the paste limit
and power bill.

## Proliferator hookups

A spray coater attaches by position, not by a link in the coater record. Its
lower cargo belt runs straight under it; an elevated belt crosses one cell
behind the coater at level 1. The lower belt can run **either direction**
through it. This lets a single raised supply feed both incoming ingredients
and returning products. In an ordinary row, `dsp/delivery.py` continues the
feed around the south side for a second bank when needed.

With a proliferator tier selected, `--spray-target both` is the default.
Coat each requested ingredient before any pickup and each requested product
(including by-products) after every machine has unloaded, before collection.
A product coater never speeds up the machine that made that product. A fully
pre-coated input needs no local coater. If a stage inherits a bonus without
local coating, the stamp also omits the spray source and self-feed loop.
Coater power follows the **cargo** stack at that position: station-fed inputs
can have different stack heights from machine outputs.

For `--station none`, follow the reported labels. Routed chains bring manual
cargo ends to the north edge of the belt crossings. In individual rows,
outputs being coated return to the west, while plain outputs normally run east. When two
Universe Matrix towers unload through opposite ends, each returning belt
gets its own product coater if requested. Delivery of proliferator is external
even when the production plan starts from raw materials:

- **ILS or PLS:** a routed chain can share a storage slot across multiple
  coater feed ports. For individual rows, if the west production hub has room and is the requested
  kind, it supplies proliferator through its north-west port. Otherwise a
  separate station requests it and uses its east port. Provide transport as
  for ordinary inputs. Combined stamps allow different auxiliary and production
  station types; the largest type determines the clearance at module edges.
- **Box:** a Logistics Distributor on a filtered Depot Mk.I requests the item
  from other distributors and also exchanges it with Icarus unless disabled.
  Provide logistics bots and an
  in-range supplying distributor. One ground sorter unloads the depot; only a
  researched Pile Sorter can create piles here. Its rate and the receiving
  belt limit the feed; bot travel and charging are not modeled. Ordinary rows
  place the depot just north of the cargo crossing. A direct feed normally
  leaves six cells from the highest belt to the depot center for the extractor
  and ramp, moving farther out to avoid poles. Self-spray instead reserves
  space for a horizontal feed and a return loop. Existing power is reused
  when it covers the distributor and both ends of the sorters.
- **Belt:** connect from the north to each labeled ground inlet. On separate
  modules the report uses the reserved tile's southwest origin. With
  `--combine`, inlet coordinates instead refer to the combined blueprint's
  southwest selection cell. The inlets may be between modules; allow space
  for your own feeder lines. No external belt network is built.

**Self-spray:** an extra coater sprays the proliferator itself. A sorter after
it diverts some sprayed items onto a short return belt feeding the coater's
upper socket; excess continues to the cargo coaters. Supply ordinary
proliferator and let this loop fill before starting cargo. The modeled steady
rate accounts for the return sorter and the charge spent coating each item,
not the initial buffer fill. A returned canister supplies its full sprayed
charge count; one charge per incoming canister is reserved for this loop.
The self-coater sees the spray source's stack height, which can differ from
that of a station-fed ingredient coater. The same height determines the
capacity of the belt carrying the spray. A connection to the player's wider
station or bot network can draw from any matching provider; isolate it if
necessary.

## Optional independent check

Run from the project root with Node.js 22+ and npm. This example pins
`--research late --search rows` to check a combined three-row factory;
omit both flags for joint search with all research. The independent reader
verifies the checksum, payload, connections and placement. It is not an
in-game test or a simulation of drone traffic or terrain. The example uses a
single-area paste: `decodeBlueprint` also reads multi-area records, whereas
`blueprintToFactory` needs each area projected and reindexed separately.

```sh
(
  set -eu
  work=$(mktemp -d)
  python3 -m dsp 'Circuit board' --rate 120 --inputs raw --research late --search rows \
    --proliferator 3 --spray-target both --spray-mode extra --spray-delivery box --self-spray \
    --combine --format blueprints > "$work/example.txt"
  cd "$work"
  npm install --ignore-scripts --no-audit --no-fund @dspws/blueprint@0.1.0 @dspws/core@0.1.0
  node --input-type=module <<'JS'
import { readFileSync } from 'node:fs';
import { decodeBlueprint } from '@dspws/blueprint';
import { blueprintToFactory, diagnoseFactory } from '@dspws/core';
const bp = decodeBlueprint(readFileSync('example.txt', 'utf8').trim());
const factory = blueprintToFactory(bp);
const issues = diagnoseFactory(factory);
for (const b of factory.buildings) {
  if ('resolveCargoBelt' in b && (!b.resolveCargoBelt() || !b.resolveProliferatorBelt())) {
    throw new Error('Coater missing a belt');
  }
}
console.log(bp.buildings.length, 'buildings;', issues.length, 'issues');
if (issues.length) { console.error(issues); process.exitCode = 1; }
JS
)
```

## Interoperability references and notices

The Python exporter and layouts are original implementations. The following
MIT-licensed references provided format facts, test vectors or independent
examples; no game assets, generators or example blueprints are bundled.

- [Wesmania/dspbp](https://github.com/Wesmania/dspbp) — MD5F constants and
  vectors, v1 records and example station port order. Copyright (c) 2022 Igor Kotrasiński.
- [DSP Workshop blueprint format](https://github.com/dsp-workshop/blueprint/blob/main/docs/format.md),
  [core](https://github.com/dsp-workshop/core) and [catalog](https://github.com/dsp-workshop/catalog)
  — limits, validation, geometry and current transport settings. Copyright (c) 2026 dsp-workshop.
- [LRFalk01/DSP-Blueprint-Parser](https://github.com/LRFalk01/DSP-Blueprint-Parser)
  — building record compatibility. Copyright (c) 2021 Lucas Falk.
- [ovitente/DSPCalculatorFlat](https://github.com/ovitente/DSPCalculatorFlat)
  — belt and sorter connection conventions. Copyright (c) 2026 ovitente.
- [hanazuki/dsp-blueprints](https://github.com/hanazuki/dsp-blueprints)
  and [direvus/dyson-sphere-program-blueprints](https://github.com/direvus/dyson-sphere-program-blueprints)
  — observed station, distributor, splitter, spray coater and sorter positions in published exports.
  Copyright (c) 2022 Kasumi Hanazuki; Copyright (c) 2026 Brendan Jurd.

The MIT permission notice for these references follows:

> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all
> copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
> EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
> MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
> IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
> DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
> OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE
> OR OTHER DEALINGS IN THE SOFTWARE.
