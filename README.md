# Dyson Sphere Program Blueprint Optimiser

Generate vanilla Dyson Sphere Program factory and research-mode science blueprints for a target rate, station cap, building budget, latitude, or repeatable pizza slice. Runs on Python 3.11+ with zero runtime dependencies.

## Quick start

```sh
python -m dsp 'Circuit Board' --rate 120
```

Blueprints (`BLUEPRINT:...`) go to stdout, one per distinct module in supplier-first order; the build list, material flows, and placement notes go to stderr. Redirect or pipe stdout directly:

```sh
# Save blueprint and report separately
python -m dsp 'Circuit Board' --rate 120 > circuit.txt 2> report.txt

# Include upstream smelters (25 buildings, direct smelter-to-assembler transfer)
python -m dsp 'Circuit Board' --rate 120 --inputs raw

# Pack independent rows into a single paste
python -m dsp 'Circuit Board' --rate 120 --inputs raw --search rows --combine
```

To use the `dsp-opt` command outside the repository, install in a virtual environment with `python -m pip install .`.

## Examples

### Station throughput and compaction

Adding `--max-stations` lets joint search pack parallel production lines onto a station's twelve ports. `--compact` folds winning arrays toward a square; `--dense` minimizes empty ground area without changing throughput.

```sh
# 14,850 Processors/min on one ILS, folded to 127 x 77
python -m dsp Processor --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --proliferator 3 --warpers auto --compact

# 21,600 Universe Matrices/min across two stations (three shared six-feed banks)
python -m dsp 'Universe Matrix' --optimize throughput --station ils --max-stations 2 \
  --research all-no-fog-machines --proliferator 3 --warpers auto --dense
```

Representative single-paste outputs with `--optimize throughput --station ils --research all-no-fog-machines --proliferator 3 --warpers auto`:

| Target | Flags | Rate | Tight size | Buildings |
| --- | --- | --- | --- | ---: |
| Processor | `--max-stations 1 --compact` | 14,850/min | 127 × 77 | 4,755 |
| Casimir Crystal | `--max-stations 1 --compact` | 2,250/min | 63 × 63 | 2,432 |
| Antimatter | `--max-stations 1 --compact` | 10,560/min (+ H₂) | 93 × 104 | 3,649 |
| Electromagnetic Matrix | `--max-stations 1 --dense` | 28,800/min | 76 × 37 | 1,914 |
| Universe Matrix | `--max-stations 2 --dense` | 21,600/min | 432 × 44 | 14,705 |
| White research (`--science`) | `--max-stations 1 --dense` | 86,400/min (97.2M Hash/min) | 179 × 74 | 7,347 |

### Research-mode science

`--science` configures labs in research mode (white Universe Matrix by default, or 1–5 colored matrices via `--matrix`). Both Matrix Labs and Self-evolution Labs run at 1× research speed, and proliferation applies the extra-hash bonus without changing matrix consumption per lab.

```sh
# 86,400 white matrices/min on one ILS (12 arms, 5,400 labs, 97.2M eff. Hash/min)
python -m dsp --science --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --proliferator 3 --warpers auto --dense

# All five colored matrices on one ILS (14,400/min each, 16.2M eff. Hash/min, no loose belts)
python -m dsp --science --matrix blue,red,yellow,purple,green \
  --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --proliferator 3 --warpers auto --dense
```

### Planet latitude and pizza slices

Target a signed cursor latitude (`--latitude`, north positive) or plan one repeatable multi-area hemisphere wedge (`--pizza`, default 20 slices per hemisphere covering 18° from the equator to 64.8°).

```sh
# Inspect standard-planet latitude bands
python -m dsp --list bands

# Single stamp fitted at row +167 (60.12° N, 100 segments) -> 3,712.5 Processors/min
python -m dsp Processor --optimize throughput --max-stations 1 \
  --research all-no-fog-machines --proliferator 3 --warpers auto --latitude 60

# One 1/20th northern wedge -> 56,520 Boards/min per slice (1,130,400/min per hemisphere)
python -m dsp 'Circuit Board' --pizza --optimize throughput > north.txt

# Generate the southern hemisphere separately rather than rotating the northern paste
python -m dsp 'Circuit Board' --pizza --hemisphere south --optimize throughput > south.txt
```

### Research profiles and seeded refinery loops

Default `--research all` unlocks everything, including Dark Fog machines and maximum upgrades; `all-no-fog-machines` excludes only the three Dark Fog production facilities. Save profiles with `--export-research` and reload them with `--research-file`.

```sh
# Export a mid-game profile with ILS unlocked and Vertical Construction L1
python -m dsp --research mid --unlock-tech 1605 --vertical-construction 1 --export-research > save.json
python -m dsp 'Electromagnetic Matrix' --rate 140 --research-file save.json --format report

# Pin a seeded refinery loop (X-ray Cracking 58 or Reformed Refinement 121) -> 4,440 net Hydrogen/min
python -m dsp Hydrogen --recipe Hydrogen=58 --optimize throughput \
  --station ils --max-stations 1 --research all-no-fog-machines --dense
```

## CLI options

Run `python -m dsp --help` for the complete flag reference, or `--list items|recipes|equipment|techs|bands` to inspect the catalog.

| Flag | Purpose |
| --- | --- |
| `--rate N` | Target items/min (default `60`; accepts fractions; omit with `--optimize throughput`). |
| `--optimize MODE` | `buildings` (default), `footprint`, `power`, or `throughput`. |
| `--inputs LEVEL` | `direct` (default), integer depth `N`, or `raw`. |
| `--import ITEM`, `--supply ITEM=RATE` | Stop expansion at an item, optionally capping its net input rate (repeatable). |
| `--recipe ITEM=ID` | Pin a recipe ID, including rare recipes or seeded loops (`58`, `121`). |
| `--budget N`, `--max-stations N` | Cap total buildings or total ILS/PLS across all repeats and auxiliaries. |
| `--station MODE`, `--warpers MODE` | Station (`auto`, `ils`, `pls`, `none`) and ILS warper feed (`none`, `auto`, `ils`, `belt`, `box`). |
| `--proliferator 0..3` | Coat inputs/outputs (`--spray-target`, `--spray-mode`, `--spray-delivery`, `--self-spray`). |
| `--search MODE`, `--compact` / `--dense` | `joint` (default) or `rows`; optional second-pass array folding. |
| `--latitude DEG` | Fit and export stamps centered at a signed cursor latitude. |
| `--pizza`, `--slices N`, `--hemisphere SIDE` | Plan one repeatable wedge (`2`, `4`, `5`, `10`, `20`, `40` per `north`/`south` hemisphere). |
| `--science`, `--matrix LIST` | Research-mode labs (`--research-speed N`, `--hashes-per-matrix N`). |
| `--research PRESET`, `--research-file PATH` | Presets (`early`, `mid`, `late`, `all-no-fog-machines`, `all`), overrides, and JSON profiles. |
| `--combine`, `--format MODE` | Pack rows into one paste; choose `both` (default), `blueprints`, or `report`. |

## Python API

```python
from dsp import RESEARCH, generate, generate_science

research = RESEARCH["mid"].with_technologies(1605)
factory = generate("Circuit Board", 120, research=research, inputs="raw", optimize="power")
print(factory.rate, factory.buildings, factory.power_kw)
print(factory.combined_blueprint())

stamped = generate("Circuit Board", 120, latitude=-40)
print(stamped.latitude.row, stamped.latitude.segments, stamped.modules[0].blueprint)

wedge = generate("Circuit Board", optimize="throughput", pizza=True, slices=20, hemisphere="north")
print(wedge.rate, wedge.hemisphere_rate, wedge.planet_rate, len(wedge.placements))
print(wedge.combined_blueprint())

sci = generate_science(optimize="throughput", station="ils", max_stations=1,
                       research="all-no-fog-machines", proliferator=3, warpers="auto", compact="dense")
print(sci.rate, sci.science.hash_rate, sci.station_flow.delivered)
```

Invalid or infeasible requests raise `ValueError`.

## Documentation

- [Parallel production lines](docs/arrays.md) and [folding station arrays](docs/compact.md)
- [Universe Matrix six-feed arrays](docs/universe.md) and [research-mode labs](docs/science.md)
- [Planetary latitude bands](docs/latitude.md) and [repeatable pizza slices](docs/pizza.md)
- [Station-capped allocation](docs/station-allocation.md) and [Space Warper delivery](docs/warpers.md)
- [Seeded refinery loops](docs/refinery.md), [spatial modules](docs/spatial.md), and [shared direct-transfer groups](docs/shared.md)
- [Research presets and data sources](docs/research.md), [JSON research profiles](docs/profiles.md), and [blueprint format & notices](docs/blueprint-format.md)

## Notes

- Targets vanilla Dyson Sphere Program `0.10.35.29659`. Offline validation and blueprint decoding are not live in-game paste tests.
- Connect each module to power, supply requested inputs and proliferator/warper providers, drain surplus co-products, and keep drones/vessels/bots in inventory for station auto-replenishment.
- Reported kW covers active equipment plus station/distributor standby; variable charging draw (300 MW ILS / 60 MW PLS / 9 MW distributor caps) and vessel travel times are not simulated.
- Search is bounded (not a proof of global optimality); see [TODOS.md](TODOS.md) for open scope.
- Run the test suite with `python -m unittest`.

## License

MIT — see [LICENSE](LICENSE).
