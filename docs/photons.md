# Critical Photons via Ray Receivers (`--lenses`, `--polar`)

Request `Critical Photon` (item `1208`) with `generate(...)` or the CLI to
build **Ray Receiver** (`2208`) farms in Photon Generation mode
(`params=(1208,)`, `recipe=0`). Downstream raw chains such as `Antimatter
--inputs raw` still treat Critical Photons as an external import.

```sh
# Maximize Critical Photons on one ILS (Graviton Lenses + Mk.III speedup)
python -m dsp 'Critical Photon' --optimize throughput --station ils \
  --max-stations 1 --research all-no-fog-machines --dense \
  --proliferator 3 --warpers auto

# Concentric polar-ring blueprint around the North Pole (Bands 4-7)
python -m dsp 'Critical Photon' --polar --optimize throughput \
  --research all-no-fog-machines --proliferator 3 --warpers auto

# Small 1-ring polar cap near the pole (Band 7 only)
python -m dsp 'Critical Photon' --polar --rate 120 --proliferator 3 --warpers auto
```

## Lenses, proliferation, and Dyson power

Ray Receivers draw power from the Dyson Sphere/swarm rather than the local
electric grid (**0 kW grid draw**, no proliferator power penalty on `2208`),
and they act as power nodes themselves (10.5 m cover radius, 22.5 m link
distance). Photons leave port 0 **unstacked** (1-high: up to 1,800/min on
Mk.III belts), so output coaters draw 90 kW each. Lenses enter port 1 at a
fixed **0.1 lenses/min per receiver** regardless of proliferation, which
applies **speedup only** to lensed receivers (`--spray-mode extra` is rejected).

| `--lenses` | Unlock | Base rate / Dyson MW (100% continuous) | Mk.III lens speedup rate / Dyson MW | Lens consumption |
| --- | --- | ---: | ---: | ---: |
| `none` | Ray Receiver + Dirac Inversion | 6/min · 120 MW | — (no lens input) | 0 |
| `graviton` (`auto` default if unlocked) | + Graviton Lens (101) | 12/min · 240 MW | 24/min · 480 MW | 0.1/min per receiver |
| `dark-fog` | + Dark Fog Lens (162) | 24/min · 480 MW | 48/min · 960 MW | 0.1/min per receiver |

- `--lenses auto` selects `graviton` if Graviton Lens is unlocked, otherwise
  `none`.
- Coating **outgoing photons** (`--spray-target outputs` or `both`) coats the
  1-high photon belts without boosting receivers. With `--lenses none`,
  `--spray-target inputs` is rejected.
- Reported Dyson MW is **received power at 100% continuous receiving**. When
  Ray Transmission Efficiency is below 100%, the Dyson Sphere must supply
  more power than received.

## Placement modes

- **Equatorial arrays & rows** (`--max-stations`, `--compact`, `--dense`,
  `--combine`): facing pairs of receiver rows T-merge port-0 photon taps into
  shared unstacked return belts (1,800/min each), while shared lens trunks
  branch via 1-cell belt-to-belt sorters into port-1 stubs. On 1 ILS with
  Mk.III spray, `graviton` reaches **12,960/min** (540 receivers, 10 return
  belts, 259,200 MW Dyson, 457 × 81 `--dense`), `dark-fog` reaches
  **18,000/min** (380 receivers, 10 saturated belts, 329 × 81), and `none`
  reaches **3,420/min** (570 receivers, 60 kW grid standby). `--search rows`
  uses standard 1–40 receiver rows (`--station none` exposes belt ends).
- **Signed latitude & pizza wedges** (`--latitude`, `--pizza`): automatically
  tries wider horizontal pitches (8, 9, or 10 cells) where the grid narrows
  and validates full dish overhang clearance (`9.4 m` diameter) and port
  geometry.
- **Concentric polar rings** (`--polar`, optional `--hemisphere north|south`):
  builds one multi-area blueprint across high-latitude **Bands 4–7**
  (`65.16°..82.80°`, height 10–15 rows so no dish or hub crosses a tropic).
  Rings fill **poleward-first** (Band 7 -> 6 -> 5 -> 4), trimming unused
  equatorward bands for smaller `--rate` targets, and stagger station
  longitudes so cross-band hub chords clear 29.05 m (ILS) / 15.05 m (PLS).
  Every ring is checked in exact 3D spherical coordinates including wrap-around
  dish pairs across `x = 0`.
  - Place the blueprint's **equatorward-west cursor corner** (`southwest` for
    north, `northwest` for south) on the reported tropic row (e.g. `+181` /
    `+65.16°` for a 4-ring northern cap, `+221` / `+79.56°` for a 1-ring cap)
    at a major meridian.
  - Full 4-ring polar cap with Mk.III spray reaches **2,928/min** with
    Graviton Lenses (122 receivers: 48/35/23/16 across Bands 4–7, 4 ILS,
    2,960 buildings, 58,560 MW Dyson), **5,856/min** with Dark Fog Lenses, or
    **756/min** lens-free (126 receivers, 240 kW grid standby).
  - `--polar` implies one combined multi-area paste, requires ILS/PLS
    stations, forbids exposed service belts, and cannot be combined with
    `--latitude`, `--pizza`, `--slices`, `--compact`, or `--dense`.

## Python API

```python
from dsp import generate

cap = generate("Critical Photon", optimize="throughput", polar=True,
               research="all-no-fog-machines", proliferator=3, warpers="auto")
print(cap.rate, cap.photons.receivers, cap.photons.dyson_mw, cap.polar.cursor_row)
print(cap.combined_blueprint())
```

`result.photons` is a `dsp.Photons` dataclass (`lenses`, `lens_item`,
`receivers`, `rate_per_receiver`, `dyson_mw_per_receiver`, `dyson_mw`,
`lens_rate`). For `--polar`, `result.polar` is a `dsp.Polar` sector spec
(`hemisphere`, `bands`, `min_latitude`, `max_latitude`, `cursor_row`,
`cursor_latitude`). Validation is offline and does not simulate planet axial
tilt, orbit occlusion, or Dyson Sphere geometry.
