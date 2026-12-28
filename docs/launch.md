# EM-Rail Ejectors: launching Solar Sails

Use `--launch` **without a product** to build an operating launch site. This
is different from `python -m dsp 'Solar Sail'` or `python -m dsp 'EM-Rail Ejector'`,
which still build factories that manufacture those items.

```sh
# 15 ejectors, 600 nominal launches/min to existing swarm orbit 3
python -m dsp --launch --rate 600 --orbit 3 --proliferator 3 --warpers auto

# Maximize launches at 60° south, using one station and automatic targeting
python -m dsp --launch --latitude -60 --orbit auto --optimize throughput \
  --max-stations 1 --proliferator 3 --warpers auto

# One north polar paste, bounded by the four available rings
python -m dsp --launch --polar --hemisphere north --orbit auto \
  --optimize throughput --proliferator 3 --warpers auto > north.txt
```

## What to supply and configure

1. Unlock **Solar Sail Orbit System** and a logistics station. The default
   station is an ILS when available, otherwise a PLS. Use `--save game.dsv`
   to plan with your own research. Connect every station and its towers to
   power. Supply Solar Sails externally, plus the selected proliferator and
   any requested warpers. The station has **demand** slots and no product
   return. `--warpers auto` uses a regular ILS slot.
2. In the Dyson Sphere editor, make sure the destination star has a suitable
   **swarm orbit**. `--orbit 1` (default) through `--orbit 20` set a fixed
   orbit ID. `--orbit auto` enables the game's Auto Orbit setting. The
   blueprint does not create an orbit or select a shell layer.
3. Paste on clear terrain following the report's cursor instructions. Avoid
   adding tall buildings near the ejectors. Keep the lines powered and fed;
   fill the coaters before starting the sail feed.

**Rates are nominal, not guaranteed sustained firing.** Each launch uses one
sail. A clear line of sight and a firing pitch of 5°–60° are required. The
planet's motion, axial tilt, occlusion by other bodies and the available
orbits determine uptime. Even a polar array can sit idle. No visibility or
shipping simulation is performed. `--rate` (default 60/min) sizes the array;
it does not throttle the installed machines. The report distinguishes the
scheduled rate from the installed capacity under continuous firing.

| Sail coating | Launches/min per ejector | Active kW per ejector |
| --- | ---: | ---: |
| None | 20 | 1,800 |
| Mk.I | 25 | 2,340 |
| Mk.II | 30 | 3,060 |
| Mk.III | 40 | 4,500 |

The ordinary three-second cycle includes charging and cooldown. Proliferation
only speeds firing; it cannot create extra sails. `--spray-target both` and
`inputs` coat incoming sails, `auto` also considers no coating, and `none`
disables coating. `--spray-mode extra` and `--spray-target outputs` are not
applicable. Spray comes from the same station; `--self-spray` adds a real
coater and return loop. Power totals include the operating ejectors, sorters,
coaters at their actual input stack height, and station standby, not charging.

## Search and placement

- Standard stamps have one or two parallel banks of up to 46 ejectors each.
  `--search rows` restricts a straight stamp to one bank. The two banks have
  separate sail belts, with one one-grid input sorter per ejector. Ten-cell
  spacing leaves the gap between banks for Tesla towers. A station with all
  upgrades and Mk.III spray can feed **92 ejectors at 3,680 sails/min** in the
  largest straight stamp. A lower belt tier or a limited station stack can
  cap a line before its last launcher. `--latitude` checks the actual signed
  row and reduces the bank length when needed. `--combine` packs repeats
  only if the complete paste fits.
- `--polar` uses one station per occupied band and east/west feed belts on
  the same parallel. The search compares balanced partial or full rings in
  bands 4–7, reserving clearance for neighboring stations. The full Mk.III
  example above has **66 ejectors, 4 ILS and 2,640 nominal launches/min**,
  consuming 44 Mk.III cans/min. Use `--hemisphere south` for the other pole.
  Each pole is one multi-area paste; place the cursor on the reported row
  at a major meridian without rotating. Some bands may be empty under caps.
- `--optimize throughput` maximizes launches within these layouts. Outside
  polar mode provide `--max-stations`, `--budget` or `--supply`, e.g.
  `--supply 'Solar Sail=1500'`. A fixed rate uses the usual building,
  footprint or power objective. Mass Construction applies per paste. The
  search is bounded, not a claim of planet-wide optimality. Folding, pizza
  wedges, belt-only rows and separate delivery stations are not supported.

```python
from dsp import generate_launch

site = generate_launch(600, orbit=3, proliferator=3, warpers='auto')
print(site.launch.ejectors, site.launch.capacity, site.station_flow.delivered)
print(site.combined_blueprint())
```

## Native records and checks

Item 2311 uses model 72, recipe 0, and three parameters: orbit ID, sandbox
boost (always off) and Auto Orbit. A fixed target uses `(ID, 0, 0)`; automatic
uses `(0, 0, 1)`. Ground belts supply north/south sockets 2 and 3, 2.25 m
from the center. The launcher needs **10.6 m** center spacing from other
launchers, plus muzzle clearance from tall buildings. We check spherical
chords with margins for towers and station bodies, including polar seams.
Tests decode the exported records and independently follow belts, links,
coating and power. These are offline checks, not a live game paste.

References: [EM-Rail Ejector](https://dsp-wiki.com/EM-Rail_Ejector),
[Spray Coater](https://dsp-wiki.com/Spray_Coater),
[Auto Orbit patch notes](https://steamcommunity.com/games/1366540/announcements/detail/512948138211803488),
[DSP Workshop prefab](https://github.com/dsp-workshop/catalog/blob/e0703fddc1086870fdd291a9dbfd048913204256/src/data/prefabs.ts#L11599-L11814),
[settings](https://github.com/dsp-workshop/core/blob/11507e2dabb64d89d327ecb3bc736a289ed67e40/src/blueprint/settings.ts#L1457-L1483)
and [placement rules](https://github.com/dsp-workshop/core/blob/11507e2dabb64d89d327ecb3bc736a289ed67e40/src/diagnostics/index.ts#L272-L325).
See [blueprint format and notices](blueprint-format.md).
