# Keeping interstellar stations supplied with Space Warpers

`--warpers` configures **every Interstellar Logistics Station (ILS)**, including
any separate station bringing proliferator. A Planetary Logistics Station (PLS)
has no warper tank. This option neither adds stations nor turns a cargo PLS
into an ILS.

```sh
python3 -m dsp Processor --optimize throughput --station ils --max-stations 1 \
  --proliferator 3 --warpers auto --format report
python3 -m dsp 'Circuit Board' --station ils --warpers belt --format report
python3 -m dsp 'Iron Ingot' --station ils --warpers box --format report
```

## Choose a supply method

| `--warpers` | Effect on each ILS |
|---|---|
| `none` (default) | No new supply hardware or storage settings. Fill the tank yourself if required. |
| `ils` | Use an existing Space Warper slot, or reserve one of the five regular slots for local **and** remote demand. No physical port is needed. A full station without a compatible slot is ineligible. |
| `belt` | Keep the five regular slots intact. Supply the marked, ground-level Space Warper belt from the indicated side. This inlet consumes one port and three belt nodes. |
| `box` | Use an incoming belt from a filtered Depot Mk.I with a Logistics Distributor set to demand Space Warpers. Supply logistics bots and a provider in range. The blueprint includes a sorter and adds a Tesla Tower if needed. |
| `auto` | Use regular storage where possible. With `--latitude --optimize throughput`, also consider a requester box for a full ILS. Otherwise a full ILS uses a labeled manual inlet, except in pizza mode where exposed inlets are forbidden. PLS-only plans need nothing. |

A new demand slot requests **500 Space Warpers** in regular storage. This
buffer is separate from the dedicated 50-warper tank. A station already
handling Space Warpers keeps its original quantity and supply/demand mode.
A factory **producing** Space Warpers still requests maximum output storage
and can refill its tank internally.
Do not add a loop from the station back to itself. With an external feed, the
belt enters an input port with no outgoing storage binding. Such a feed is
service traffic, never a product-return belt. It needs actual Space Warpers;
the signal icon alone does not supply any.

The station must have a free port for `belt` or `box`. Modules with all 12
ports in use can still use a regular storage slot. The search can instead
choose fewer production lines if space is needed for service. The fitter
checks short, straight approaches; it does not search arbitrary routes from
some distant supplier. Manual hookup coordinates follow the conventions in
[blueprint placement](blueprint-format.md). Bot travel, vessel routing and
external connecting belts are not generated.

## Automatic service at a specified latitude

Throughput comes first. At equal output, `--warpers auto` at a specified
latitude prefers fewer exposed automatic service belts across the factory,
including automatic proliferator feeds. This avoids simply moving a manual
hookup from warpers to spray. A full ILS can take a requester-fed warper belt
while another ILS in the same factory uses regular storage. A box needs a
clear belt approach, depot, requesting distributor, sorter and power. If the
research, space or budget doesn't allow it at the best rate, a labeled manual
inlet is still valid. An explicit `--warpers belt` stays manual.

In the [Titanium Alloy example](../README.md#getting-more-production-from-each-station),
three ingredients, the product and Mk.III spray occupy all five slots. At
3,600/min the distributor requests **Space Warpers**, not proliferator. Supply
bots and an in-range warper provider. The report identifies the warper method
for each hub separately from the automatic **spray** feed counts.

## In-game prerequisites and rates

Requesting warper service assumes **Logistics Carrier Engine Lv.4** for the
dedicated tank. The optimiser's research profiles do not track this upgrade.
A warper crafting recipe is unnecessary when importing; `box` does require
the depot and distributor unlocks. Provide power, drones, ships and sufficient
transport capacity. Select the same network and range settings you intend to
use in game.

The [station reference](https://dspbp.com/en/tips/stations/) describes the
50-warper tank, automatic refill from regular storage and one warper consumed
per warp (two for a round trip with both legs warped). See also the
[ILS reference](https://wiki.biligame.com/dsp/星际物流运输站). Traffic depends on
destination, dispatch frequency and distance; it is not a fixed recipe input.
Reported production is gross output entering stations, before variable vessel
consumption. If the requested product is Space Warpers, the amount available
for export can therefore be lower. These layouts were checked with offline
blueprint parsers and placement diagnostics, not by simulating vessel traffic.
