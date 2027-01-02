# Solar power blueprints

`--solar` places **operating Solar Panels** on a standard radius-200 terrestrial planet. It writes one `BLUEPRINT:` line to stdout and the power and placement report to stderr. There are no belts, sorters, stations or fuel inputs. `python -m dsp 'Solar Panel'` still builds a factory that manufactures panels.

```sh
# Dense north cap. With all research this places 1,727 panels in one paste.
python -m dsp --solar --polar --hemisphere north --optimize footprint --dense | wl-copy

# Small cap: no panel centre below 80° S in absolute latitude
python -m dsp --solar --polar --hemisphere south --polar-edge 80 --dense

# One east–west belt at the equator (the default) or a particular latitude
python -m dsp --solar --equator
python -m dsp --solar --latitude -40 --dense

# Up to 800 panels in a band, favoring stable output through the day and year
python -m dsp --solar --latitude-band -5 5 --budget 800 --optimize continuous \
  --solar-efficiency 140 --axial-tilt 15 --day-length 900 --dense
```

## Placement and limits

- **Polar caps:** the default region is 65.16° through 90° in the selected hemisphere (north by default). `--polar-edge` changes the unsigned equatorward limit. Click directly on the indicated pole with the default anchor. Power-based objectives may choose rings a little way out from the pole; the cursor still targets the pole. `--solar --latitude 90` places one panel at the North Pole, not twenty overlapping panels.
- **Rings and bands:** `--latitude` selects the nearest grid row, north positive. `--latitude-band SOUTH NORTH` includes every whole centre row inside its signed limits. The occupied region may be smaller. Follow the report's anchor instruction at a major meridian, with the default east–west orientation. A single-area belt uses its southwest corner. `--dense` allows fractional longitude spacing while retaining whole latitude rows. At the equator a full belt holds 333 panels on the regular grid or 353 with `--dense`.
- **Panel count:** `--panels N` requires exactly N panels. `--budget N` is only a ceiling. A limited belt can be a partial arc. The plan is one paste even without `--combine`; it never requires a second copy to complete its power network. The optimizer respects the per-paste Mass Construction limit and requires Solar Collection (tech 1501, recipe 67). Use `--research`, `--research-file` or `--save` as for a factory. A save supplies research, **not** the current planet's terrain, tilt or light level.
- **Connection:** every selected panel connects to the others through power-node links. Connect the edge to your factory grid with a Tesla Tower. Solar Panels have a 6.75 m link range but no direct consumer coverage. The tower is not included in the panel count or the paste. Clear terrain and lay foundation where needed. Existing buildings, resources, obstacles and water are not included in this search.

## Choosing an objective

| `--optimize` | Goal |
| --- | --- |
| `footprint` (default) | Fit the most panels, then use less land. For a polar cap, prefer including the pole and filling outward. |
| `power` | Highest estimated mean generation across rotation and seasons. `throughput` is an alias here. |
| `continuous` | Highest **sampled minimum** of the whole network, breaking ties by mean generation. Compare full and more evenly populated rings. |
| `density` | Highest mean kW per square metre of the occupied surface envelope. This may deliberately select just one productive ring. Use `--panels` to compare at a fixed inventory. |

For example, here is a comparison with `--solar --polar --dense --panels 150 --axial-tilt 23.5` at 100% solar efficiency. These figures are estimates, not guaranteed delivered power.

| Objective | Average MW | Sampled minimum MW | Mean kW/m² |
| --- | ---: | ---: | ---: |
| `footprint` | 33.97 | 0.70 | 13.60 |
| `power` | 34.73 | 8.17 | 12.30 |
| `continuous` | 34.29 | 14.78 | 6.83 |
| `density` | 34.56 | 5.85 | 16.90 |

## Model and verification

Use the **percentage shown on the planet** for `--solar-efficiency` (default 100; `140` and `140%` both mean 140%). `--axial-tilt` is in degrees (default 0). `--day-length` is the length of a solar day in seconds; it converts mean power to energy per day without changing the mean power.

- Generation follows vanilla DSP 0.10.35.29659 `PowerGeneratorComponent.EnergyCap_PV`. It depends on the Sun's elevation, including twilight, not on building yaw. Light is clamped **before** applying luminosity. At 100% efficiency one panel is rated for 360 kW in full sun and produces about 308.58 kW with the Sun exactly on the horizon. A zero-tilt pole therefore has very steady output, but a tilted planet can leave a polar farm completely dark in winter.
- The search integrates the daylight curve over rotation for ranking and evaluates output at 144 times per solar day across 48 equally spaced orbital phases. Minimum and peak are measured after summing all panels at the same moment. The model assumes a rotating planet and a full cycle of seasons. It does not simulate resonances, tidal locking, moon-specific orbits, the game's update cache, storage or grid demand. There is no guarantee between samples. Provide backup power if interruptions matter.
- The packer projects the 3.5 m square build collider of model 55 into longitude sectors and latitude intervals, using a 2 cm margin per side. It checks the longitude seam and neighboring rows on the sphere and checks link distances at the power-node radius. The surface envelope covers the occupied latitude strip, including intervening gaps; partial rings use the enclosing arc. The physical dimensions come from the [DSP Workshop catalog](https://github.com/dsp-workshop/catalog). See also [planet coordinates](latitude.md) and [native export](blueprint-format.md).
- The optimizer compares connected sequences of latitude rings, not all possible free-form panel arrangements. `--search-budget` bounds the number of shortlisted layouts profiled for `continuous` (default 64). The default polar footprint includes a panel at the centre, not necessarily the absolute maximum over all annular arrangements. Placement and electricity checks are offline. Native blueprint import and area snapping have been checked separately from full in-game construction.

## Python

```python
from dsp import generate_solar

field = generate_solar(polar=True, hemisphere='south', polar_edge=75,
                       panels=150, dense=True, optimize='continuous',
                       solar_efficiency=110, axial_tilt=23.5)
print(field.panels, field.power.average_kw, field.power.minimum_kw)
print(field.combined_blueprint())
```

`Solar.rings` lists the signed grid rows and native longitude coordinates. `Solar.areas` and `cursor_row` describe the paste. `power` includes full-sun nameplate, average, sampled minimum and sampled maximum in kW. `area_m2`, `density_kw_m2` and optional `daily_energy_mj` describe the selected field, not all available land.
