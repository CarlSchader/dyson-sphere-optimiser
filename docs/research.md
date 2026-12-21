# Vanilla production data and research

The catalog targets **Dyson Sphere Program 0.10.35.29659**. It contains 175 item IDs, 161 deterministic crafting recipes, and the 23 equipment types used to construct rows. It includes rare-resource alternatives, all six matrices, logistics equipment and Dark Fog recipes. These are base recipes: no proliferator bonuses, production acceleration, stacked belts, cargo stacking research, or vertical lab stacks. Recipe 115 is intentionally absent: a fractionator recirculates hydrogen and its stochastic conversion rate depends on belt flow. Recipe 40 is the deterministic collider route to deuterium.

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
- For each item the planner selects the first unlocked, supported recipe in native ID order unless overridden. This favors standard recipes over rare resources; it is **not** an optimization across alternative recipe graphs. Use, for example, `--recipe Graphene=32` to make graphene from fire ice. Rates are exact fractions of items or machine cycles per minute, not rounded integer runs.
- Demand is aggregated before sizing shared suppliers. If a recipe makes two products, a cycle supplies both; its cycles are never counted twice. Co-products from required production reduce the shortfall before extra cycles are scheduled. `--recipe Graphene=32` credits its incidental hydrogen against other sources. `--recipe Hydrogen=32` specifically chooses fire ice to meet hydrogen demand, using its graphene too unless you explicitly select a different recipe for graphene. Conflicting overrides that introduce cyclic supplier priorities are rejected, not silently replaced. Always provide an outlet for reported surplus; a full by-product belt stops the producer.
- X-ray cracking (58) and reformed refinement (121) consume an item they also produce. Their catalog records describe the actual **gross** I/O. The row planner rejects them: they need seeded feedback routing and cannot be treated as ordinary feed-forward stages.

A 60/min raw processor build, for example, requires **120 iron ore, 180 copper ore and 480 silicon ore per minute**. The copper stage serves both circuit boards and microcrystalline components. Depth `2` instead imports **120 iron ingots, 180 copper ingots and 240 high-purity silicon per minute**. Neither build silently imports processors or chips because a machine/recipe is locked.

## Logistics and power values

- Mk.I, II and III belts carry 6, 12 and 30 unstacked cargo/s. Mk.I–III sorters use base 1-grid rates 1.5, 3 and 6 cargo/s, divided by reach. Pile sorters use an unupgraded, unstacked one-grid offload of 800/min divided by reach, rather than a fully upgraded stacked-belt rate.
- Active machine/sorter power is in kW; belts and Tesla towers draw none. Stations are counted at **60 kW standby**, not max charging power (60 MW PLS, 300 MW ILS). Drone trips, vessel charging, throughput variability, and insufficient power/supply are not simulated. See [blueprint format and placement](blueprint-format.md) for the configured station charge settings.
- A PLS has **4 storage types**, 5,000 units of each before capacity research; an ILS has **5 types**, 10,000 of each. More storage research does not create extra types. Stations have 12 belt ports.

## Sources and notices

- [DSP Workshop catalog, pinned revision `e0703fd`](https://github.com/dsp-workshop/catalog/tree/e0703fddc1086870fdd291a9dbfd048913204256/src/data): numeric item/model/recipe IDs, English names, gross input/output counts, recipe ticks (60 per second), machine speeds and power, and station capacities from the published 0.10.35.29659 catalog (MIT). Copyright (c) 2026 dsp-workshop.
- [FactorioLab DSP data and ID map, pinned revision `8975bb6`](https://github.com/factoriolab/factoriolab/tree/8975bb62485f292de50af39e84c5517ea3c1dbed/public/data/dsp): relationships between crafting technologies, unlocks, and matrix costs, plus a cross-check of deterministic recipe rates (MIT). Copyright (c) 2020-2026 Doug Broad. The two more recent technologies missing numeric IDs from this map (Holo Beacon and Dark Fog Lens) are available by name; no ID is guessed.
- The [DSP Wiki technology tree](https://dsp-wiki.com/Technologies), [Mass Construction](https://dsp-wiki.com/Mass_Construction_(Upgrade)), [PLS](https://dsp-wiki.com/Planetary_Logistics_Station), [ILS](https://dsp-wiki.com/Interstellar_Logistics_Station), [sorters](https://dsp-wiki.com/Sorter), and [pile sorter](https://dsp-wiki.com/Pile_Sorter) were consulted for names, facility limits, station behavior, and throughput figures. No wiki text, images, game assets or other generators' code are bundled. The tech snapshots, graph solver, and normalization are this project's own.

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
