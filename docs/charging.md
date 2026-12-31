# Charging Accumulators

Request **`Accumulator (full)`** (item 2207) to place operating Energy Exchangers in **Charge** mode. `Accumulator` (2206, recipe 76) and `Energy Exchanger` (2209, recipe 77) still manufacture the buildings themselves. No generators are included: connect the chargers to a grid with spare generation, supply empty cells and remove the full ones.

```sh
# Request empties by bot and supply 60 full cells/min, without an ILS
python -m dsp 'Accumulator (full)' --rate 60 --station box \
  --cap belt2 --cap sorter2 --proliferator 3 --dense

# Maximize charging with 270 MW left over after all other loads
python -m dsp 'Accumulator (full)' --optimize throughput --charge-power 270 \
  --station pls --max-stations 1 --proliferator 3

# Build empty cells locally from their three ingredients, then charge them
python -m dsp 'Accumulator (full)' --inputs 2 --rate 12 --station pls --combine

# Include charging in an Orbital Collector factory, starting with raw inputs
python -m dsp 'Orbital Collector' --inputs raw --rate 1 --station ils

# Or keep using an existing source of full cells
python -m dsp 'Orbital Collector' --inputs raw --import 'Accumulator (full)' --rate 1
```

The first example uses five chargers, 60 empty cells and one Proliferator Mk.III per minute. It needs **540 MW of grid surplus** for charging in addition to the other equipment. The second example can charge **30 cells/min**. The game can run a charger at partial power, so the last machine need not be fully utilized.

## Power and spray

Each completed cell stores **540 MJ**. Every sustained full cell/min requires **9 MW** of surplus grid generation, regardless of spray level. The game gives other loads priority. A grid at 100% satisfaction may have no surplus left for charging.

| Empty cell coating | Peak per exchanger | Full cells/min at peak |
| --- | ---: | ---: |
| None | 54 MW | 6 |
| Mk.I | 67.5 MW | 7.5 |
| Mk.II | 81 MW | 9 |
| Mk.III | 108 MW | 12 |

`--charge-power MW` caps the **average** power available to the charging stage across all stamps. It does not constrain total installed power, configure the grid, or reserve power for the rest of the factory. Omit it to assume enough surplus. It can be combined with `--supply`, `--budget` and `--max-stations`. The report distinguishes the required surplus at the planned rate from the installed peak included in the factory's kW total. For example, one unsprayed exchanger can charge three cells/min with 27 MW available, despite being rated at 54 MW.

The charge operation accepts speedup, not extra products. It preserves coating from the empty cell, including coating applied by an upstream assembler. `--spray-target both` therefore needs only one coating per previously uncoated cell; it does not repaint the return. `outputs` on an uncoated input paints the full cell for the next consumer without increasing charging speed. `--spray-recipe 0` restricts coating to this operation in a manufacturing chain. Zero is a planner key, **not** a native crafting recipe or technology ID.

## Inputs, logistics and unlocks

- Default `direct` depth imports empty Accumulators. `--inputs 2` adds their assembly line and `--inputs raw` expands the entire chain. Orbital Collector recipe 111 needs 20 full cells per collector: at `direct` depth those are imported; at depth 2 the plan charges imported empties; at greater depth it can manufacture them. One collector/min needs 180 MW for charging alone. `--import` or `--supply` for the full cells bypasses charging.
- Interstellar Power Transmission (technology 1512, recipe 77) unlocks the Energy Exchanger in `late` and later presets. Crafting empties also requires Energy Storage (1511). Exact profiles must include the charger in `machines` and its unlock in `recipes`. If an older profile predates support, re-import the save or use `--unlock-tech 1512` if researched.
- `none` exposes the cargo belts, `box` requests empty cells and supplies full ones by bot, and `pls`/`ils` can share multiple lines on a hub with a station limit or pizza placement. Station stacking affects the empty feed. Individual sorters move empties between belts, never directly into the building. Each exchanger feeds the full-cell collector through a belt junction, rated conservatively at one high. The exchanger is a power node. Leave room for the upper housing and check the in-game paste preview.
- Python: `generate('Accumulator (full)', optimize='throughput', charge_power=270, station='box')`. `result.charging_mw` reports the planned surplus requirement. `result.power_kw` includes the rated transfer power of all installed exchangers. Both are totals across all copies.

## Native records and verification

Chargers use item 2209, model 45, parameters `(1,)`, and no recipe or filter. At zero yaw the empty-cell inlet is south (port 2) and the full-cell outlet north (port 0). The two belt fittings at each socket are approximately 2.266 and 3.140 grid cells from the center. `tests/test_charging.py` independently decodes stamps, follows the connections and checks the material, power and spray balances. Validation is offline, not an in-game simulation.

References: [Rise of the Dark Fog patch notes](https://store.steampowered.com/news/app/1366540/view/3887233545927082161), [Energy Exchanger](https://dsp-wiki.com/Energy_Exchanger), [proliferation rules](https://dsp-wiki.com/Spray_Coater#Proliferator_Bonuses), [charging mechanics](https://wiki.biligame.com/dsp/能量枢纽), and a [native charging example](https://www.dysonsphereblueprints.com/blueprints/factory-accumulator-charging-station).
