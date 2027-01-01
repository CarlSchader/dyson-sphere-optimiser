# Sizing a factory against a station cap

`--max-stations N` is a total construction constraint, not a station count per recipe, per blueprint, or per station type. An ILS and a PLS each cost one. A separate proliferator station costs one more; a box or exposed supply belt costs no station but still uses space and buildings. Repeating a blueprint repeats **all** its costs. Research's facility limit remains a separate, per-paste limit. These constraints can be combined with the existing building budget and imported-item supply limits.

For a direct Processor factory with one production ILS, select Mk.III to coat both incoming ingredients and outgoing Processors (the default target with a tier). Use `--spray-target inputs` for input-only coating or omit `--proliferator` for no spray:

```sh
python -m dsp Processor --optimize throughput --station ils --max-stations 1 --proliferator 3 --warpers auto
```

A station cap by itself bounds throughput. `--optimize throughput` maximizes sustained **requested product per minute into stations**, not the number of output ports, their summed nameplate rates, spare ingredient capacity or co-products. The first example needs all twelve ports for production. A requester box ties an exposed belt at 18,000 Processors/min, so automatic delivery selects the box. Reusing the production hub would require giving up an ingredient or return port and would lower throughput.

## Delivery tie-breaks

In an ILS factory with `--optimize throughput --warpers auto`, equal net rates first favor fewer exposed automatic service inlets. This applies to ordinary and `--latitude` placements; `--pizza` already forbids exposed inlets. Count automatic warper and spray inlets together, including repetitions. An exposed belt explicitly requested by the user is not an automatic choice. A warper box does not count as a spray box, and an ILS with a free storage slot still uses it for warpers.

At a station cap with automatic spray delivery, remaining ties prefer reusing a production ILS/PLS to a distributor requester box, a box to a dedicated spray station, and a dedicated station to an exposed inlet. Having a free storage slot does not imply that a free port exists. Locked or over-budget hardware is never preferred to a feasible solution.

For a mixed factory with a station cap and automatic spray, minimize the remaining spray tie-breaks **in order**: exposed spray inlets, dedicated spray-only stations, and spray requester boxes. Count each physical feed once per placement, including repeats, not once per coater or recipe. Reuse incurs no penalty but earns no credit: adding stations cannot improve the score merely by increasing the number of reuses. Unsprayed and inherited-only effects need no feed. Compare summed module footprint, then total buildings, after these counts tie. Footprint counts each stamp's reserved rectangle, not the projected area after repacking.

For example, at −60° the [dense Titanium Alloy example](warpers.md#automatic-service-when-maximizing-throughput) with `--supply 'Titanium Ingot=3600'` reuses the production ILS for Mk.III and receives warpers via a requester. Add `--budget 891` and the search can still return 3,600/min by reversing the arrangement: the requester now needs a **proliferator** provider, leaving an ILS slot for warpers. The change avoids an exposed inlet without sacrificing throughput.

With **no station cap**, `--optimize throughput --warpers auto` can also compare a spray requester when a full ILS would otherwise need a manual warper inlet. It does not add a loose spray belt to that search. For these competing automatic feeds, equally automated plans prefer spray reuse, then a spray requester, then a dedicated spray station. Remaining ties favor fewer buildings. Explicit spray choices skip the spray preference. A fixed target rate still uses its selected objective (buildings, footprint or power) rather than the throughput service order.

## Connected production chains

`--intermediates belt` and `--intermediates box` can fit several recipes behind a single station without reserving ports or storage for every intermediate. The [chain router](intermediates.md) sizes complete stamps separately from the independent-module allocator below. It checks each physical hub, including spray-only stations, tank ports and repeated copies. For example, the following PLS uses four slots: Iron Ore, Copper Ore, Proliferator Mk.III and Circuit Board. Both ingots stay inside the stamp.

```sh
python -m dsp 'Circuit Board' --inputs raw --rate 120 --proliferator 3 \
  --station pls --max-stations 1 --intermediates belt
```

Default joint search can also try this route when the independent layouts exceed the station cap. It does not lower the selected throughput for local links. Use `--intermediates native` to restrict the search to the original station and direct-sorter layouts.

## What is optimized exactly?

The graph search supplies a finite set of balanced recipe/mode plans and physical stamps. For a **given plan and its stamp families**, the allocator considers every non-overlapping grouping offered by the layout search. A supplier hidden inside a shared module must be exclusive to its parent. This makes the mergeable edges a forest. A choice of module variant for a group can be repeated any positive integer number of times; a different group can choose a different variant, including a different service source. A block uses **one variant** across its repetitions, not a mix of small and large stamps that make the same recipe. Zero-station production is not an alternative in station-capped mode. These limits matter: the result is not a proof of optimality over arbitrary blueprints, mixed variants or all game recipes.

At a trial final-product rate, each stamp's exact material-balance demand and actual physical capacity determine the minimum integer number of repeats. For station-only feasibility the solver minimizes station count across the whole forest. If a building budget is also active, it keeps the non-dominated *pairs* of total stations and buildings. A station-cheaper alternative can thus coexist with a building-cheaper one; picking minimum stations for each stage would not always work. Final scoring additionally preserves the footprint or other objective of each potentially useful alternative.

The maximum is either the exact material-supply limit or a bottleneck stamp rate times an integer. The search uses rational breakpoints and binary search; it never rounds to an item, belt, or display tick. A sparse frontier stores only observed costs, and factories exceeding the available slack can be discarded. Huge limits do not create equally huge arrays or lists of repeated buildings. Runtime still depends on the number of real alternatives, non-dominated resource combinations, and the bit length of the input.

The reported rate assumes adequate power and continuously supplied external routes; it is **gross** flow into station buffers. No drone/vessel count, interstellar distance, round-trip time, or rate of warper consumption is inferred from this construction limit.
