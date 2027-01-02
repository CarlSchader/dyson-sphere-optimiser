# Vanilla production data and research

The catalog targets **Dyson Sphere Program 0.10.35.29659**. It contains 175 item IDs, 161 deterministic crafting recipes, one probabilistic process, [Accumulator charging and discharge](charging.md) and 25 production/transport equipment types, plus splitters, Automatic Pilers, spray coaters, depots and distributors. It includes rare-resource alternatives, all six matrices, logistics equipment and Dark Fog recipes. Baseline recipes are unsprayed; optional proliferation and research-limited stacking are described below. A belt's nominal speed measures cargo positions, not necessarily single items. [Fractionation (115)](fractionation.md) recirculates Hydrogen. Its expected output depends on belt flow and conversion probability. Recipe 40 is the deterministic collider route to Deuterium.

## Choose research to match your save

Use [`--save mysave.dsv`](profiles.md#from-a-game-save) to read your actual research. A preset describes **what you can build and what you can manufacture**, not just which assemblers you have. The four progression snapshots (`early` through `all`) and the endgame equipment variant below are conveniences, not a save reader or claims about a mandatory research path.

| Preset | Representative unlocks | Mass Construction / facilities per paste |
| --- | --- | --- |
| `early` | First portion of blue science: electromagnetic matrix and lab, Mk.I assembler/belt/sorter, arc smelter, Tesla tower, electric motor. No processor, oil refining, or logistics station. | I / 150 |
| `mid` | Crafting techs available through red-matrix research, including Mk.II assembler, oil refining, chemical plant, processor, structure matrix and **PLS**. The tech for PLS also unlocks Mk.III belts; Mk.III sorters come with Mk.II belts. | III / 900 |
| `late` | Through purple-matrix research, including Mk.III assembler, plane smelter, quantum chemical plant, collider, pile sorter, **ILS** and gravity matrix. No special Dark Fog machines or universe matrix. | IV / 3,600 |
| `all` (default) | Every cataloged recipe/equipment unlock, including green-matrix and hidden Dark Fog technology. | VI / unlimited |
| `all-no-fog-machines` | Everything in `all` except the Self-evolution Lab, Re-composing Assembler and Negentropy Smelter and their three crafting recipes. Dark Fog Lens, Strange Annihilation Fuel Rod and Universe Matrix remain available. | VI / unlimited |

`generate()` and the CLI assume `all` unless given a preset or research profile. This also applies to `--list` and `--export-research`. Use `--research all-no-fog-machines` for maximum research without the three Dark Fog production machines. It is exactly `--research all --lock-tech 1901 --lock-tech 1902 --lock-tech 1903`, not a way to disable every Dark Fog recipe. Use `--research late` instead for purple-matrix progression and its lower upgrade levels.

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
- Raw plans assume external mines, pumps and collectors. Ore, stone, coal, crude oil, water, rare veins, harvested logs/fuel, critical photons (ray receivers), and Dark Fog drops are external. The standard route mines silicon ore; joint search can also choose stone-to-silicon smelting. Use `--import 'Silicon Ore'` to require an external supply or `--recipe 'Silicon Ore=34'` to require smelting. Standard recipes manufacture sulfuric acid, organic crystals, hydrogen, and deuterium where needed; import them explicitly to use ocean pumping, crystal veins, gas giants or an existing factory. Orbital Collector builds beyond direct depth can [charge Accumulators](charging.md) from grid surplus. Use `--import 'Accumulator (full)'` to skip charging, or `--import Accumulator` to charge externally supplied empty cells.
- By default `generate()` and the CLI use joint search, comparing alternative recipe graphs and layouts within a search budget. `--search rows` uses the first unlocked, supported recipe in native ID order for each item, favoring standard recipes over rare resources. Item-specific pins such as `--recipe Graphene=32` remain fixed in either mode. Rates are exact fractions of items or machine cycles per minute, not rounded integer runs.
- Demand is aggregated before sizing shared suppliers. If a recipe makes two products, a cycle supplies both; its cycles are never counted twice. Co-products from required production reduce the shortfall before extra cycles are scheduled. `--recipe Graphene=32` credits its incidental hydrogen against other sources. `--recipe Hydrogen=32` specifically chooses fire ice to meet hydrogen demand, using its graphene too unless you explicitly select a different recipe for graphene. Conflicting overrides that introduce cyclic supplier priorities are rejected, not silently replaced. Always provide an outlet for reported surplus; a full by-product belt stops the producer.
- X-ray Cracking (58) and Reformed Refinement (121) require a seeded return line. They are considered only when explicitly pinned; choosing `--inputs raw` or `--search joint` never silently introduces this startup requirement.

A 60/min raw processor build using the standard recipes, for example, requires **120 iron ore, 180 copper ore and 480 silicon ore per minute**. The copper stage serves both circuit boards and microcrystalline components. Depth `2` instead imports **120 iron ingots, 180 copper ingots and 240 high-purity silicon per minute**. Neither build silently imports processors or chips because a machine/recipe is locked.

## Seeded refinery loops

Pin `Hydrogen=58`, `'Energetic Graphite=58'` or `'Refined Oil=121'` with `--recipe`. The refinery, its recipe and the **Splitter** (recipe 87) must be unlocked. Both recipes take 4 seconds at base speed. A priority splitter reserves the recurring ingredient before overflow goes to the station or exposed output. Its capacity and the refinery sorters must support the **gross** flow, even when the station receives much less:

| Recipe | Gross inputs per craft | Gross outputs per craft | Priority return | Steady net transformation |
| --- | --- | --- | --- | --- |
| X-ray Cracking (58) | 1 refined oil, 2 hydrogen | 3 hydrogen, 1 energetic graphite | 2 hydrogen | 1 refined oil → 1 hydrogen + 1 energetic graphite |
| Reformed Refinement (121) | 2 refined oil, 1 hydrogen, 1 coal | 3 refined oil | 2 refined oil | 1 hydrogen + 1 coal → 1 refined oil |

At **60/min** with no spray, the raw routes balance both refineries together:

| Requested product | Plasma refining (16), crafts/min | Pinned recipe, crafts/min | External supply/min | Surplus/min |
| --- | ---: | ---: | --- | --- |
| Hydrogen (58) | 20 | 40 | 40 crude oil | 40 graphite |
| Energetic Graphite (58) | 30 | 60 | 60 crude oil | 90 hydrogen |
| Refined Oil (121) | 20 | 20 | 40 crude oil + 20 coal | none |

For example, plasma refining supplies all 40 refined oil consumed by cracking, **and 20 of the 60 requested hydrogen**. Making all 60 in the cracking module would overbuild. Likewise 40 of the 60 refined oil in the last example comes from plasma refining. Explicitly importing the fresh feed instead gives the direct transformation in the first table. Further recipe pins can select other coproducers; ordinary surplus and supply-cap rules still apply. A positive, single-commodity return *inside a refinery* is not permission for an arbitrary cycle between two plants. For example, pinning both `Hydrogen=58` and `'Refined Oil=121'` in a raw hydrogen chain makes each rely on the other's export; the planner rejects this inter-module cycle.

**Cold start is not continuous supply.** At minimum, put two units of the return item into each refinery to start its first batch, or prime each independent loop with the equivalent stock. A real line needs transit time and enough inventory to fill the return belt and buffers; two items per machine is a first-batch minimum, not a guarantee of immediate full throughput. With `--startup manual` (the default) load the refineries or their return belt yourself. With `--startup belt`, briefly supply the labeled starter inlet, then disconnect it. With `--startup station`, stock the existing **supply** slot for the returned item (load it by hand, or temporarily demand a delivery, then restore supply). After priming, disable/disconnect the indicated **startup output port** on each station, not the belt accepting net product. Do not keep purchasing your own exported product. None of the three methods counts starter stock toward imports, throughput, co-product surplus or recurring proliferator use.

**Spray and accounting.** These are speed-only recipes: input painting must coat the returning ingredient on every lap, because new machine discharge is unpainted. Output painting coats only the **net overflow** and any independently exported co-product, *after* the priority split. Painting an overflow never paints the internal return or boosts a refinery by itself, even if every fresh ingredient is already coated. At 60 direct crafts/min, X-ray Cracking paints 180 / 120 / 300 units per minute for `inputs` / `outputs` / `both`, respectively; Reformed Refinement paints 240 / 60 / 300. Previously painted fresh feed is credited normally. For the raw 60 hydrogen route with `both`, Mk.III extra products on plasma refining and speedup on cracking need **32 crude oil and 252 fresh charges/min**; the corresponding 60 oil route needs **32 crude oil, 20 coal and 172 charges/min**. Divide these charge totals by the net charges per canister below to get imported proliferator items/min. Belt stack height does not change that count.

In Python `Stage.inputs` and `Stage.outputs` are per-craft **net external** quantities. `Stage.gross_inputs` and `Stage.gross_outputs` give actual machine transfers (including the return); `Stage.recipe` always retains the original catalog data. `Stage.feedback` names the return item and both the reserved and overflow quantities; it is `None` for ordinary production. `spray.coats(recipe, item, demand=True)` addresses the input/return, `demand=False` the export, even when both share an item ID.

## Proliferation

Without a proliferator tier, no cargo is coated. With `--proliferator 1|2|3`, the default `--spray-target both` paints inputs **and** outputs of every recipe in scope. `--spray-recipe` narrows that scope by **recipe ID**. Choose a target explicitly when you want a different factory:

| `--spray-target` | What passes through a local coater |
| --- | --- |
| `inputs` | Incoming ingredients that are not already fully coated at this tier. |
| `outputs` | Every unit of every **exported** item, after unloading and before the belt exit or station buffer. Includes intermediates, bonus units and surplus co-products, but not a priority splitter’s internal return. No raw inputs are painted. |
| `both` | The two directions above. A matching supplier's already-painted cargo is **not** charged or coated twice. |
| `none` | Nothing. This disables proliferation even if a tier was supplied. |
| `auto` | Legacy optional input painting: the optimizer may skip an individual recipe. In contrast, the other three painting targets require the specified scope. |

**Machine effect.** The default `--spray-mode prefer-extra` uses extra products wherever supported, even when speedup would save buildings. Speed-only recipes still get speedup. Use `--spray-mode auto` to compare eligible effects per recipe. The `extra` and `speed` modes force a single effect.

**Painting cargo and boosting a machine are different operations.** Newly manufactured items leave a machine uncoated. Charging or discharging an Accumulator instead preserves its coating. Painting the output never benefits its producer. A stage receives an effect only when all units of **all** its ingredients arrive coated. Extra products increase every output per batch; speedup increases batches per machine per minute. Both effects raise active machine power; painting outputs alone does not. A selected output-only stage with raw inputs has effect `off` but still consumes spray. Conversely, a downstream stage outside the coating scope that receives only coated ingredients gets the native extra-products effect when allowed, otherwise speedup; it needs no local feed or coater. The stage does not pass its consumed coating on to newly manufactured items. Fractional bonus outputs are steady-state averages, not a promise of a bonus on the first craft.

**Transfers and mixed stock.** Imports are ordinary, uncoated items unless `--precoated-cells` explicitly guarantees coated full Accumulators for discharge. External cans for self-spray are uncoated. For intermediate ingredients, all actual suppliers' output plus any external top-up forms an item pool. Consumers and surplus draw proportionally from its sprayed and unsprayed portions: the planner doesn't reserve all the painted stock for a preferred consumer. A partially coated pool still needs a coater for an `inputs`/`both` stage, but it spends charges only on the fraction missing this tier. Without a coater the planner credits no whole-stage bonus for that partial stream; it doesn't speculate about favorable sorter timing. Idle suppliers don't dilute the pool. When a co-product can cover an imported ingredient or idle its normal supplier, the planner checks paint coverage against the actual solved material volumes. A direct machine-to-machine transfer cannot replace a required coating belt.

| Proliferator | Base sprays | Sprays per self-coated unit, gross / net | Extra output | Speed increase | Machine power |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mk.I | 12 | 13 / 12 | 12.5% | 25% | 1.3× |
| Mk.II | 24 | 28 / 27 | 20% | 50% | 1.7× |
| Mk.III | 60 | 75 / 74 | 25% | 100% | 2.5× |

The `productive` flag in the vanilla recipe data determines which recipes admit extra products. For instance, copper ingots, circuit boards, plasma refining and matrix production admit both modes. ILS, Mk.II belts, both Deuterium routes, mass-energy storage and antimatter fuel rods are speed-only. This is a per-recipe rule, not a rule against all buildings or all collider recipes. A speed-only recipe can still coat its outputs without boosting its producer; forcing extra products is rejected when that effect would actually apply. Coater research and the selected tier are required. A PLS/ILS delivery also requires the corresponding station; box delivery requires both Depot Mk.I and Logistics Distributor. Supply logistics bots for a distributor, **not** station drones.

**Ingredients versus consumables.** `raw` expands recipe ingredients to the extraction boundary. Proliferator for **coaters** is a separate external stream: each sprayed row receives canisters through its chosen delivery method, even in a raw factory. The planner does not silently build a proliferator chain. `Stage.spray_rate` is incoming **proliferator items/min**, not spray charges. `Plan.imports` sums the two streams by item ID. For example, a Mk.II proliferator factory might craft Mk.I as a recipe ingredient but still import Mk.I to feed its coaters. Sum `spray_rate` for stages using a given tier to distinguish this auxiliary draw from recipe imports of that item.

**Throughput caps.** A cap on an item supplied both as an ingredient and as spray limits their **combined external draw**, not two independent allowances. When a proliferator is itself the requested output, a supply cap on its ID limits only the incoming canisters for coating: the target is still manufactured. If the only cap is on spray, a `--spray-target auto` candidate using no spray can repeat without bound. Require an active painting target, cap an ingredient every candidate needs, or add a building or station budget to get a finite maximum.

**First fill and self-spray.** Start with power, a continuous **external supply of ordinary, unsprayed canisters**, and empty belts. Fill the spray feed and return buffer before opening ingredient feeds; a coater does not hold back uncoated cargo if empty. The self-coater's downstream sorter returns canisters up to its top port. Its first charges can come from initially unsprayed canisters (or prime it by hand); thereafter the loop returns coated ones. One gross charge per incoming canister goes into coating that canister, leaving the net values above. Steady-state rates exclude this one-time first fill and transit delay; they do not assume free pre-sprayed canisters or a magically prefilled blueprint. Mk.I self-spray offers no net savings.

Estimated power counts each active coater at 90 kW for unstacked cargo (scaled by actual pile height), a depot at zero and a distributor at 18 kW standby; bot charging, like drone charging, is variable and excluded. Inherited-only stages need neither a spray feed nor a self-coater.

For **500 circuit boards/min** from raw ores, Mk.III and extra products on eligible stages, the following are exact ordinary-canister rates:

| Target | Iron ore/min | Copper ore/min | Cargo units coated/min | Mk.III cans/min |
| --- | ---: | ---: | ---: | ---: |
| `inputs` | 320 | 160 | 1,080 | 18 |
| `outputs` | 400 | 200 | 1,100 | 55/3 |
| `both` | 320 | 160 | 1,580 | 79/3 |

In `both`, those 1,580 charges are 480 ores, 600 ingots, and 500 boards. The board assembler uses the painted ingots without a second charge. In `outputs`, unpainted ore gives the smelters no bonus, but the board assembler does get one. At **direct** depth with `outputs` it instead consumes 500 ordinary iron and 250 copper ingots and paints just the 500 boards, with no machine bonus. Self-spray changes the denominator from 60 to 74 net charges per external Mk.III canister, not the number of cargo units to paint.

The planner API is `plan(product, rate, research, ..., sprays={recipe_id: Spray(tier, mode, delivery, self_spray)}, spray_target='both')`. For compatibility, a directly constructed `Spray` defaults to `target='inputs'` if the caller doesn't override it. On a resolved `Stage`, `spray.coats(recipe, item)` identifies a physical belt to coat, `spray.needs_supply(recipe)` distinguishes local feeds from inherited-only effects, and `spray_rate` counts all required external cans. `Stage.outputs` reports adjusted per-cycle yield; `Plan.recipe_ids` also lists candidate suppliers idled by co-products.

## Reading the capacity report

`--rate` is the planned output **across all copies**. By default the CLI
prints each distinct module once. If a design needs multiple copies, the
report shows its planned share and capacity per paste. For example, with
`--search rows` three copies of a 250 Steel/min row can meet a 720/min
target at 240/min each. The default joint search also tries [paired box-fed
smelters](arrays.md#paired-box-fed-smelters) that share an output belt.
Use `--combine` to pack all copies into one paste when space and research allow.

**Capacity** is the maximum the installed
hardware can deliver with adequate supplies, power and output removal. The
report shows machine potential separately when transport limits it. A
bottleneck is a device or group of devices that binds **at capacity**, not
necessarily at the requested rate. The numbers beside belts and sorters are
in their own cargo items/min. Multiple limits can tie.

```sh
python -m dsp 'Magnetic Coil' --rate 360 --optimize footprint --station box \
  --proliferator 3 --spray-mode extra --cap belt1 --cap sorter1 --cap assembler1 --format report
```

Four Mk.I assemblers have 450 coils/min of machine potential with Mk.III
extra products. Their four output sorters can move 90 coils/min each and
the output belt carries 360/min. Both limits bind. The same hardware can
also deliver 360/min without spray **if you supply more ingredients**. At
360/min, spraying saves 72 Magnets and 36 Copper Ingots per minute.

The comparison keeps the selected machines, arms, reaches and belt routes
fixed. It does not redesign the factory, apply external supply caps, or
simulate a shortage of spray downstream. Rates include all repetitions
of the module. Ingredient savings compare the same planned output of
**that stage** with the unsprayed recipe; don't sum them as raw resource
savings across a chain. Shared modules and seeded loops show the recipe
effect without a same-hardware capacity estimate. Science, receivers and
sail ejectors use their own operating reports.

## Bounds on recipe choices

`dsp.recipes.alternatives` enumerates reachable combinations of unlocked recipes, adding the supported refinery feedback routes only for explicit pins. It includes rare recipes (even multiple substitutions in one plan), respects the selected depth and external input boundary, and treats stone-to-silicon as an alternative to mining. It does not introduce an import merely to cover a locked/missing recipe. To allow a raw ocean or gas giant source for a normally manufactured item, name that import. Supplies given as `optional_imports` may be absent from some graphs: a kimberlite cap, for example, doesn't limit a graphite-only diamond line. If the objective is maximum throughput, add a building budget or another binding supply cap to avoid an unbounded route.

The search prefers the standard graph first, then graphs with fewer substitutions. Unreachable choices are never multiplied together, and the iterator can stop after a fixed number of viable graphs. Its finite space is **one primary recipe per manufactured item**, shared internal suppliers and co-product credits; it does not enumerate arbitrary mixtures of recipes for the same item, arbitrary recycling networks, or every possible factory. Exhausting this graph family is not a proof of global layout optimality.

## Stacking upgrades

These are three **independent** capabilities. Researching one doesn't grant another or unlock the underlying machines. The presets set levels according to the matrices needed for the upgrades:

| Preset | Pile Sorter Upgrade | Logistics Station Integrated Logistics | Vertical Construction | Maximum lab layers |
| --- | ---: | ---: | ---: | ---: |
| `early` | 0 | 0 | 0 | 3 |
| `mid` | 0 | 0 | 2 | 7 |
| `late` | 5 | 0 | 5 | 13 |
| `all`, `all-no-fog-machines` | 6 | 3 | 6 | 15 |

To model a save exactly, use `RESEARCH["late"].with_upgrades(pile_sorter=2, station_stacking=0, vertical_construction=3)`. Omitted fields keep the preset's levels. The command-line equivalents are `--pile-sorter-level`, `--station-stacking` and `--vertical-construction`; `--max-lab-height 1` requests flat labs even if their research allows taller stacks. `with_technologies(3313, 3704, 3801)` raises the relevant families to *at least* levels 3, 4 and 1. `without_technologies(3313)` caps the pile-sorter family at 2. The levels do not make a locked station, sorter or lab placeable.

**Station output and ordinary sorters.** Mk.I, II and III belts carry 6, 12 and 30 cargo positions/s. Station integration levels 0–3 permit outgoing stacks 1, 2, 3 and 4 high; the limit applies to PLS **and** ILS belt outputs, not inbound cargo, storage capacity, or drone/vessel capacity. These three upgrades require white matrices. The generator assumes a well-stocked station; low stock can send short piles. Exposed ingredient belts are assumed unstacked. Ordinary Mk.I/II/III sorters move 1.5/3/6 cargo/s over one grid, divided by reach. They lift a whole pile from the belt but only one item from a machine, so a four-high station can help **input** arms; it cannot quadruple **output** or direct machine-to-machine arms. The old Mk.III *Sorter Cargo Stacking* upgrades 3301–3306 are obsolete and unavailable in modern vanilla. They are not the pile sorter's research.

**Pile sorter.** Current *Pile Sorter Upgrade* IDs are 3311–3316. It loads up to 2, 2, 3, 3, 4, 4, 4 cargo at levels 0–6 respectively. The corresponding **maximum outgoing pile height** is 1, 2, 2, 3, 3, 4, 4. Level 6 permits simultaneous pickup and drop regardless of reach. A single-tier belt, receiving machine or sparse supply may be a tighter bottleneck. The table reports **single-arm planning bounds in items/min**, not a universal multiplier:

| Pile level | Machine → belt, 1 grid | 2 grids | 3 grids |
| --- | ---: | ---: | ---: |
| 0 | 800 | 400 | 800/3 |
| 1 | 1,028 | 553 | 378 |
| 2 | 1,080 | 675 | 490 |
| 3 | 1,350 | 770 | 540 |
| 4 | 1,309 | 545 | 545 |
| 5 | 1,600 | 960 | 685 |
| 6 | 7,200 | 7,200 | 7,200 |

Level 0 retains the prior conservative 800/min divided by reach (published 2- and 3-grid offload measurements are higher). For levels 1–5, the [DSP Wiki's measured offload table](https://dsp-wiki.com/Pile_Sorter#Summary) covers every level, with a [second published source](https://dspbp.com/en/tips/belts/) for levels 0, 1, 3 and 5. The figures assume a single backlogged arm feeding a Mk.III belt; use rounded-down values instead of treating rounded measurements as exact physics. Specifically, the wiki reports **1,080 / 675 / 490** at L2 and **1,309 / 545 / 624** at L4 for reaches 1/2/3. L4 loads one more cargo than L3 but does not raise the belt unload stack: waiting for the fourth pickup can slow a trip. The reported L4 span-2/span-3 values are also nonmonotonic, so the planner uses the lower value, 545, for both spans rather than infer a faster three-grid arm. This is why a conservative L4 score can be worse than L3.

The [direction-specific measurements](https://dspbp.com/en/tips/belts/#pile-sorter-speed) for pre-ultimate **belt pickup** report ranges for unstacked belt cargo (roughly 900–1,000/min at one grid and 360–550/min at three, affected by cargo spacing), not a per-level table for all reaches. Direct machine-to-machine transfers likewise have no verified complete series. For those paths the planner conservatively uses 800/min divided by reach, multiplied by actual input pile height for belt pickup only. It does **not** blindly multiply arm speed by both load count and pile height. Level 6 models up to one fully stacked blue belt, 120 items/s. The **research levels and maximum pile heights** are discrete game data. The pre-ultimate **throughput bounds** are empirical planning estimates under full power and supply, not a tick-accurate simulation or in-game benchmark.

**Lab stacks.** Vertical Construction IDs 3701–3706 increase lab height by two per level: 3 without upgrades, then 5, 7, 9, 11, 13 and 15. Both Matrix Lab and Self-evolution Lab towers use one recipe/mode throughout. Only the base takes the external sorters. Ingredients flow up internally, products down; multiplying the number of labs does **not** multiply the base sorter or lane capacity. All floors contribute their machine count and power draw and count against the per-paste limit. In **research mode** (`--science`), both Matrix Lab and Self-evolution Lab run at identical 1× research speed (`60 × (1 + research_speed)` Hash/s per lab) and proliferation grants extra hashes rather than speedup; see [research-mode labs](science.md).

## Logistics and power values

- A spray coater at the peak planning load draws 90 kW per item in the cargo pile it sprays (360 kW for four-high cargo). An input belt from a station follows that station's stack setting; an output belt follows its machine-unload sorter. Height of the **canister supply belt** does not raise either cargo coater's power. Only a self-coater sprays canisters; its power reflects station stacking, actual depot extraction sorter tier, or a single-high external feed.
- Active machine/sorter power is in kW; belts and Tesla towers draw none. For charge-only plans the kW total includes rated Energy Exchanger draw; `--charge-power MW` caps only the grid surplus available for charging. For discharge or balanced backup the kW total reports auxiliary draw, separate from the gross transfer capacities in MW. Stations are counted at **60 kW standby**, not max charging power (60 MW PLS, 300 MW ILS). Drone trips, vessel charging, throughput variability, and insufficient power/supply are not simulated. See [blueprint format and placement](blueprint-format.md) for the configured station charge settings.
- A PLS has **4 storage types**, 5,000 units each before capacity research and 10,000 at maximum; an ILS has **5 types**, 10,000 each before research and 20,000 at maximum. Stations have 12 belt ports. The blueprint requests maximum storage for all products and inputs, including Proliferator Mk.I and Mk.II, except for two demand limits: 2,000 incoming Proliferator Mk.III and 500 incoming Space Warpers. The save's research limits actual storage. These buffer sizes do not raise modeled throughput.

## Sources and notices

- [DSP Workshop catalog, pinned revision `e0703fd`](https://github.com/dsp-workshop/catalog/tree/e0703fddc1086870fdd291a9dbfd048913204256/src/data): numeric item/model/recipe IDs, English names, gross input/output counts, recipe ticks (60 per second), machine speeds and power, and station capacities from the published 0.10.35.29659 catalog (MIT). Copyright (c) 2026 dsp-workshop.
- [FactorioLab DSP data and ID map, pinned revision `8975bb6`](https://github.com/factoriolab/factoriolab/tree/8975bb62485f292de50af39e84c5517ea3c1dbed/public/data/dsp): relationships between crafting technologies, unlocks, and matrix costs, plus a cross-check of deterministic recipe rates (MIT). Copyright (c) 2020-2026 Doug Broad. The two more recent technologies missing numeric IDs from this map (Holo Beacon and Dark Fog Lens) are available by name; no ID is guessed.
- The [DSP Wiki technology tree](https://dsp-wiki.com/Technologies), [Mass Construction](https://dsp-wiki.com/Mass_Construction_(Upgrade)), [PLS](https://dsp-wiki.com/Planetary_Logistics_Station), [ILS](https://dsp-wiki.com/Interstellar_Logistics_Station), [sorters](https://dsp-wiki.com/Sorter), [pile sorter](https://dsp-wiki.com/Pile_Sorter), and [proliferator](https://dsp-wiki.com/Proliferator) were consulted for names, facility limits, station behavior, and throughput figures. The base tier effects are cross-checked against FactorioLab; same-tier gross charges (13/28/75) against the [DSP proliferator guide](https://dspbp.com/en/tips/spray/). Native `productive` flags and auxiliary model/power figures come from the pinned Workshop catalog. Stacking levels and measurements were cross-checked against [Pile Sorter Upgrade](https://dsp-wiki.com/Pile_Sorter_Upgrade_(Upgrade)), [pile-sorter offload measurements](https://dsp-wiki.com/Pile_Sorter), [Mk.III history](https://dsp-wiki.com/Sorter_Mk.III), [belt/sorter behavior](https://dspbp.com/en/tips/belts/), [station output](https://dspbp.com/en/tips/stations/), [Vertical Construction](https://dsp-wiki.com/Vertical_Construction_(Upgrade)) and [lab operation](https://dspbp.com/en/tips/buildings/). Native numeric upgrade IDs come from the pinned FactorioLab map, which distinguishes current pile upgrades (3311–3316) from legacy Mk.III upgrades (3301–3306). No wiki text, images, game assets or other generators' code are bundled. The tech snapshots, graph solver, and normalization are this project's own.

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
