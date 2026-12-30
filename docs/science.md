# Research-mode Matrix Labs (`--science`)

`--science` (Python: `dsp.generate_science`) plans **research-mode** Matrix
Lab blueprints that consume science matrices and generate hashes. It is
separate from [producing matrices](arrays.md) or [Universe Matrix](universe.md):
every lab layer is configured with native research mode (`recipe=0`,
`params=(2, 0)`), and there are **no output sorters or product return belts**.

```sh
# Maximize white-science consumption on one ILS with Mk.III extra hashes.
python -m dsp --science --optimize throughput --station ils --max-stations 1 \
  --research all-no-fog-machines --dense --warpers auto --proliferator 3 \
  --spray-delivery auto

# Fixed target rate for white science.
python -m dsp --science --rate 3600 --proliferator 3 --warpers auto

# Import blue and red matrices through bot request boxes instead of a station.
python -m dsp --science --matrix blue,red --rate 120 --station box

# All five colored matrices on one ILS (two requester boxes, zero loose belts).
python -m dsp --science --matrix blue,red,yellow,purple,green --optimize throughput \
  --station ils --max-stations 1 --research all-no-fog-machines --dense \
  --warpers auto --proliferator 3 --spray-delivery auto
```

## Vanilla research-mode rules

- **Identical 1× speed across lab tiers.** Both `Matrix Lab` (480 kW) and
  `Self-evolution Lab` (1,920 kW) research at `60 × (1 + research_speed)`
  Hash/s (`3,600 × (1 + research_speed)` Hash/min) per lab. Self-evolution
  Labs do **not** research at 3× speed; forcing `--use 'Self-evolution Lab'`
  uses the same number of labs at 4× the power.
- **Research Speed and hashes per matrix.** By default `--save` and its exported
  [JSON research profile](profiles.md) use your actual Research Speed level.
  Presets and version 1 profiles estimate `3` once Information Matrix is unlocked
  (`late`, `all`, `all-no-fog-machines`) and `0` otherwise. `--research-speed N`
  overrides either source. `--hashes-per-matrix N` defaults to `900` (matching
  infinite white-science upgrades such as Veins Utilization Lv.5+ and Mission
  Completed!). At level 3 and 900 hashes/matrix, one lab consumes **16
  matrices/min** (**240/min** for a 15-high tower); at level 0, 4/min (60/min
  per 15-high tower).
- **Extra hashes only.** In research mode, proliferated matrices award extra
  hashes (`+12.5%` / `+20%` / `+25%`) and multiply active lab power (`1.3×` /
  `1.7×` / `2.5×`) without changing matrix consumption per lab. Every lab
  layer keeps `forceAcceleration = 0`. `--spray-mode speed` and
  `--spray-target outputs` are rejected. With `--proliferator 1|2|3`,
  `--spray-target both` (default) and `inputs` coat all input matrix belts.
  `--spray-target auto` compares sprayed and unsprayed plans: in throughput
  runs it maximizes consumed matrices/min first, then prefers higher effective
  Hash/min at equal matrix rate; at a fixed rate it minimizes the chosen cost.
- **Valid matrix sets.** Omitting `--matrix` selects white (`Universe Matrix`,
  6006). Otherwise pass any non-empty subset of the five colored matrices
  (`blue`, `red`, `yellow`, `purple`, `green`, full names or item IDs),
  repeatable or comma-separated. Mixing white with colored matrices is rejected.
  Production-chain flags (`--inputs`, `--import`, `--recipe`, `--startup`,
  `--spray-recipe`) do not apply to `--science`.

## Station layouts and compaction

With `--max-stations` or `--pizza` and default joint search, the optimizer
compares multi-arm research arrays (`dsp/science_arrays.py`) alongside standard
1–40 tower rows (`dsp/science.py`):

| Matrices | Max arms on 1 ILS (Mk.III, stack 4) | Consumed matrices/min | Effective Hash/min (L3, 900 H/m, Mk.III) |
| --- | ---: | ---: | ---: |
| 1 (e.g. white) | 12 (12 feed ports) | 86,400 | 97,200,000 (1,620,000 Hash/s) |
| 2 colors | 6 (12 feed ports) | 43,200 each | 48,600,000 (810,000 Hash/s) |
| 3 colors | 4 (12 feed ports) | 28,800 each | 32,400,000 (540,000 Hash/s) |
| 4 colors | 3 (12 feed ports) | 21,600 each | 24,300,000 (405,000 Hash/s) |
| 5 colors | 2 (10 feed ports) | 14,400 each | 16,200,000 (270,000 Hash/s) |

- In the first white-science example, all 12 ILS ports feed 12 double-sided
  arms (360 towers × 15 Matrix Labs = **5,400 labs**). One requester box feeds
  **1,440 Proliferator Mk.III/min** to the 12 coaters; regular ILS storage
  handles warpers. `--dense` tightens the 207 × 66 selection (3,640 empty
  cells, 7,443 buildings) to **179 × 74** (3,038 empty, 7,347 buildings,
  repeat pitch 184 × 77). Forcing `--spray-delivery ils` reserves one port
  for canisters, yielding 11 arms (**79,200/min**, 6,852 buildings) with no
  box.
- In the five-color example, the five matrices fill all five ILS storage slots
  and 10 of 12 ports. Automatic throughput uses two requester boxes—one for
  **1,200 Proliferator Mk.III/min** and one for **Space Warpers**—leaving zero
  exposed inlets. Provide bots and an in-range supplier for each. On PLS
  (`--station pls`), 5-color research uses a two-PLS standard row (three north
  feeds from the west PLS, two south feeds from the east PLS).
- `--search rows` selects only standard 1–40 tower rows (`--station none`
  exposes labeled belt inputs). `--latitude`, `--pizza`, `--combine`,
  `--budget`, `--mass-construction`, `--max-lab-height` and `--supply` work as
  in production mode. On a default 20-slice northern pizza wedge, white science
  with Mk.III reaches **24,000/min per slice** (480,000/min hemisphere,
  960,000/min planet if both hemispheres match).

## Python API

```python
from dsp import generate_science

res = generate_science(
    "white", optimize="throughput", station="ils", max_stations=1,
    research="all-no-fog-machines", compact="dense",
    proliferator=3, warpers="auto",
)
print(res.rate, res.science.base_hash_rate, res.science.hash_rate)
print(res.science.hash_per_sec, res.station_flow.delivered, res.station_flow.feed_ports)
print(res.modules[0].blueprint)
```

`result.science` is a `Science` dataclass (`matrices`, `research_speed`,
`hashes_per_matrix`, `base_hash_rate`, `hash_rate`, `base_hash_per_sec`,
`hash_per_sec`). For production calls (`generate(...)`), `result.science` is
`None`. `result.station_flow` reports station deliveries via `delivered`,
`feed_ports`, `feed_capacity` and `feed_equivalents` while leaving
`product_ports == 0` and `returned == 0`.

Rates assume continuous supply, power and logistics capacity; drone and vessel
travel times are not simulated. Validation uses offline parsers and geometry
checks, not a live-game paste test.
