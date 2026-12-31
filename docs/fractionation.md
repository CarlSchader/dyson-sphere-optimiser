# Deuterium fractionation

`python -m dsp Deuterium` compares two routes in the default joint search, including when Deuterium is an intermediate. The Particle Collider (recipe **40**) converts two Hydrogen per Deuterium on a fixed cycle. The Fractionator (**115**) uses one fresh Hydrogen per Deuterium, but its output is random. The optimizer compares **expected steady-state** production. Pin the collider if a deterministic recipe is more important than saving Hydrogen.

```sh
# Compare unlocked routes with a fixed Hydrogen supply and no stations
python -m dsp Deuterium --station none --cap belt2 --supply Hydrogen=120 --optimize throughput

# Require fractionation, let the optimizer choose the circulation layout
python -m dsp Deuterium --recipe Deuterium=115 --station none --cap belt2 \
  --rate 288 --proliferator 3 --spray-target inputs --dense

# Ordinary sorters and bot depots, no ILS or Pile Sorter research needed
python -m dsp Deuterium --research mid --fractionator-loop individual \
  --station box --cap belt2 --optimize throughput --budget 500

# Share one ILS, including any auxiliary stations in the cap
python -m dsp Deuterium --fractionator-loop shared --station ils --max-stations 1 \
  --optimize throughput --proliferator 3 --warpers auto --dense

# Require the collider instead
python -m dsp Deuterium --recipe Deuterium=40 --rate 120
```

With all research, the 288/min example uses five Fractionators and one Mk.II feed. Each machine sees up to 2,880 Hydrogen passes/min, but the **whole stamp** needs only 288 fresh Hydrogen and 4.8 Proliferator Mk.III/min after filling. Connect the two labeled west belts and the north spray inlet. The one-ILS example uses five pairs of cargo ports, each serving 50 Fractionators. Its 36,000/min estimate assumes continuous supply, collection and power, including a separate bot requester for spray. It is **not** a guarantee that one station or distributor can dispatch enough cargo.

## Opposing rows with priority returns

```sh
python -m dsp Deuterium --recipe Deuterium=115 --rate 720 --optimize footprint \
  --research all --station box --cap belt2 --cap sorter2 --proliferator 3 \
  --spray-mode speed --spray-target inputs --spray-delivery box --compact
```

This selects **one bank of 13 Fractionators**, seven on one side and six on the other. The optimizer sizes both rows to demand, not multiples of a four-machine tile. The exported selection is 67 by 20 cells (70 by 23 repeat pitch), with 660 buildings and no sorters. The same command with `--fractionator-loop shared` uses 50 Fractionators, 100 Mk.II sorters and 1,493 buildings in a 309 by 14 selection. Both plan for 720/min, but the opposing bank has 748.8/min expected capacity before external supply or bot limits.

**Fresh supply.** Two Hydrogen requesters on splitters each feed a coater and an Automatic Piler. A flat splitter merges the two double-stacked streams so the third piler can consistently see consecutive pairs. The result climbs onto a single elevated belt. Keep **both** inputs stocked, especially while starting up. Each input has room for 720/min, but the steady-state bill at the planned rate is 720 Hydrogen and 12 Proliferator Mk.III/min **in total**. A station or depot arm already supplying two- or three-high stacks needs only the final piler. A four-high source can feed the raised belt directly.

**Circulation.** The elevated belt runs down one row, makes one U-turn and comes back along the other. Each machine has a parallel two-level splitter. Its lower input prioritizes the return from that machine's own piler; its lower output prioritizes the Fractionator intake. Only gaps need makeup. The two outside belts collect unstacked Deuterium and have independent capacities. An odd last machine cannot use spare capacity on the opposite collector.

`--fractionator-loop opposed` forces this layout, including in rows search. Splitter research (recipe 87) is required. Automatic Pilers (recipe 120) are independent of the sorter cap and Pile Sorter upgrades. Without them the design runs single-height without any stacking credit. A bank has at least one machine on each side. Building, supply or paste limits can still require multiple stamps.

## How the belts work

- `--fractionator-loop individual` closes each machine's side ports with a short return. A one-cell sorter adds fresh Hydrogen. Deuterium can merge directly into an unstacked collection belt or use collector arms to build piles.
- `--fractionator-loop shared` runs the side ports in series and returns the last discharge to the first machine. Each machine gets its **own** three-cell top-up sorter before its intake, so the estimate doesn't assume a diminishing stream stays full without replenishment. Two-cell arms move Deuterium onto a separate collector.
- Any explicit loop choice forces recipe 115. `auto` (default) compares all three layouts in joint search. `--search rows` uses the first available recipe, normally 40, and a single individual-loop line for 115 unless another loop is requested. `--use Fractionator` also pins 115. Requesting `Fractionator` as the **product** still manufactures the building (recipe 110).
- `--station none` exposes unstacked fresh feeds and product belts. An opposed bank with piling uses two of each; ordinary rows use one of each. `box` uses a requester and a supplier, comparing ordinary depot arms with researched splitters, or using Pile Sorters on depots. `pls` and `ils` can share up to five lines per station. Their stacking research applies to outgoing fresh cargo, not automatically to the loops or the returns. Use `--budget` rather than `--max-stations` without stations.

Supply power and prime any spray feed **before** opening the Hydrogen supply. Leave the fresh input connected: it fills the initially empty loops, then replaces only successful conversions. There is no manual seed or temporary startup belt. Keep Deuterium moving and leave space for fluctuations. A supply interruption or blocked outlet can slow every machine in a shared loop. Bot, drone and vessel trips, transient sorter gaps and startup inventory are not simulated.

## Reading the estimate

Each Hydrogen has a 1% conversion chance per pass, or 1.25%, 1.5% and 2% with Mk.I, II and III coating. Unconverted Hydrogen retains its coating. Only fresh, not already coated, Hydrogen uses input spray. The default `--spray-target both` also coats outgoing Deuterium; use `inputs` to omit this cost. Output coating by itself cannot boost the producer. Fractionators accept speedup, never extra products.

| Full circulation, per machine | Hydrogen passes/min | Expected Deuterium/min, plain | Expected Deuterium/min, Mk.III |
| --- | ---: | ---: | ---: |
| Mk.I, single | 360 | 3.6 | 7.2 |
| Mk.II, single | 720 | 7.2 | 14.4 |
| Mk.III, single | 1,800 | 18 | 36 |
| Mk.II, four high | 2,880 | 28.8 | 57.6 |
| Mk.III, four high | 7,200 | 72 | 144 |

The model credits ordinary sorters with single cargo only. A Pile Sorter can fill partially depleted stacks up to its [researched unload height](research.md). Four high starts at level 5, not at the base unlock. The search uses the fastest permitted belt throughout. Opposing banks can stack with physically installed Automatic Pilers even when Pile Sorters are excluded. Top-up and collector reach, fresh feed, product belt, depot transfer and spray delivery all limit the result separately. A native Deuterium port emits singles; only an actual Pile Sorter can give the collector a higher rating.

Active Fractionator draw starts at 720 kW up to 30 passes/s, then rises by 36 kW per additional pass/s before spray penalties. A full four-high Mk.III loop uses 3.96 MW per machine, or 9.9 MW with Mk.III speedup. Reports price full circulation, not idle draw. The search is bounded by the usual graph budget and placement limits. `--compact` and `--dense` try closer spacing without changing loop connectivity or installed capacity. Station and box rows support `--combine` when they fit; `--latitude` and station-fed `--pizza` retain physical socket and reach checks.

Technology **1134** unlocks recipe 115 and crafting recipe 110 from the `mid` preset onwards. Older exported research profiles may lack these entries or equipment 2314; re-import the save or explicitly `--unlock-tech 1134` if researched. In Python, `generate('Deuterium', fractionator_loop='shared', station='none', caps='belt2')` returns a `Module.fractionation` with pass rate, probability, stack heights, transport limits and machine power. Stage cycles count **successful conversions**, not trials. `plan.imports` is the net external bill, including any spray cans. The catalog duration for 115 is only an unstacked Mk.III reference, not a machine timer.

## Verification and references

`tests/test_fractionation.py` decodes exported records and traces each top-up, closed return and product outlet. `tests/test_fractionator_banks.py` also follows the elevated feed, the priority settings and each local piler on the decoded wire. The native Fractionator is item 2314, model 119, with empty parameters and no assigned recipe. At zero yaw, product port 0 faces north; Hydrogen enters port 2 from the west and leaves port 1 to the east. The belt endpoints carry the socket references. Checks are offline; verify the in-game paste preview on clear ground.

- [Fractionator mechanics](https://dsp-wiki.com/Fractionator) and [BWIKI rates, stacking and power](https://wiki.biligame.com/dsp/分馏塔)
- [Automatic Piler operation and feeding](https://dsp-wiki.com/Automatic_Piler) and [Pile Sorter upgrades](https://dsp-wiki.com/Pile_Sorter_Upgrade_%28Upgrade%29)
- Community designs: [four-high reference tile](https://www.dysonsphereblueprints.com/blueprints/efficient-deuterium-fractionation-tile-constant-7200-fracrate-per-minute-x4-per-tile-with-4-piled-stacks-of-hydrogen-input), [individual loops](https://www.dysonsphereblueprints.com/blueprints/factory-efficient-deuterium-fractionator-loop-tile-produces-7200-deuterium-per-minute-as-single-stacked-belt), [shared Pile Sorter loops](https://www.dysonsphereblueprints.com/blueprints/factory-efficient-deuterium-fractionator-tile-constant-7200-fracrate-per-minute-pile-sorters-edition)
