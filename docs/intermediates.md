# Transport between production stages

`--station` controls how the factory receives **external ingredients** and exports **finished products and surplus**. `--intermediates` (alias `--intermediaries`) controls how one recipe hands its products to another. Include the producers with `--inputs raw` or a depth such as `--inputs 2`. The default `--inputs direct` imports all ingredients of the final recipe, so there is nothing to connect.

```sh
# One station: request ores and spray, belt the ingots, supply Circuit Boards
python -m dsp 'Circuit Board' --rate 120 --inputs raw --station ils \
  --max-stations 1 --warpers auto --proliferator 3 --intermediates belt

# External PLS, local bots between stages
python -m dsp 'Circuit Board' --inputs raw --station pls --intermediaries box

# Connect the labeled external belts yourself; ingot belts are already wired
python -m dsp 'Circuit Board' --inputs raw --station none --intermediates belt --proliferator 3

# Require belts through four levels of production; use boxes at the edges
python -m dsp 'Space Warper' --recipe 'Space Warper=79' --rate 60 --inputs 4 \
  --station box --intermediates belt --optimize footprint --dense --combine \
  --proliferator 3 --spray-mode extra --cap belt3 --cap 'Pile Sorter' \
  --cap assembler2 --cap 'Arc Smelter' --cap 'Chemical Plant'
```

| `--intermediates` | Behavior |
| --- | --- |
| `auto` (default) | Prefer local connections. Keep an efficient whole-factory direct-sorter design when possible. If belts don't fit, retain the original logistics. Box factories can fall back one material at a time. |
| `belt` | Require physical conveyor paths for **every** manufactured intermediate. A direct sorter, station trip, bot or pair of loose belt ends is not a substitute. |
| `box` | Use filtered supplier and requester depots for intermediate transfers. Requires Depot Mk.I and Logistics Distributor research. The external logistics do not change. |
| `native` | Use the original independent layouts and eligible direct-sorter groups, without the intermediate router. With `--station box` this is the box-only design. |

In Python, use `generate('Processor', station='pls', inputs='raw', intermediates='belt')`. `result.plan.stages` gives the material balance in supplier order. A connected module's `stages` and `parts` describe the recipes and installed equipment, `belt_items` lists the internally belted item IDs, and `row.capacity` is the stamp's terminal product rate. Stage quantities already include all `repeat` copies. The CLI lists the transport methods and any remaining handoffs.

## What is connected

- **ILS and PLS:** the first example fits one ILS instead of three separate stations. A PLS also fits: its four storage slots hold Iron Ore, Copper Ore, Proliferator Mk.III and Circuit Board. Multiple spray belts can share a storage slot, but each needs a physical socket. A regular ILS warper slot or a separate tank inlet is reserved when requested. The [station cap](station-allocation.md) counts every physical hub and repeat. `--station auto` still selects ILS, PLS or exposed belts according to research.
- **Exposed belts:** the router brings the remaining manual cargo and spray ends to the edge of the stamp and labels them. Do not supply an intermediate again. `--combine` can export an already connected, single-copy stamp; it cannot pack multiple open production stamps. Paste repeated copies individually and supply each one.
- **Box logistics:** the Space Warper example connects Diamond, Strange Matter, Processor, Plane Filter, Graviton Lens, Quantum Chip and Gravity Matrix. With box logistics this removes 14 depots and 14 distributors. Eight requesters serve eight ingredients (the Diamond smelters share one Graphite feed), eight supply the coaters, and one box supplies Warpers. The target remains 60/min. The same chain can use `--station ils --max-stations 2 --warpers auto` with automatic box spray delivery. `--no-icarus` applies to every distributor, including intermediate and service boxes.
- **Shared requesters:** when several recipes in one stamp request the same cargo, the router also tries one box with two to four independent exits. For example, try `python -m dsp Processor --inputs 2 --station box --proliferator 3 --optimize footprint --dense --cap belt1 --cap sorter1 --cap assembler1`. Circuit Boards and Microcrystalline Components can share a Copper Ingot requester. This also applies to bot-fed intermediates behind stations or exposed belts. The combined cargo must fit the source at the stamp's installed capacity. The optimizer compares actual routes and can keep separate boxes to avoid longer belts, a larger footprint or a budget overrun. Independent pastes never rely on each other's local belts.
- **Spray:** the producer's output coater is before the link; any required input coater is after it. Already coated material isn't charged again. Spray canisters remain a separate service, even when the factory also manufactures the same item. `--spray-delivery` and `--self-spray` apply as usual. An explicit delivery method is never replaced to fit a cap.
- **Shared ingredients and co-products:** a raw Processor factory sends Copper Ingots to both Circuit Boards and Microcrystalline Components. Belt branching uses real Splitters (recipe 87) and relies on backpressure, not programmed ratios. A priority junction uses an internal co-product before drawing a top-up from outside, or feeds consumers before exporting surplus. Only the net difference needs an external connection.

A connected stamp is self-contained even without `--combine`. Combining packs copies or independent modules; it does not add cargo links. Connect the banks to grid power, keep bot providers in range, and drain all products and co-products. Bot, drone and vessel traffic is not simulated.

## Search and limits

Local links can cost **more belts, buildings or land** than separate rows, especially when many ports need to cross. Compare `native` if the smallest independent factory matters more than avoiding intermediate logistics. In automatic mode, joint search tries routing the selected graph and can also recover a plan rejected by the station cap. It will not reduce the selected throughput to get a local link. With ILS, PLS and exposed belts, `--search rows` keeps the original separate rows unless `belt` or `box` is explicit. Pizza slices and seeded feedback loops keep their original routing; explicit intermediate routing is not supported for those layouts.

The router checks aggregate trunk rates, sorter transfers, coating, research and the actual building bill. Station stacking applies only to outgoing station belts, not machine outputs. The connected station layouts size rows conservatively for unstacked inputs, then attach the hubs and charge for the real stack heights at coaters. They try different station positions, port assignments and stamp sizes, using straight channels with raised crossings or short ground paths. Box layouts can rotate and interlock the original banks, reverse uncoated intakes and retry smaller repeated groups. Their compaction figures describe the rows before linking.

The search is bounded to 48 physical rows, junctions and endpoint groups per routing attempt, subject to placement and per-paste construction limits. Failure to find a route is not proof one is impossible. Reduce the depth or rate, change the service delivery, or use `auto` to allow fallback. Check the paste preview on clear terrain; geometry validation is offline.
