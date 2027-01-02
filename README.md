# Dyson Sphere Program Blueprint Optimiser

[Dyson Sphere Program](https://store.steampowered.com/app/1366540/Dyson_Sphere_Program/) is a factory-building game where players build automated production lines across planets and share layouts as copy-pasteable blueprint strings.

Tell this tool what item you want to make and how fast (or what limits you want to fit inside), and it generates a ready-to-import `BLUEPRINT:...` string along with a shopping list and material rates. Runs on Python 3.11+ with no external dependencies.

## Quick start

Clone the repository and run it directly:

```sh
python -m dsp 'Circuit Board' --rate 120
```

- **stdout** prints one `BLUEPRINT:...` line per distinct module. Paste each line as many times as the report specifies. Use `--combine` to include all copies in a single blueprint when they fit.
- **stderr** prints the shopping list, input/output rates per minute, power draw, and placement notes. For manufacturing rows and arrays, the report also identifies [bottlenecks and proliferation savings](docs/research.md#reading-the-capacity-report).

Because the blueprint and summary use separate streams, you can save or copy the blueprint cleanly:

```sh
# Save the blueprint and summary to separate files
python -m dsp 'Circuit Board' --rate 120 > circuit.txt 2> report.txt

# Build from raw ores instead of importing ingots (25 buildings)
python -m dsp 'Circuit Board' --rate 120 --inputs raw

# Place a dense solar farm in one paste, anchored on the North Pole
python -m dsp --solar --polar --hemisphere north --optimize footprint --dense

# One PLS for the two ores, spray and boards; move coated ingots by belt
python -m dsp 'Circuit Board' --inputs raw --rate 120 --station pls --max-stations 1 \
  --proliferator 3 --intermediates belt

# Request external ingredients by bot, belt intermediates and supply finished products
python -m dsp Processor --rate 120 --station box --inputs raw --proliferator 3 --combine

# One ore requester and one input coater for both rows of Arc Smelters
python -m dsp 'Iron Ingot' --rate 360 --station box --optimize footprint --dense \
  --proliferator 3 --cap belt1 --cap sorter1 --cap 'Arc Smelter'

# 29 Arc Smelters in two rows sharing a single Mk.II Steel belt
python -m dsp Steel --rate 720 --station box --optimize footprint --dense \
  --proliferator 3 --cap belt2 --cap sorter2 --cap 'Arc Smelter'

# Use your game's research directly (read-only, no mod required)
python -m dsp Processor --save mysave.dsv --rate 600

# Or approximate your progress with a preset
python -m dsp 'Circuit Board' --rate 120 --research early
python -m dsp Processor --rate 60 --research mid

# Pack a multi-module factory into a single paste
python -m dsp 'Circuit Board' --rate 120 --inputs raw --search rows --combine
```

To install the `dsp-opt` command in a virtual environment so you can run it from anywhere:

```sh
python -m pip install .
dsp-opt 'Circuit Board' --rate 120
```

## Maximizing output and compact layouts

Give `--optimize throughput` a station or building limit (`--max-stations` or `--budget`) to pack as much production as possible into one logistics station instead of targeting a fixed rate. Add `--compact` to fold long lines toward a square, or `--dense` to minimize unused ground space without losing output.

```sh
# 14,850 Processors/min from one Interstellar Logistics Station, folded to 127 x 77
python -m dsp Processor --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --proliferator 3 --warpers auto --compact

# 21,600 Universe Matrices/min across two stations with speedup
python -m dsp 'Universe Matrix' --optimize throughput --station ils --max-stations 2 \
  --research all-no-fog-machines --proliferator 3 --spray-mode speed --warpers auto --dense
```

Example single-paste outputs with `--optimize throughput --station ils --research all-no-fog-machines --proliferator 3 --warpers auto`:

| Item | Layout flags | Output | Size (cells) | Buildings |
| --- | --- | --- | --- | ---: |
| Processor | `--max-stations 1 --compact` | 14,850/min | 127 × 77 | 4,754 |
| Casimir Crystal | `--max-stations 1 --compact` | 2,250/min | 63 × 63 | 2,432 |
| Antimatter | `--max-stations 1 --compact` | 10,560/min (+ Hydrogen) | 93 × 104 | 3,648 |
| Electromagnetic Matrix | `--max-stations 1 --dense --spray-mode speed` | 28,800/min | 76 × 37 | 1,913 |
| Universe Matrix | `--max-stations 2 --dense --spray-mode speed` | 21,600/min | 432 × 44 | 14,705 |

## Other modes

- **Planet placement** ([latitude guide](docs/latitude.md), [pizza guide](docs/pizza.md)): use `--latitude` to build away from the equator where the planet's grid narrows, or `--pizza` to build a wedge-shaped blueprint you can tile around a hemisphere (20 slices per hemisphere by default).

  ```sh
  # Fit a factory at 60° N (3,975 Processors/min)
  python -m dsp Processor --optimize throughput --max-stations 1 \
    --research all-no-fog-machines --proliferator 3 --warpers auto --latitude 60

  # One 1/20th northern wedge (56,520 Circuit Boards/min per slice; 1,130,400/min per hemisphere)
  python -m dsp 'Circuit Board' --pizza --optimize throughput > north.txt
  ```

- **Research labs** ([science guide](docs/science.md)): use `--science` for Matrix Labs in research mode (consuming matrices to research technologies instead of crafting items), defaulting to white Universe Matrices or any combination of colored matrices via `--matrix`.

  ```sh
  # 86,400 white matrices/min on one ILS (97.2M hashes/min with Mk.III proliferator)
  python -m dsp --science --optimize throughput --station ils --max-stations 1 \
    --research all-no-fog-machines --proliferator 3 --warpers auto --dense

  # All five colored matrices on one ILS (14,400/min each)
  python -m dsp --science --matrix blue,red,yellow,purple,green --optimize throughput \
    --station ils --max-stations 1 --research all-no-fog-machines --proliferator 3 --warpers auto --dense
  ```

- **Solar Sail ejectors** ([ejector guide](docs/sail.md)): `--sail` places operating EM-Rail Ejectors with station-fed sails. Choose an existing swarm orbit (`--orbit 1..20`, default 1) or `--orbit auto`. Rates assume a clear firing window; actual throughput depends on orbital visibility.

  ```sh
  # 15 ejectors targeting orbit 3, 600 nominal launches/min
  python -m dsp --sail --rate 600 --orbit 3 --proliferator 3 --warpers auto

  # North polar rings with Auto Orbit, one paste
  python -m dsp --sail --polar --orbit auto --optimize throughput --proliferator 3
  ```

- **Solar power** ([solar guide](docs/solar.md)): `--solar` places operating Solar Panels, not assemblers. Build an equatorial belt, a signed latitude band or a polar cap all the way to 90°. Supply the planet's solar energy percentage and axial tilt to estimate seasonal output. The default dense polar footprint fits 1,727 panels on a standard planet at full research.

  ```sh
  # Spread 150 panels for the best sampled minimum on a tilted planet
  python -m dsp --solar --polar --hemisphere south --panels 150 --dense \
    --solar-efficiency 110 --axial-tilt 23.5 --optimize continuous

  # One full equatorial belt, or fill a strip spanning several latitudes
  python -m dsp --solar --equator --dense
  python -m dsp --solar --latitude-band -5 5 --budget 800 --optimize power
  ```

- **Critical Photons & polar caps** ([photons guide](docs/photons.md)): request `Critical Photon` to place Ray Receivers in Photon Generation mode (optional `--lenses auto|graviton|none|dark-fog`, 0 kW grid draw). Add `--polar` (`--hemisphere north|south`) for concentric polar-ring blueprints across Bands 4–7.

  ```sh
  # 12,960 Critical Photons/min on one ILS (540 Ray Receivers, Graviton Lenses + Mk.III)
  python -m dsp 'Critical Photon' --optimize throughput --station ils --max-stations 1 \
    --research all-no-fog-machines --proliferator 3 --warpers auto --dense

  # 4-ring North Pole cap (2,928 Critical Photons/min, 122 receivers across Bands 4-7)
  python -m dsp 'Critical Photon' --polar --optimize throughput \
    --research all-no-fog-machines --proliferator 3 --warpers auto
  ```

- **Energy Exchangers** ([charging and discharge guide](docs/charging.md)): `Accumulator (full)` places chargers. Orbital Collector chains include charging automatically when expanding beyond direct ingredients. `--discharge-power` sizes a bank of dischargers in MW. Add `--balanced` for backup power: paired chargers absorb surplus so the net drain on imported cells tracks the grid deficit.

  ```sh
  python -m dsp 'Accumulator (full)' --station box --rate 60 --proliferator 3 --dense
  python -m dsp 'Accumulator (full)' --optimize throughput --charge-power 270 --station pls
  python -m dsp --discharge-power 270 --station box --proliferator 3 --dense --combine
  python -m dsp --balanced --discharge-power 540 --precoated-cells 3 \
    --station ils --max-stations 1 --warpers auto --optimize footprint --dense --combine
  ```

- **Deuterium** ([fractionation guide](docs/fractionation.md)): joint search compares the collider (recipe 40) with individual, shared and opposing Hydrogen loops (115). Fractionation uses one fresh Hydrogen per Deuterium, but output is an **expected average**. With Mk.II belts and sorters capped, Automatic Pilers can still fill four-high loops:

  ```sh
  python -m dsp Deuterium --recipe Deuterium=115 --station box --cap belt2 --cap sorter2 \
    --rate 720 --optimize footprint --proliferator 3 --spray-target inputs --compact
  ```

- **Refinery feedback loops** ([refinery guide](docs/refinery.md)): pin X-ray Cracking (`58`) or Reformed Refinement (`121`) to build self-recycling refinery loops that export net overflow after a one-time startup seed.

  ```sh
  python -m dsp Hydrogen --recipe Hydrogen=58 --optimize throughput \
    --station ils --max-stations 1 --research all-no-fog-machines --dense
  ```

## Common flags

Run `python -m dsp --help` for all options, or `--list items|recipes|equipment|techs|bands` to browse game names and IDs.

| Flag | What it does |
| --- | --- |
| `--rate N` | Target output per minute (default `60`; fractions like `75/2` work; omit for throughput mode). |
| `--optimize MODE` | Minimize `buildings` (default), `footprint`, or `power`, or maximize `throughput`. |
| `--inputs LEVEL` | `direct` (final step only, default), a number of steps `N`, or `raw` (down to ores/oil). |
| `--import ITEM`, `--supply ITEM=RATE` | Import an item instead of crafting it, optionally with a per-minute cap. |
| `--recipe ITEM=ID` | Force a specific recipe ID (rare recipes, alternate routes, or refinery loops). |
| `--fractionator-loop MODE` | `opposed`, `individual` or `shared` forces that [Hydrogen loop](docs/fractionation.md); `auto` leaves the route open. |
| `--max-stations N`, `--budget N` | Limit total logistics stations or total buildings across the whole factory. |
| `--exchanger MODE` | Place `charge`, `discharge` or `balanced` Energy Exchangers. `--discharge` and `--balanced` are shortcuts. |
| `--charge-power MW` | Limit the grid surplus available to [charge Accumulators](docs/charging.md), including in upstream stages. |
| `--discharge-power MW` | Size discharge or balanced backup by gross power instead of `--rate` (cells/min). A ceiling with `--optimize throughput`. |
| `--precoated-cells 1..3` | Assume every incoming full Accumulator is already coated at that tier, instead of using `--proliferator` locally. |
| `--station MODE` | Production logistics: `auto` (ILS, PLS or exposed belts), `ils`, `pls`, [`box`](docs/blueprint-format.md#box-logistics), or `none` (exposed belts). |
| `--intermediates MODE`, `--intermediaries MODE` | [Transport between recipes](docs/intermediates.md): prefer local links (`auto`), require `belt` or `box`, or use the original layouts (`native`). `--station` still controls external cargo. |
| `--no-icarus` | Disable two-way Icarus delivery on all boxes, including spray and warper boxes. Box-to-box logistics stay enabled. |
| `--warpers MODE` | ILS Space Warper supply (`none`, `auto`, `ils`, `belt`, `box`). |
| `--proliferator 0..3` | Spray belts with Proliferator Mk.I–III (`--spray-target`, `--spray-delivery`, `--self-spray`). |
| `--spray-mode MODE` | Use extra products wherever supported and speedup otherwise (`prefer-extra`, default). `auto` compares both; `extra` or `speed` forces one. |
| `--compact`, `--dense` | Tighten arrays and [combined box factories](docs/compact.md#combined-box-factories). Favor a square with `--compact` or less unused area with `--dense`. |
| `--latitude DEG`, `--pizza`, `--polar` | Build for a specific latitude, a repeatable wedge (`--slices`), or polar receiver, ejector or solar rings (`--hemisphere`). |
| `--solar` | Place [Solar Panels](docs/solar.md). Choose `--equator`, `--latitude`, `--latitude-band SOUTH NORTH` or `--polar`. Set `--panels N` for an exact count. |
| `--solar-efficiency PERCENT`, `--axial-tilt DEG`, `--day-length SECONDS` | Model the planet for `--solar`. Optimize `footprint`, `power` (mean), `continuous` (sampled minimum) or `density` (mean per area). |
| `--sail`, `--orbit ID` | Launch Solar Sails instead of manufacturing them. Target a swarm orbit (1–20) or use `auto`. |
| `--science`, `--matrix LIST` | Generate research-mode labs (`--research-speed`, `--hashes-per-matrix`). |
| `--lenses MODE` | Ray Receiver lens mode for `Critical Photon` (`auto`, `graviton`, `none`, `dark-fog`). |
| `--save PATH` | Read research from a [vanilla DSP save](docs/profiles.md#from-a-game-save). Use `python -m dsp --save mysave.dsv --export-research > research.json` to save just the research. |
| `--research PRESET`, `--research-file PATH` | Start from a preset or a JSON profile and optionally adjust unlocks with `--unlock-tech` and `--lock-tech`. |
| `--combine`, `--format MODE` | Pack modules into one blueprint; print `both` (default), `blueprints`, or `report`. |

## Python API

```python
from dsp import RESEARCH, generate

research = RESEARCH["mid"].with_technologies(1605)
factory = generate("Circuit Board", 120, research=research, inputs="raw", optimize="power")
print(factory.rate, factory.buildings, factory.power_kw)
print(factory.combined_blueprint())
```

`generate(...)` accepts the same options as the CLI (`optimize`, `intermediates`, `max_stations`, `proliferator`, `warpers`, `compact`, `latitude`, `pizza`, etc.). For battery backup, use `dsp.generate_discharge(discharge_power=540, balanced=True)`. For deployed solar power, use `dsp.generate_solar(polar=True, dense=True)`. For research-mode labs, use `dsp.generate_science(...)`; for EM-Rail Ejector sites, use `dsp.generate_sail(600, orbit=3)`. Invalid or impossible requests raise `ValueError`.

## Documentation

- [Parallel station arrays](docs/arrays.md) · [Paired box-fed smelters](docs/arrays.md#paired-box-fed-smelters) · [Folding arrays (`--compact` / `--dense`)](docs/compact.md)
- [Universe Matrix arrays](docs/universe.md) · [Research-mode labs (`--science`)](docs/science.md) · [Critical Photons (`--polar`)](docs/photons.md)
- [Solar power](docs/solar.md) · [Solar Sail ejector arrays](docs/sail.md) · [Planet latitude bands](docs/latitude.md) · [Repeatable pizza slices](docs/pizza.md)
- [Station-capped optimization](docs/station-allocation.md) · [Space Warper delivery](docs/warpers.md)
- [Seeded refinery loops](docs/refinery.md) · [Routed layouts](docs/spatial.md) · [Direct-transfer modules](docs/shared.md)
- [Research presets & data](docs/research.md) · [Game saves & JSON research profiles](docs/profiles.md) · [Blueprint format & notices](docs/blueprint-format.md)

## Good to know

- Targets vanilla Dyson Sphere Program `0.10.35.29659`. Blueprints are checked with offline decoders and geometry checks, not pasted in a live game — check the in-game ghost on flat ground before building.
- Connect each module to power, supply requested inputs and any proliferator/warper providers, clear surplus byproducts, and keep drones, vessels, and bots in your inventory for auto-replenishment.
- Box logistics require matching suppliers and requesters in bot range on the same planet. With Mk.I–III sorters the optimizer compares [sorter and splitter box connections](docs/blueprint-format.md#box-transfers) when unlocked. Pile Sorter rows keep sorter connections. Rates exclude bot travel time.
- Power totals include running machines and station standby, not variable station charging or drone/vessel shipping times.
- The search is fast and bounded, not a mathematical proof of global optimality (see [TODOS.md](TODOS.md)).
- Run the test suite with `python -m unittest`.

## License

MIT — see [LICENSE](LICENSE).
