# Energy Exchangers: charging, discharge and balanced backup

| Mode | Input | Output | When to use it |
| --- | --- | --- | --- |
| `--exchanger charge` | Empty Accumulators | Full Accumulators | Store surplus generation and ship charged cells. |
| `--discharge` | Full Accumulators | Empty Accumulators | Give imported energy priority over ordinary generators. |
| `--balanced` | Full Accumulators | Overflow empties | Cover a shortfall without continually displacing local generation. |

`--exchanger discharge` and `--exchanger balanced` are equivalent to the shortcuts. Omit the positional product in these modes. Without these flags, `Accumulator` (2206, recipe 76) and `Energy Exchanger` (2209, recipe 77) still manufacture the buildings themselves. `Accumulator (full)` (2207) still places operating chargers.

## Discharge and balanced backup

```sh
# 270 MW design load: import 30 full cells/min and return 30 empties/min
python -m dsp --discharge-power 270 --station box --cap belt1 --cap sorter1 \
  --proliferator 3 --dense --combine

# 540 MW of backup, with full cells already sprayed on the charging planet
python -m dsp --balanced --discharge-power 540 --precoated-cells 3 \
  --station ils --max-stations 1 --warpers auto --optimize footprint --dense --combine

# Size by cell throughput instead, with labeled, exposed input/output belts
python -m dsp --exchanger balanced --station none --rate 30 --proliferator 3 --dense

# Maximize discharge subject to the actual supply of imported full cells
python -m dsp --discharge --optimize throughput --station pls --max-stations 1 \
  --supply 'Accumulator (full)=30'
```

`--discharge-power MW` implies `--discharge` unless you choose `--balanced`. It sets the **gross transfer target**, before sorters, coaters and logistics. Use it **instead of** `--rate` (cells/min, default 60). A target sizes equipment, not an in-game throttle. The first example installs three Mk.III-boosted dischargers with 324 MW peak capacity; supplying 30 full cells/min sustains 270 MW. With `--optimize throughput`, the specified MW is a ceiling, and tighter supply, station or building limits can yield less. `--charge-power` applies to charging-only operations and is not a backup setting.

**Balanced is not idle standby.** Put the two banks on the **same grid**. Dischargers can run before other generation. Matched chargers take the surplus back, so both banks can be running even at zero deficit. At a 180 MW shortfall an ideal balanced bank with at least 180 MW available consumes 20 net full cells/min after priming. At zero shortfall the cells can recirculate locally. This does not create energy or provide extra storage for a net surplus. Placed Accumulators, shield loads, startup, buffering, supply interruptions and other grid dynamics can affect realized flows.

Each line has two real priority splitters, requiring Splitter research (recipe 87). Empty cells go to the chargers first; only overflow leaves. Recharged full cells take precedence over fresh imports on the discharger feed. The inner belts are sized for gross circulation, not only the expected shortfall. The report's imports, spray use and empty-cell returns are for the design load without local recharge. The kW total covers auxiliary draw and station/distributor standby; the MW figures report exchanger transfer separately.

**Startup:** supply enough full cells to fill the belts and machine buffers, provide startup power for sorters and logistics or load a discharger manually, and keep the overflow outlet clear. For ILS/PLS and boxes, the site demands full cells and supplies empties. Make sure the sending grid has a return route for the empties. For `--station none`, connect the labeled belts. Additional copies need their own supply and return paths. Discharge plans do not expand `--inputs`: recharging imported stock is not a source of energy for that same grid.

**Coating:** `--proliferator 3` sprays incoming full cells locally. With `--spray-target both`, the returned empties retain their coating without a second spray. Output-only coating affects the exported empties, not the local loop's speed. Use `--precoated-cells 1`, `2` or `3` **instead** if every incoming full cell already has the specified coating. This omits the coater and spray supply. Mixed or insufficiently coated stock can reduce transfer speed. Keep cells as cargo: placing one as a building removes its marks.

```python
from dsp import generate_discharge

backup = generate_discharge(discharge_power=540, balanced=True, precoated_cells=3,
                            station='ils', max_stations=1, warpers='auto', compact='dense')
print(backup.exchanger_mode, backup.discharge_mw, backup.discharge_capacity_mw)
print(backup.combined_blueprint())
```

`generate('Accumulator', exchanger='balanced', discharge_power=540)` is also supported. `result.rate` is the full-load cell rate; `result.discharge_mw` is the planned gross power and `result.discharge_capacity_mw` is the installed discharge ceiling after belt and sorter limits. `result.charging_mw` stays zero for backup: it does not require extra external generation for the internal recycle.

## Charging

Connect chargers to a grid with spare generation, supply empty cells and remove the full ones. The charger blueprint itself includes no generators.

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

Each completed cell stores **540 MJ**. Each sustained cell/min transfers **9 MW** in either direction, regardless of spray level. The game gives other loads priority. A grid at 100% satisfaction may have no surplus left for charging.

| Incoming cell coating | Peak per exchanger | Cells/min at peak |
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

Energy Exchangers use item 2209, model 45, parameters `(1,)` for Charge or `(-1,)` for Discharge, and no recipe or filter. In these layouts at zero yaw the inlet is south (port 2) and the outlet north (port 0). The two belt fittings at each socket are approximately 2.266 and 3.140 grid cells from the center. `tests/test_charging.py` and `tests/test_discharge.py` independently decode stamps, trace the priority circuits and check the material, power and spray balances. Mode parameters, energy transfer and coating retention were checked against vanilla 0.10.35.29659. Placement validation is offline, not an in-game construction test.

References: [Rise of the Dark Fog patch notes](https://store.steampowered.com/news/app/1366540/view/3887233545927082161), [Energy Exchanger](https://dsp-wiki.com/Energy_Exchanger), [Energy Exchange Examples](https://steamcommunity.com/sharedfiles/filedetails/?id=2727218528), [proliferation rules](https://dsp-wiki.com/Spray_Coater#Proliferator_Bonuses), [charging mechanics](https://wiki.biligame.com/dsp/能量枢纽), and a [native charging example](https://www.dysonsphereblueprints.com/blueprints/factory-accumulator-charging-station).
