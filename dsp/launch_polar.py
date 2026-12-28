"""Single-paste launch rings. Each band has independent east/west sail feeds."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from math import ceil

from . import lat_layout, launch, layout, polar, warpers
from .array_spray import append_supply
from .catalog import ITEMS
from .chain import Plan
from .codec import Building
from .planet import PolarBand, polar_spec, scale_range
from .wiring import coater


@dataclass(frozen=True)
class Ring:
    band: int
    row: layout.Row
    arms: int
    power_kw: Fraction
    x: int = 0
    y: int = 0


def _hub(band, hemisphere):
    return polar._HUB_X[band.index], polar._HUB_Y[hemisphere][band.index]


def _sites(band, hub, first, maximum, stations):
    """Reserve all four station corridors, including across the meridian seam."""
    x, y = hub
    row = band.min_row + y
    east, west = [], []
    for direction, sites in ((1, east), (-1, west)):
        # A tower sits seven cells hubward, two rows toward the belt. The
        # station in an adjacent band can shadow a site even across a tropic.
        u = x + direction * first
        while 7 <= u <= band.cells - 7 and len(sites) < maximum:
            pt = polar._world(u, row, band.cells)
            if all(polar._chord(pt, station) >= 14.30 for station in stations):
                sites.append(u)
            u += 14 * direction
    return tuple(east), tuple(west)


def _ring(band, hub, sites, first, station, belt, sorter, stack, orbit, spray, warp, feed):
    x, y = hub
    arms = [(direction, line, port, source) for direction, line, port, source in
            ((1, sites[0], 9, 10), (-1, sites[1], 5, 4)) if line]
    bs = [launch._station(station, x, y, [a[2] for a in arms], spray, [a[3] for a in arms], stack)]
    if station == 'ils' and warp != 'none':
        warpers.stock(bs[0])
    capacity = Fraction(0)
    for d, line, port, source in arms:
        end = line[-1]
        indices = launch._line(bs, hub, port, d, -3, end + d, belt)
        launch._tower(bs, x + d * 5, y + 2)
        if spray:
            path, loop = launch._coating_path(x, y, source, d, 0, -4, spray.self_spray)
            append_supply(bs, belt, sorter, spray.item, path, loop, station=0, port=source, box=None)
            bs.append(coater(x + d * (18 if loop else 8), y - 3, 90 if d > 0 else 270))
            if loop:
                launch._tower(bs, x + d * 13, y - 1)
        # Keep bridge poles even at sites skipped for a neighboring station.
        for offset in range(first, abs(end - x) + 1, 14):
            launch._tower(bs, x + d * (offset - 7), y - 2)
        for u in line:
            launch._ejector(bs, u, y, indices[u], sorter, orbit)
        capacity += min(feed, len(line) * launch.rate_per_ejector(spray))
    counts = dict(Counter(b.item for b in bs))
    row = layout.Row(band.cells, band.height, capacity, counts, bs, ())
    return Ring(band.index, row, len(arms), launch.power(counts, spray, stack))


def _project(ring: Ring, band: PolarBand) -> Ring:
    """Project fittings on their actual parallel, not at an equatorial cursor."""
    original = ring.row.buildings
    bs = [Building(*lat_layout._VALUES(b)) for b in original]
    mouths = lat_layout._ports(original, bs, band.min_row, band.segments)
    for b in bs:
        if b.item in lat_layout._SORTERS:
            lat_layout._arm(b, bs, band.min_row, band.segments)
    # A complete ring is wider than lat_layout.fit's half-circumference
    # limit. Check it in its own area and use spherical power distances.
    from ._lat_clearance import _collisions, _pole_valid

    # Only use occupied ground rows. The much narrower unused poleward edge
    # would incorrectly stretch the station over its own first free belt cell.
    ground = [band.min_row + b.y for b in bs if b.z == 0]
    narrow = min(1., scale_range(min(ground), max(ground), band.segments)[0])
    maps = _collisions(bs, mouths, narrow)
    if (not all(_pole_valid(b.x, b.y, narrow, maps) for b in bs if b.item == 2201)
            or not all(polar._check_power(bs, band))):
        raise ValueError(f'polar launch band {band.index} has no clear connected power network')
    return replace(ring, row=replace(ring.row, buildings=bs))


def _choices(bands, hemisphere, station, belt, sorter, upgrades, orbit, spray, warp):
    hubs = [_hub(b, hemisphere) for b in bands]
    stations = [polar._world(x, y + band.min_row, band.cells)
                for band, (x, y) in zip(bands, hubs)]
    feed = launch._feed_limit(belt, sorter, station, upgrades, spray)
    maximum = ceil(feed / launch.rate_per_ejector(spray))
    first = 26 if spray and spray.self_spray else 16
    for band, hub in zip(bands, hubs):
        east, west = _sites(band, hub, first, maximum, stations)
        yield tuple(_ring(band, hub, polar._select_sites(east, west, n), first, station, belt, sorter,
                          upgrades.station_stack, orbit, spray, warp, feed)
                    for n in range(1, len(east) + len(west) + 1))


def _packs(menus, max_stations, budget, cap, objective):
    """Size the four rings, retaining cost/footprint and power trade-offs."""
    # A band can be omitted. Don't discard a smaller-area or lower-power
    # proposal just because another one uses less belt at the same rate.
    states = {(0, Fraction(0), 0, 0): (0, Fraction(0), ())}
    for menu in menus:
        updated = states.copy()
        for (used, rate, area, _), (cost, power, rings) in states.items():
            if used == max_stations or rate == cap:
                continue
            for ring in menu:
                row = ring.row
                size = cost + len(row.buildings)
                if budget is not None and size > budget:
                    break
                total = rate + row.capacity
                draw = power + ring.power_kw
                key = (used + 1, min(cap, total) if cap is not None else total,
                       area + row.width * row.height, draw if objective == 'power' else 0)
                if key not in updated or (size, draw) < updated[key][:2]:
                    updated[key] = (size, draw, (*rings, ring))
                if cap is not None and total >= cap:
                    break
        states = updated
    for (_, rate, area, _), (cost, power, rings) in states.items():
        if rings:
            yield rate, cost, area, power, rings


def solve(plans, info, station, belt, sorter, upgrades, orbit, warp, hemisphere, *,
          requested, supplies, max_stations, budget, objective):
    """Select launch rings under simultaneous supply, station and per-paste caps."""
    bands = polar_spec(hemisphere).bands
    best = None
    seen = set()
    for unit in plans:
        seen.update(unit.imports)
        supply = min((supplies[i] / n for i, n in unit.imports.items() if i in supplies), default=None)
        if requested is not None and supply is not None and supply < requested:
            continue
        cap = requested if requested is not None else supply
        spray = unit.stages[0].spray
        menus = _choices(bands, hemisphere, station, belt, sorter, upgrades, orbit, spray, warp)
        feasible = False
        for rate, cost, area, power, rings in _packs(menus, max_stations, budget, cap, objective):
            if requested is not None and rate < requested:
                continue
            feasible = True
            primary = {'power': power, 'buildings': cost}.get(objective, area)
            key = -rate, primary, cost, area, power
            if best is None or key < best[0]:
                best = key, unit, rate, rings
        info.feasible += int(feasible)
    unused = supplies.keys() - seen
    if unused and not info.truncated:
        raise ValueError(f'{ITEMS[min(unused)]} is not a launch input')
    info.unobserved_caps = tuple(sorted(unused))
    if best is None:
        raise ValueError('no polar launch layout fits the rate, supply, station and building limits')
    _, unit, rate, rings = best
    spec = polar_spec(hemisphere, rings[0].band)
    by_index = {b.index: b for b in spec.bands}
    placed = tuple(replace(_project(r, by_index[r.band]), band=r.band - rings[0].band) for r in rings)
    launch.check_clearance((r.row.buildings, spec.bands[r.band].min_row, spec.bands[r.band].cells)
                           for r in placed)
    hubs = [(hub.item, hub.x, hub.y + spec.bands[r.band].min_row, spec.bands[r.band].segments)
            for r in placed for hub in r.row.buildings[:1]]
    if any(not lat_layout.hubs_clear(hub, prev) for i, hub in enumerate(hubs) for prev in hubs[:i]):
        raise ValueError('polar launch stations overlap')
    stage = replace(unit.stages[0], cycles=rate)
    actual = Plan((stage,), {i: n * rate for i, n in unit.imports.items()}, {}, (0,))
    return spec, actual, placed
