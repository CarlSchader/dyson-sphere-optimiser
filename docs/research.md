# Vanilla production data and research

The catalog targets **Dyson Sphere Program 0.10.35.29659**. It contains 175 item IDs, 161 deterministic crafting recipes, and the 23 production/transport equipment types used to construct unsprayed rows, plus spray coaters, depots and distributors. It includes rare-resource alternatives, all six matrices, logistics equipment and Dark Fog recipes. Baseline recipes are unsprayed; optional proliferation is described below. Stacked belts, cargo stacking research and vertical lab stacks are not modeled. Recipe 115 is intentionally absent: a fractionator recirculates hydrogen and its stochastic conversion rate depends on belt flow. Recipe 40 is the deterministic collider route to deuterium.

## Choose research to match your save

A preset describes **what you can build and what you can manufacture**, not just which assemblers you have. These cumulative snapshots are conveniences, not a save reader or claims about a mandatory research path.

| Preset | Representative unlocks | Mass Construction / facilities per paste |
| --- | --- | --- |
| `early` | First portion of blue science: electromagnetic matrix and lab, Mk.I assembler/belt/sorter, arc smelter, Tesla tower, electric motor. No processor, oil refining, or logistics station. | I / 150 |
| `mid` | Crafting techs available through red-matrix research, including Mk.II assembler, oil refining, chemical plant, processor, structure matrix and **PLS**. The tech for PLS also unlocks Mk.III belts; Mk.III sorters come with Mk.II belts. | III / 900 |
| `late` | Through purple-matrix research, including Mk.III assembler, plane smelter, quantum chemical plant, collider, pile sorter, **ILS** and gravity matrix. No special Dark Fog machines or universe matrix. | IV / 3,600 |
| `all` | Every cataloged recipe/equipment unlock, including green-matrix and hidden Dark Fog technology. | VI / unlimited |

Mass Construction levels I–VI allow **150, 300, 900, 3,600, unlimited, unlimited** facilities respectively. Each belt tile, sorter, pole, station and machine counts. Level VI removes the remaining foundation limit, not another facility limit. Presets assume Mass Construction I or better; the game does not permit pasting before that upgrade.

Use `python -m dsp --list techs`, `--list equipment`, or `--list recipes --research mid` to inspect the catalog. `--unlock-tech` and `--lock-tech` accept names or displayed numeric **technology** IDs. They change only the recipes and buildings directly unlocked by that tech; prerequisites and dependents are not added or removed automatically. `--use` and `--cap` restrict equipment within those unlocks; `--mass-construction` changes the facility limit separately. Item, recipe, and technology IDs are separate namespaces.

```sh
python -m dsp Processor --research mid --unlock-tech 'Interstellar Logistics System' \
  --lock-tech 'High-Speed Assembling Processes' --station ils --format report
```

```python
from dataclasses import replace
from dsp import generate
from dsp.catalog import MASS_LIMITS, RESEARCH

# Same techs as the command above; add titanium alloy production for raw chains.
profile = (RESEARCH["mid"]
           .with_technologies(1605, "High-Strength Titanium Alloy")
           .without_technologies(1202))
profile = replace(profile, limit=MASS_LIMITS[4])
result = generate("Processor", 60, research=profile, inputs="raw")
```

For a precise allow-list, use `Research(machines=frozenset({...}), recipes=frozenset({...}), limit=...)` or `dataclasses.replace` on a preset. A custom profile can have a recipe without a machine to make it; the planner rejects such a request. Locking a recipe doesn't prevent you from importing its output. For example, a `mid` build can manufacture reinforced thrusters but cannot smelt titanium alloy: specify `--inputs raw --import 'Titanium Alloy'` or unlock its technology. This distinction is intentional.

## What is manufactured?

- `direct` (or `1`) makes only the requested product from supplied ingredients. Depth `2` also manufactures its ingredients; `raw` continues to the defined raw-resource boundary. An item is manufactured if its **shortest** distance from the target is less than the requested depth. Once in scope, its stage serves *all* internal consumers. `--import ITEM` stops that item everywhere. An unrelated import or unused recipe override is rejected rather than silently ignored.
- Raw plans assume external mines, pumps and collectors. Ore, stone, coal, crude oil, water, rare veins, harvested logs/fuel, critical photons (ray receivers), and Dark Fog drops are external. Silicon ore is mined by default; `--recipe 'Silicon Ore=34'` selects stone-to-silicon smelting. Standard recipes manufacture sulfuric acid, organic crystals, hydrogen, and deuterium where needed; import them explicitly to use ocean pumping, crystal veins, gas giants or an existing factory. Raw Orbital Collector builds must explicitly import `Accumulator (full)`: charging isn't modeled as a crafting recipe.
- For each item the planner selects the first unlocked, supported recipe in native ID order unless overridden. This favors standard recipes over rare resources in the default row search. Use `--recipe Graphene=32` to pin a recipe, or `--search joint` to compare alternative recipe graphs within a search budget. Item-specific pins remain fixed during the search. Rates are exact fractions of items or machine cycles per minute, not rounded integer runs.
- Demand is aggregated before sizing shared suppliers. If a recipe makes two products, a cycle supplies both; its cycles are never counted twice. Co-products from required production reduce the shortfall before extra cycles are scheduled. `--recipe Graphene=32` credits its incidental hydrogen against other sources. `--recipe Hydrogen=32` specifically chooses fire ice to meet hydrogen demand, using its graphene too unless you explicitly select a different recipe for graphene. Conflicting overrides that introduce cyclic supplier priorities are rejected, not silently replaced. Always provide an outlet for reported surplus; a full by-product belt stops the producer.
- X-ray cracking (58) and reformed refinement (121) consume an item they also produce. Their catalog records describe the actual **gross** I/O. The row planner rejects them: they need seeded feedback routing and cannot be treated as ordinary feed-forward stages.

A 60/min raw processor build, for example, requires **120 iron ore, 180 copper ore and 480 silicon ore per minute**. The copper stage serves both circuit boards and microcrystalline components. Depth `2` instead imports **120 iron ingots, 180 copper ingots and 240 high-purity silicon per minute**. Neither build silently imports processors or chips because a machine/recipe is locked.

## Proliferation

Proliferation is off by default. A sprayed stage must coat **every unit of every ingredient** before it enters the machine. Manufactured products emerge unsprayed. Speedup and extra products are mutually exclusive; both multiply the machine's active power draw. Extra products increase **all** outputs of the recipe, not its inputs; speedup increases batches per machine per minute, not output per batch. Fractional outputs represent long-run averages, not a promise of a bonus on the first craft.

| Proliferator | Base sprays | Sprays per self-coated unit, gross / net | Extra output | Speed increase | Machine power |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mk.I | 12 | 13 / 12 | 12.5% | 25% | 1.3× |
| Mk.II | 24 | 28 / 27 | 20% | 50% | 1.7× |
| Mk.III | 60 | 75 / 74 | 25% | 100% | 2.5× |

The `productive` flag in the vanilla recipe data determines which recipes admit extra products. For instance, copper ingots, circuit boards, plasma refining and matrix production admit both modes. ILS, Mk.II belts, collider deuterium, mass-energy storage and antimatter fuel rods are speed-only. This is a per-recipe rule, not a rule against all buildings or all collider recipes. Coater research and the selected tier are required. A PLS/ILS delivery also requires the corresponding station; box delivery requires both Depot Mk.I and Logistics Distributor. Supply logistics bots for a distributor, **not** station drones.

**Ingredients versus consumables.** `raw` expands recipe ingredients to the extraction boundary. Proliferator for **coaters** is a separate external stream: each sprayed row receives canisters through its chosen delivery method, even in a raw factory. The planner does not silently build a proliferator chain. `Stage.spray_rate` is incoming **proliferator items/min**, not spray charges. `Plan.imports` sums the two streams by item ID. For example, a Mk.II proliferator factory might craft Mk.I as a recipe ingredient but still import Mk.I to feed its coaters. Sum `spray_rate` for stages using a given tier to distinguish this auxiliary draw from recipe imports of that item.

**Throughput caps.** A cap on an item supplied both as an ingredient and as spray limits their **combined external draw**, not two independent allowances. When a proliferator is itself the requested output, a supply cap on its ID limits only the incoming canisters for coating: the target is still manufactured. If the only cap is on spray, an `auto` candidate using no spray can repeat without bound. Force a sprayed mode, add a cap on an ingredient every candidate needs, or add a building budget to get a finite maximum.

**First fill and self-spray.** Start with power, a continuous **external supply of ordinary, unsprayed canisters**, and empty belts. Fill the spray feed and return buffer before opening ingredient feeds; a coater does not hold back uncoated cargo if empty. The self-coater's downstream sorter returns canisters up to its top port. Its first charges can come from initially unsprayed canisters (or prime it by hand); thereafter the loop returns coated ones. One gross charge per incoming canister goes into coating that canister, leaving the net values above. Steady-state rates exclude this one-time first fill and transit delay; they do not assume free pre-sprayed canisters or a magically prefilled blueprint. Mk.I self-spray offers no net savings.

Estimated power counts each active coater at 90 kW for unstacked cargo, a depot at zero and a distributor at 18 kW standby; bot charging, like drone charging, is variable and excluded.

For example, **500 circuit boards/min** with Mk.III extra products on only the final stage consume 400 iron ingots, 200 copper ingots and **10 Mk.III proliferators/min**. Applying extra products to both smelters as well reduces raw demand to **320 iron ore and 160 copper ore/min** but raises spray demand to **18/min**. With self-spray on all three stages the same ore and product rates require **540/37 proliferators/min**. The underlying API is `plan(product, rate, research, ..., sprays={recipe_id: Spray(tier, mode, delivery, self_spray)})`; IDs here are **recipe IDs**, not output item IDs. `Stage.outputs` reports the adjusted per-cycle yield; `Plan.recipe_ids` includes candidate suppliers idled because another recipe's co-product suffices.

## Bounds on recipe choices

`dsp.recipes.alternatives` enumerates reachable combinations of unlocked, feed-forward recipes. It includes rare recipes (even multiple substitutions in one plan), respects the selected depth and external input boundary, and treats stone-to-silicon as an alternative to mining. It does not introduce an import merely to cover a locked/missing recipe. To allow a raw ocean or gas giant source for a normally manufactured item, name that import. Supplies given as `optional_imports` may be absent from some graphs: a kimberlite cap, for example, doesn't limit a graphite-only diamond line. If the objective is maximum throughput, add a building budget or another binding supply cap to avoid an unbounded route.

The search prefers the standard graph first, then graphs with fewer substitutions. Unreachable choices are never multiplied together, and the iterator can stop after a fixed number of viable graphs. Its finite space is **one primary recipe per manufactured item**, shared internal suppliers and co-product credits; it does not enumerate arbitrary mixtures of recipes for the same item, seeded recycling loops, or every possible factory. Exhausting this graph family is not a proof of global layout optimality.

## Logistics and power values

- Mk.I, II and III belts carry 6, 12 and 30 unstacked cargo/s. Mk.I–III sorters use base 1-grid rates 1.5, 3 and 6 cargo/s, divided by reach. Pile sorters use an unupgraded, unstacked one-grid offload of 800/min divided by reach, rather than a fully upgraded stacked-belt rate.
- Active machine/sorter power is in kW; belts and Tesla towers draw none. Stations are counted at **60 kW standby**, not max charging power (60 MW PLS, 300 MW ILS). Drone trips, vessel charging, throughput variability, and insufficient power/supply are not simulated. See [blueprint format and placement](blueprint-format.md) for the configured station charge settings.
- A PLS has **4 storage types**, 5,000 units of each before capacity research; an ILS has **5 types**, 10,000 of each. More storage research does not create extra types. Stations have 12 belt ports.

## Sources and notices

- [DSP Workshop catalog, pinned revision `e0703fd`](https://github.com/dsp-workshop/catalog/tree/e0703fddc1086870fdd291a9dbfd048913204256/src/data): numeric item/model/recipe IDs, English names, gross input/output counts, recipe ticks (60 per second), machine speeds and power, and station capacities from the published 0.10.35.29659 catalog (MIT). Copyright (c) 2026 dsp-workshop.
- [FactorioLab DSP data and ID map, pinned revision `8975bb6`](https://github.com/factoriolab/factoriolab/tree/8975bb62485f292de50af39e84c5517ea3c1dbed/public/data/dsp): relationships between crafting technologies, unlocks, and matrix costs, plus a cross-check of deterministic recipe rates (MIT). Copyright (c) 2020-2026 Doug Broad. The two more recent technologies missing numeric IDs from this map (Holo Beacon and Dark Fog Lens) are available by name; no ID is guessed.
- The [DSP Wiki technology tree](https://dsp-wiki.com/Technologies), [Mass Construction](https://dsp-wiki.com/Mass_Construction_(Upgrade)), [PLS](https://dsp-wiki.com/Planetary_Logistics_Station), [ILS](https://dsp-wiki.com/Interstellar_Logistics_Station), [sorters](https://dsp-wiki.com/Sorter), [pile sorter](https://dsp-wiki.com/Pile_Sorter), and [proliferator](https://dsp-wiki.com/Proliferator) were consulted for names, facility limits, station behavior, and throughput figures. The base tier effects are cross-checked against FactorioLab; same-tier gross charges (13/28/75) against the [DSP proliferator guide](https://dspbp.com/en/tips/spray/). Native `productive` flags and auxiliary model/power figures come from the pinned Workshop catalog. No wiki text, images, game assets or other generators' code are bundled. The tech snapshots, graph solver, and normalization are this project's own.

The MIT permission notice for the two catalogs above follows:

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
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
> SOFTWARE.
