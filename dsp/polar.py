"""Concentric high-latitude polar-ring Ray Receiver photon blueprints.

Places one station-served ring per polar latitude band (Bands 7..4,
82.80° down to 65.16°, each >=10 rows tall so neither receiver dishes nor
stations overhang any tropic). Rings are filled poleward-first so smaller
requests hug the pole and trim unused equatorward bands from the paste.
Every ring is verified in 3D spherical coordinates (OBB dish/station/box
clearances, meridian wrap-around, cross-band hub chords, and power links).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import ceil, cos, sin, sqrt, tau

from . import lat_layout, layout, photons, warpers as warp
from .allocation import NO_FEEDS, SprayFeeds
from .array_spray import append_supply, self_loop
from .catalog import AUX_MACHINES, ITEMS, MACHINES, Machine, Research
from .chain import Stage
from .codec import Building
from .planet import POLAR_BANDS, RADIUS_METRES, Polar, PolarBand, polar_spec
from .proliferation import Spray, validate_spray
from .search import SprayPolicy
from .shared_routes import mouth
from .stations import station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

_PHOTON = 1208
_HUB_ID = {"pls": 2103, "ils": 2104}
_EQUIPMENT = MACHINES | AUX_MACHINES
_ANGLE = tau / 1000
_PAD = 0.02  # conservative OBB half-extent margin in metres

# Station centres stay inside y_hub +/- 4 (9 rows) on all four polar bands,
# mirroring north/south to identical latitudes (+/-188, +/-202, +/-216, +/-225).
# Hub longitudes are staggered so every cross-band hub pair clears >=34.9 m
# (well above the 29.05 m ILS exclusion) in both hemispheres.
_HUB_Y = {
    "north": {4: 7, 5: 6, 6: 5, 7: 4},
    "south": {4: 7, 5: 8, 6: 4, 7: 5},
}
_HUB_X = {4: 180, 5: 195, 6: 70, 7: 80}

# Local prefab collider boxes (centre (cx, cy_up, cz_north), half-extents (ex, ey, ez))
# from @dspws/catalog prefabs, matching globe.mjs / _lat_clearance.py.
_BOXES = {
    2208: (
        ((0.0, 5.0, 0.0), (4.70 + _PAD, 0.50, 2.70 + _PAD)),
        ((0.0, 5.0, 0.0), (2.70 + _PAD, 0.50, 4.70 + _PAD)),
        ((0.0, 5.0, 0.0), (2.925 + _PAD, 5.0, 2.35 + _PAD)),
    ),
    2104: (
        ((0.0, 13.0, 0.0), (4.00 + _PAD, 13.0, 2.75 + _PAD)),
        ((0.0, 13.0, 0.0), (2.75 + _PAD, 13.0, 4.00 + _PAD)),
    ),
    2103: (
        ((0.0, 13.0, 0.0), (4.00 + _PAD, 13.0, 2.75 + _PAD)),
        ((0.0, 13.0, 0.0), (2.75 + _PAD, 13.0, 4.00 + _PAD)),
    ),
    2101: (
        ((0.0, 2.0, 0.0), (1.55 + _PAD, 2.0, 1.65 + _PAD)),
    ),
}

_Vec = tuple[float, float, float]
_OBB = tuple[_Vec, tuple[_Vec, _Vec, _Vec], _Vec]


@dataclass(frozen=True)
class PolarRing:
    """One physically fitted concentric ring in a polar blueprint."""

    band: int          # 0..len(spec.bands)-1, equatorward-first for codec.encode_polar
    x: int
    y: int
    row: layout.Row
    receivers: int
    arms: int          # 1 or 2 photon return belts entering the ring station
    delivery: str | None = None
    sorter: Machine | None = None
    planet_band: int = 0  # native planetary band index 4..7


@dataclass(frozen=True)
class PolarPlan:
    """Complete verified polar photon layout returned to the optimizer."""

    spec: Polar
    rate: Fraction
    stage: Stage
    rings: tuple[PolarRing, ...]
    auto_feeds: SprayFeeds | None = None
    open_inlets: int = 0


def _dot(a: _Vec, b: _Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: _Vec, b: _Vec) -> _Vec:
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _frame(x: float, y_planet: float, cells: int) -> tuple[_Vec, _Vec, _Vec, _Vec]:
    """Orthonormal right-handed tangent basis (east, up, north) on the R=200m sphere."""
    lon = tau * x / cells
    lat = y_planet * _ANGLE
    cl, sl = cos(lon), sin(lon)
    cf, sf = cos(lat), sin(lat)
    east = (cl, 0.0, sl)
    up = (cf * sl, sf, -cf * cl)
    north = (-sf * sl, cf, sf * cl)
    origin = (RADIUS_METRES * up[0], RADIUS_METRES * up[1], RADIUS_METRES * up[2])
    return origin, east, up, north


def _world(x: float, y_planet: float, cells: int) -> _Vec:
    lon = tau * x / cells
    lat = y_planet * _ANGLE
    cf = cos(lat)
    return (RADIUS_METRES * cf * sin(lon), RADIUS_METRES * sin(lat), -RADIUS_METRES * cf * cos(lon))


def _chord(a: _Vec, b: _Vec) -> float:
    return sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _obbs(item: int, x: float, y_planet: float, cells: int) -> tuple[_OBB, ...]:
    origin, east, up, north = _frame(x, y_planet, cells)
    axes = (east, up, north)
    result = []
    for (cx, cy, cz), ext in _BOXES[item]:
        center = (
            origin[0] + east[0] * cx + up[0] * cy + north[0] * cz,
            origin[1] + east[1] * cx + up[1] * cy + north[1] * cz,
            origin[2] + east[2] * cx + up[2] * cy + north[2] * cz,
        )
        result.append((center, axes, ext))
    return tuple(result)


def _obb_hit(a: _OBB, b: _OBB) -> bool:
    """Exact 15-axis 3D Separating Axis Theorem on two world-frame OBBs."""
    ca, ua, ea = a
    cb, ub, eb = b
    t = (cb[0] - ca[0], cb[1] - ca[1], cb[2] - ca[2])

    def separated(axis: _Vec) -> bool:
        n2 = _dot(axis, axis)
        if n2 < 1e-12:
            return False
        ra = ea[0] * abs(_dot(axis, ua[0])) + ea[1] * abs(_dot(axis, ua[1])) + ea[2] * abs(_dot(axis, ua[2]))
        rb = eb[0] * abs(_dot(axis, ub[0])) + eb[1] * abs(_dot(axis, ub[1])) + eb[2] * abs(_dot(axis, ub[2]))
        return abs(_dot(t, axis)) > ra + rb

    for axis in ua:
        if separated(axis):
            return False
    for axis in ub:
        if separated(axis):
            return False
    for x in ua:
        for y in ub:
            if separated(_cross(x, y)):
                return False
    return True


def _pair_clear(item_a: int, xa: float, item_b: int, xb: float, y_planet: float, cells: int) -> bool:
    if item_a == 2208 and item_b == 2208:
        if _chord(_world(xa, y_planet, cells), _world(xb, y_planet, cells)) < 9.45:
            return False
    boxes_a = _obbs(item_a, xa, y_planet, cells)
    boxes_b = _obbs(item_b, xb, y_planet, cells)
    return not any(_obb_hit(p, q) for p in boxes_a for q in boxes_b)


@lru_cache(maxsize=64)
def _ring_sites(band: PolarBand, xh: int, yh: int, e_min_dx: int, w_min_dx: int,
                hub_item: int, has_e_box: bool, has_w_box: bool) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Find maximum physically clear east/west receiver Xs on one polar parallel."""
    y_row = band.min_row + yh
    cells = band.cells
    pitch = next(dx for dx in range(7, 16) if _pair_clear(2208, 0, 2208, dx, y_row, cells))
    e_start = xh + e_min_dx
    while e_start < cells and (
        not _pair_clear(hub_item, xh, 2208, e_start, y_row, cells)
        or (has_e_box and not _pair_clear(2101, xh + 6, 2208, e_start, y_row, cells))
    ):
        e_start += 1
    w_start = xh - w_min_dx
    while w_start >= 0 and (
        not _pair_clear(hub_item, xh, 2208, w_start, y_row, cells)
        or (has_w_box and not _pair_clear(2101, xh - 6, 2208, w_start, y_row, cells))
    ):
        w_start -= 1
    east = list(range(e_start, cells, pitch))
    west = list(range(w_start, -1, -pitch))
    # Verify wrap-around clearance across the x = 0 / cells meridian seam.
    while east and west and not _pair_clear(2208, east[-1], 2208, west[-1], y_row, cells):
        if len(east) >= len(west):
            east.pop()
        else:
            west.pop()
    return tuple(east), tuple(west)


def _select_sites(east: tuple[int, ...], west: tuple[int, ...], count: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Take `count` sites closest to the hub, interleaving east first for symmetry."""
    e_sel, w_sel = [], []
    ei = wi = 0
    while len(e_sel) + len(w_sel) < count:
        if ei < len(east) and (wi >= len(west) or len(e_sel) <= len(w_sel)):
            e_sel.append(east[ei])
            ei += 1
        else:
            w_sel.append(west[wi])
            wi += 1
    return tuple(e_sel), tuple(w_sel)


def _check_power(buildings: list[Building], band: PolarBand) -> tuple[bool, bool]:
    """Return (all_nodes_clear_and_linked, all_consumers_covered) in 3D metres."""
    origin_y, cells = band.min_row, band.cells
    nodes = [_world(b.x, origin_y + b.y, cells) for b in buildings if b.item in (2201, 2208)]
    if not nodes:
        return False, False
    for i, a in enumerate(nodes):
        for c in nodes[:i]:
            if _chord(a, c) < 3.55:
                return False, False
    linked = {0}
    queue = [0]
    while queue:
        i = queue.pop()
        for j, pt in enumerate(nodes):
            if j not in linked and _chord(nodes[i], pt) <= 22.4:
                linked.add(j)
                queue.append(j)
    if len(linked) < len(nodes):
        return False, False
    for b in buildings:
        if b.item in (2001, 2002, 2003, 2101, 2201, 2208):
            continue
        pts = [_world(b.x, origin_y + b.y, cells)]
        if b.x2 is not None and b.y2 is not None:
            pts.append(_world(b.x2, origin_y + b.y2, cells))
        for pt in pts:
            if not any(_chord(pt, nd) <= 10.45 for nd in nodes):
                return True, False
    return True, True


def _bridge_poles(buildings: list[Building], band: PolarBand, xh: int, yh: int,
                  coated: bool, warp_box: bool, self_sp: bool) -> None:
    """Add the fewest clear bridge Tesla towers needed for coverage and link."""
    ok_net, ok_cov = _check_power(buildings, band)
    if ok_net and ok_cov:
        return
    # Candidate clear ground sites near the hub and optional self-spray run.
    options: list[tuple[tuple[int, int], ...]] = []
    if self_sp:
        options.append(((xh + 5, yh + 2), (xh + 14, yh - 2)))
        options.append(((xh - 5, yh + 2), (xh + 5, yh + 2), (xh + 14, yh - 2)))
    elif coated:
        options.append(((xh + 5, yh + 2),))
        options.append(((xh - 5, yh + 2), (xh + 5, yh + 2)))
    elif warp_box:
        options.append(((xh - 5, yh + 2),))
        options.append(((xh - 5, yh + 2), (xh + 5, yh + 2)))
    else:
        options.append(((xh + 5, yh + 2),))
        options.append(((xh - 5, yh + 2),))
        options.append(((xh - 5, yh + 2), (xh + 5, yh + 2)))
    pole = MACHINES[2201]
    base = len(buildings)
    for sites in options:
        del buildings[base:]
        for px, py in sites:
            buildings.append(Building(pole.id, pole.model, px, py))
        ok_net, ok_cov = _check_power(buildings, band)
        if ok_net and ok_cov:
            return
    raise ValueError(f"polar band {band.index}: cannot power all station/service buildings")


def _spray_max_rate(spray: Spray, belt: Machine, sorter: Machine, upgrades: Upgrades) -> Fraction:
    stack = upgrades.spray_stack(sorter, spray.delivery)
    rate = belt.speed * stack
    if spray.delivery == "box":
        rate = min(rate, upgrades.sorter_rate(sorter, 1, "none", False))
    if spray.self_spray:
        rate = min(rate, upgrades.return_rate(sorter, 1, stack) * spray.gross_uses)
    return 60 * rate


def _ring_capacity(band: PolarBand, hemisphere: str, lenses: str, spray: Spray | None,
                   station: str, warper_mode: str, belt: Machine, sorter: Machine,
                   upgrades: Upgrades) -> tuple[tuple[int, ...], tuple[int, ...], int]:
    """Return (east_sites, west_sites, max_receivers) honoring geometry, belts and spray."""
    recipe = photons.photon_recipe(lenses, spray)
    rate_per_rr, _ = photons.receiver_rate(lenses, spray)
    lens_item = photons.LENS_ITEMS.get(lenses)
    coat_lens = lens_item is not None and spray is not None and spray.coats(recipe, lens_item, demand=True)
    coat_photon = spray is not None and spray.coats(recipe, _PHOTON, demand=False)
    coated = coat_lens or coat_photon
    self_sp = bool(coated and spray.self_spray)
    reuse = bool(coated and spray.delivery == station)
    box_sp = bool(coated and spray.delivery == "box")
    warp_box = station == "ils" and warper_mode == "box"

    # Unstacked photon return belt per half-ring and station-stacked lens trunk.
    per_half = int((Fraction(60) * belt.speed) // rate_per_rr)
    if lens_item is not None:
        if 60 * upgrades.sorter_rate(sorter, 1, station, True) < Fraction(1, 10):
            return (), (), 0
        per_half = min(per_half, int((60 * upgrades.belt_rate(belt, sorter, station, True)) // Fraction(1, 10)))
    if per_half < 1:
        return (), (), 0

    if warp_box:
        w_min = 13 if coated else 10
    else:
        w_min = 11 if coated else 7
    if not coated:
        e_min = 7
    elif reuse and not self_sp:
        e_min = 11
    elif box_sp and not self_sp:
        e_min = 13
    elif reuse and self_sp:
        e_min = 21
    else:
        e_min = 22

    xh = _HUB_X[band.index]
    yh = _HUB_Y[hemisphere][band.index]
    east, west = _ring_sites(band, xh, yh, e_min, w_min, _HUB_ID[station], box_sp, warp_box)
    east, west = east[:per_half], west[:per_half]
    total = len(east) + len(west)
    if coated:
        cans_per_rr = spray.per_cycle(recipe) * (Fraction(60) / recipe.seconds)
        total = min(total, int(_spray_max_rate(spray, belt, sorter, upgrades) // cans_per_rr))
    return east, west, total


def _build_ring(band: PolarBand, hemisphere: str, east_all: tuple[int, ...], west_all: tuple[int, ...],
                count: int, lenses: str, spray: Spray | None, station: str, warper_mode: str,
                belt: Machine, sorter: Machine, upgrades: Upgrades) -> tuple[layout.Row, int]:
    """Build and latitude-project one verified polar ring with `count` receivers."""
    xh = _HUB_X[band.index]
    yh = _HUB_Y[hemisphere][band.index]
    recipe = photons.photon_recipe(lenses, spray)
    lens_item = photons.LENS_ITEMS.get(lenses)
    coat_lens = lens_item is not None and spray is not None and spray.coats(recipe, lens_item, demand=True)
    coat_photon = spray is not None and spray.coats(recipe, _PHOTON, demand=False)
    coated = coat_lens or coat_photon
    self_sp = bool(coated and spray.self_spray)
    reuse = bool(coated and spray.delivery == station)
    box_sp = bool(coated and spray.delivery == "box")
    warp_box = station == "ils" and warper_mode == "box"

    east_xs, west_xs = _select_sites(east_all, west_all, count)
    has_e, has_w = bool(east_xs), bool(west_xs)

    west_bus = xh - (9 if warp_box else 7)
    west_coat = west_bus - 1
    if not coated:
        east_bus = east_coat = 0
    elif reuse and not self_sp:
        east_bus, east_coat = xh + 7, xh + 8
    elif box_sp and not self_sp:
        east_bus, east_coat = xh + 9, xh + 10
    elif reuse and self_sp:
        east_bus, east_coat = xh + 17, xh + 18
    else:
        east_bus, east_coat = xh + 18, xh + 19

    hub_m = MACHINES[_HUB_ID[station]]
    demand = []
    if lens_item is not None:
        demand.append(lens_item)
    if reuse:
        demand.append(spray.item)
    bindings: dict[int, int] = {}
    if has_e:
        bindings[11] = 0
        if lens_item is not None:
            bindings[9] = lens_item
    if has_w:
        bindings[3] = 0
        if lens_item is not None:
            bindings[5] = lens_item
    spray_port = None
    if reuse:
        spray_port = 10 if self_sp else 7
        bindings[spray_port] = spray.item
    params = station_params(station, demand, [_PHOTON], bindings, output_stack=upgrades.station_stack)
    buildings: list[Building] = [Building(hub_m.id, hub_m.model, xh, yh, params=params)]
    if station == "ils" and warper_mode in ("auto", "ils"):
        warp.stock(buildings[0])
    if warp_box:
        warp.plan(belt, sorter, port=4, hub=(xh, yh), kind="box").append_to(buildings)

    rr_e = []
    for rx in east_xs:
        rr_e.append(len(buildings))
        buildings.append(photons.receiver_building(rx, yh, 0))
    rr_w = []
    for rx in west_xs:
        rr_w.append(len(buildings))
        buildings.append(photons.receiver_building(rx, yh, 0))

    output_coaters = 0
    if has_e:
        last_e = east_xs[-1]
        p_path = [photons.port_pos(last_e, yh, 0, 0), (last_e, yh + 2, 0)]
        p_path.extend((u, yh + 3, 0) for u in range(last_e, xh + 3, -1))
        p_path.extend([(xh + 4, yh + 2, 0), (xh + 4, yh + 1, 0), *reversed(mouth((xh, yh), 11))])
        p_first, _ = belt_path(buildings, belt, p_path, _PHOTON, False, 0, 11)
        buildings[p_first].input = rr_e[-1]
        buildings[p_first].input_from_slot = 0
        p_trunk = {u: idx for idx, (u, v, _) in enumerate(p_path, p_first) if v == yh + 3}
        for rx, ridx in zip(east_xs[:-1], rr_e[:-1], strict=True):
            photons.emit_photon_tap(buildings, belt, ridx, p_trunk[rx], x=rx, y=yh, yaw=0, steps=1, merge_slot=2)
        if coat_photon:
            buildings.append(coater(east_coat, yh + 3, 90))
            output_coaters += 1
        if lens_item is not None:
            l_path = [*mouth((xh, yh), 9), (xh + 4, yh - 1, 0), (xh + 4, yh - 2, 0)]
            l_path.extend((u, yh - 3, 0) for u in range(xh + 4, last_e + 1))
            l_first, _ = belt_path(buildings, belt, l_path, lens_item, True, 0, 9)
            l_trunk = {u: idx for idx, (u, v, _) in enumerate(l_path, l_first) if v == yh - 3}
            for rx, ridx in zip(east_xs, rr_e, strict=True):
                photons.emit_lens_tap(buildings, belt, sorter, ridx, l_trunk[rx], lens_item, x=rx, y=yh, yaw=0)
            if coat_lens:
                buildings.append(coater(east_coat, yh - 3, 90))

    if has_w:
        last_w = west_xs[-1]
        p_path = [photons.port_pos(last_w, yh, 0, 0), (last_w, yh + 2, 0)]
        p_path.extend((u, yh + 3, 0) for u in range(last_w, xh - 3))
        p_path.extend([(xh - 4, yh + 2, 0), (xh - 4, yh + 1, 0), *reversed(mouth((xh, yh), 3))])
        p_first, _ = belt_path(buildings, belt, p_path, _PHOTON, False, 0, 3)
        buildings[p_first].input = rr_w[-1]
        buildings[p_first].input_from_slot = 0
        p_trunk = {u: idx for idx, (u, v, _) in enumerate(p_path, p_first) if v == yh + 3}
        for rx, ridx in zip(west_xs[:-1], rr_w[:-1], strict=True):
            photons.emit_photon_tap(buildings, belt, ridx, p_trunk[rx], x=rx, y=yh, yaw=0, steps=1, merge_slot=2)
        if coat_photon:
            buildings.append(coater(west_coat, yh + 3, 270))
            output_coaters += 1
        if lens_item is not None:
            l_path = [*mouth((xh, yh), 5), (xh - 4, yh - 1, 0), (xh - 4, yh - 2, 0)]
            l_path.extend((u, yh - 3, 0) for u in range(xh - 4, last_w - 1, -1))
            l_first, _ = belt_path(buildings, belt, l_path, lens_item, True, 0, 5)
            l_trunk = {u: idx for idx, (u, v, _) in enumerate(l_path, l_first) if v == yh - 3}
            for rx, ridx in zip(west_xs, rr_w, strict=True):
                photons.emit_lens_tap(buildings, belt, sorter, ridx, l_trunk[rx], lens_item, x=rx, y=yh, yaw=0)
            if coat_lens:
                buildings.append(coater(west_coat, yh - 3, 270))

    if coated:
        box = (xh + 6, yh) if box_sp else None
        loop = ()
        if reuse and not self_sp:
            path = [*mouth((xh, yh), 7), (xh, yh - 4, 0), (xh + 4, yh - 4, 0),
                    (xh + 5, yh - 4, 0.5), (xh + 6, yh - 4, 1), (east_bus, yh - 4, 1)]
            if has_w:
                path.extend([(east_bus, yh + 4, 1), (west_bus, yh + 4, 1),
                             (west_bus, yh - 4 if coat_lens else yh + 2, 1)])
            else:
                path.append((east_bus, yh + 4 if coat_photon else yh - 2, 1))
        else:
            if self_sp:
                path = ([*mouth((xh, yh), 10), (xh + 4, yh, 0)] if reuse
                        else [(east_bus - 10, yh, 0)])
                path.extend([(east_bus - 3, yh, 0), (east_bus - 2, yh, 0.5),
                             (east_bus - 1, yh, 1), (east_bus, yh, 1)])
                loop = self_loop(east_bus, yh, 1)
            else:
                path = [(xh + 6, yh - 2, 0), (xh + 7, yh - 2, 0.5),
                        (xh + 8, yh - 2, 1), (east_bus, yh - 2, 1)]
            if coat_lens and coat_photon:
                path.extend([(east_bus, yh - 4, 1), (west_bus, yh - 4, 1), (west_bus, yh + 4, 1),
                             (east_bus, yh + 4, 1), (east_bus, yh + 2, 1)])
            elif coat_photon:
                path.append((east_bus, yh + 4, 1))
                if has_w:
                    path.extend([(west_bus, yh + 4, 1), (west_bus, yh + 2, 1)])
            else:
                path.append((east_bus, yh - 4, 1))
                if has_w:
                    path.extend([(west_bus, yh - 4, 1), (west_bus, yh - 2, 1)])
        append_supply(buildings, belt, sorter, spray.item, tuple(path), loop,
                      station=0, port=spray_port, box=box)

    _bridge_poles(buildings, band, xh, yh, coated, warp_box, self_sp)

    # Project station/receiver mouths and sorter endpoints onto the spherical band.
    origin_y = band.min_row
    snapshot = [Building(*lat_layout._VALUES(b)) for b in buildings]
    lat_layout._ports(snapshot, buildings, origin_y, band.segments)
    for b in buildings:
        if b.item in lat_layout._SORTERS:
            lat_layout._arm(b, buildings, origin_y, band.segments)
    for b in buildings:
        x2 = b.x if b.x2 is None else b.x2
        y2 = b.y if b.y2 is None else b.y2
        if not (0 <= min(b.x, x2) and max(b.x, x2) <= band.cells - 1
                and 0 <= min(b.y, y2) and max(b.y, y2) <= band.height - 1):
            raise ValueError(f"polar band {band.index}: projected building outside ring bounds")

    counts = dict(Counter(b.item for b in buildings))
    cycles = count * (Fraction(60) / recipe.seconds)
    arms = int(has_e) + int(has_w)
    row = layout.Row(band.cells, band.height, cycles, counts, buildings, (), output_coaters=output_coaters)
    return row, arms


def _spray_options(lenses: str, station: str, research: Research, policy: SprayPolicy | None,
                   auto_sources: bool) -> list[Spray | None]:
    if policy is None or not policy.tier or policy.target == "none":
        return [None]
    if policy.delivery == "belt":
        raise ValueError("polar rings require station-connected layouts with no exposed service belts")
    if lenses == "none" and policy.target == "inputs":
        raise ValueError("lens-free ray receivers have no lens input to coat")
    if lenses != "none" and policy.mode == "extra":
        raise ValueError("ray receiver lenses use speedup proliferation only, not extra products")

    deliveries: list[str] = []
    if auto_sources:
        deliveries.append(station)
        if {86, 122} <= research.recipes:
            deliveries.append("box")
    else:
        if policy.delivery not in (station, "box"):
            raise ValueError(f"polar {station.upper()} rings support {station.upper()} reuse or requester box spray delivery")
        deliveries.append(policy.delivery)

    options: list[Spray | None] = []
    if policy.target == "auto":
        options.append(None)
        if lenses == "none":
            return options
        target, mode = "inputs", "speed"
    elif lenses == "none":
        target, mode = policy.target, "off"
    elif policy.target == "outputs":
        target, mode = "outputs", "off"
    else:
        target, mode = policy.target, "speed"

    for delivery in deliveries:
        spray = Spray(policy.tier, mode, delivery, policy.self_spray, target=target)
        recipe = photons.photon_recipe(lenses, spray)
        validate_spray(recipe, spray, research)
        options.append(spray)
    return options


def _power_kw(counts: Counter[int], station: str, spray: Spray | None, sorter: Machine,
              output_coaters: int, upgrades: Upgrades) -> int:
    base = sum(_EQUIPMENT[i].kw * n for i, n in counts.items() if i in _EQUIPMENT)
    if spray is None:
        return base
    # Photons leave port 0 unstacked (1-high = 90 kW per output coater), while
    # station-fed lenses carry station_stack; Ray Receivers draw 0 kW from grid.
    extra = upgrades.spray_power_extra(
        counts, station, spray, sorter=sorter,
        output_coaters=output_coaters, output_sorter=MACHINES[2011],
    )
    return base + extra


def _max_fitting(band: PolarBand, hemisphere: str, east: tuple[int, ...], west: tuple[int, ...],
                 cap: int, max_buildings: int | None, lenses: str, spray: Spray | None,
                 station: str, warper_mode: str, belt: Machine, sorter: Machine,
                 upgrades: Upgrades) -> tuple[int, layout.Row, int] | None:
    """Largest receiver count 1..cap in `band` that fits within `max_buildings`."""
    if cap < 1:
        return None
    if max_buildings is None:
        row, arms = _build_ring(band, hemisphere, east, west, cap, lenses, spray, station,
                                warper_mode, belt, sorter, upgrades)
        return cap, row, arms
    # Building count is strictly increasing in receiver count.
    low, high = 1, cap
    best = None
    while low <= high:
        mid = (low + high) // 2
        row, arms = _build_ring(band, hemisphere, east, west, mid, lenses, spray, station,
                                warper_mode, belt, sorter, upgrades)
        if len(row.buildings) <= max_buildings:
            best = (mid, row, arms)
            low = mid + 1
        else:
            high = mid - 1
    return best


def solve(
    lenses: str,
    research: Research,
    belt: Machine,
    sorters: Machine | Sequence[Machine],
    station: str,
    *,
    hemisphere: str = "north",
    requested: Fraction | None = None,
    supplies: Mapping[int, Fraction] | None = None,
    budget: int | None = None,
    max_stations: int | None = None,
    objective: str = "buildings",
    spray_policy: SprayPolicy | None = None,
    warpers: str = "none",
    auto_sources: bool = False,
    auto_warpers: bool = False,
) -> PolarPlan:
    """Build and select the best verified poleward-first polar photon blueprint."""
    if hemisphere not in ("north", "south"):
        raise ValueError("hemisphere must be 'north' or 'south'")
    if station not in _HUB_ID:
        raise ValueError("--polar requires unlocked ILS or PLS stations")
    if warpers == "belt":
        raise ValueError("polar rings require station-connected layouts with no exposed service belts")
    if station != "ils" and warpers not in ("none", "auto"):
        raise ValueError("explicit warper delivery requires an ILS")
    if warpers == "box" and not {86, 122} <= research.recipes:
        raise ValueError("box warper delivery requires Depot Mk.I and Logistics Distributor research")
    if warpers not in warp.POLICIES:
        raise ValueError(f"invalid warper delivery: {warpers!r}")
    if max_stations is not None and max_stations < 1:
        raise ValueError("station limit must be positive")

    sorter_list = (sorters,) if isinstance(sorters, Machine) else tuple(sorters)
    if not sorter_list or any(s.kind != "sorter" for s in sorter_list):
        raise ValueError("expected at least one sorter")
    if objective != "power":
        # Outside power optimization, only the fastest sorter (highest box/self
        # spray rate) is needed; all sorters share identical 1-cell geometry.
        sorter_list = (max(sorter_list, key=lambda s: s.speed),)

    warper_mode = "none" if station != "ils" or warpers == "none" else ("box" if warpers == "box" else "ils")
    limit = research.limit
    cap_buildings = budget if limit is None else (limit if budget is None else min(budget, limit))
    ring_limit = len(POLAR_BANDS) if max_stations is None else min(len(POLAR_BANDS), max_stations)
    supply_map = dict(supplies or {})
    upgrades = research.upgrades
    full_spec = polar_spec(hemisphere, start_band=4)
    # Poleward-first order: Band 7 -> Band 6 -> Band 5 -> Band 4.
    poleward = tuple(reversed(full_spec.bands))

    spray_options = _spray_options(lenses, station, research, spray_policy, auto_sources)
    lens_item = photons.LENS_ITEMS.get(lenses)
    seen_imports: set[int] = set()
    first_error = ""
    best = None

    for spray in spray_options:
        recipe = photons.photon_recipe(lenses, spray)
        rate_per_rr, _ = photons.receiver_rate(lenses, spray)
        cycles_per_rr = Fraction(60) / recipe.seconds
        imports_per_photon: dict[int, Fraction] = {}
        if lens_item is not None:
            imports_per_photon[lens_item] = Fraction(1, 10) / rate_per_rr
        if spray is not None and spray.needs_supply(recipe):
            cans = spray.per_cycle(recipe) * cycles_per_rr / rate_per_rr
            imports_per_photon[spray.item] = imports_per_photon.get(spray.item, Fraction(0)) + cans
        seen_imports.update(imports_per_photon)

        supply_cap = min((supply_map[i] / n for i, n in imports_per_photon.items() if i in supply_map), default=None)
        if requested is not None and supply_cap is not None and requested > supply_cap:
            item = next(i for i, n in imports_per_photon.items() if i in supply_map and requested * n > supply_map[i])
            first_error = first_error or (
                f"need {imports_per_photon[item] * requested}/min of {ITEMS[item]}; supply is {supply_map[item]}/min"
            )
            continue

        for sorter in sorter_list:
            placed: list[tuple[PolarBand, int, layout.Row, int]] = []
            used_buildings = 0
            if requested is not None:
                remaining = ceil(requested / rate_per_rr)
                for band in poleward[:ring_limit]:
                    if remaining <= 0:
                        break
                    east, west, cap = _ring_capacity(band, hemisphere, lenses, spray, station,
                                                     warper_mode, belt, sorter, upgrades)
                    take = min(remaining, cap)
                    if take <= 0:
                        continue
                    row, arms = _build_ring(band, hemisphere, east, west, take, lenses, spray,
                                            station, warper_mode, belt, sorter, upgrades)
                    used_buildings += len(row.buildings)
                    if cap_buildings is not None and used_buildings > cap_buildings:
                        first_error = first_error or "polar rings exceed building budget or research limit"
                        remaining = 1
                        break
                    placed.append((band, take, row, arms))
                    remaining -= take
                if remaining > 0:
                    first_error = first_error or "target exceeds polar ring capacity within station and budget limits"
                    continue
                achieved = requested
            else:
                rr_limit = ceil(supply_cap / rate_per_rr) if supply_cap is not None else None
                total_rr = 0
                for band in poleward[:ring_limit]:
                    east, west, cap = _ring_capacity(band, hemisphere, lenses, spray, station,
                                                     warper_mode, belt, sorter, upgrades)
                    if rr_limit is not None:
                        cap = min(cap, rr_limit - total_rr)
                    if cap <= 0:
                        break
                    room = None if cap_buildings is None else cap_buildings - used_buildings
                    if room is not None and room <= 0:
                        break
                    fit = _max_fitting(band, hemisphere, east, west, cap, room, lenses, spray,
                                       station, warper_mode, belt, sorter, upgrades)
                    if fit is None:
                        break
                    take, row, arms = fit
                    placed.append((band, take, row, arms))
                    used_buildings += len(row.buildings)
                    total_rr += take
                    if take < cap:
                        break  # budget bound reached; don't skip to another band
                if not placed:
                    first_error = first_error or "no polar ring fits within building budget or research limit"
                    continue
                achieved = total_rr * rate_per_rr
                if supply_cap is not None:
                    achieved = min(achieved, supply_cap)

            # Trim unused equatorward rings and verify cross-band hub chords.
            start_band = min(b.index for b, _, _, _ in placed)
            spec = polar_spec(hemisphere, start_band=start_band)
            by_index = {b.index: i for i, b in enumerate(spec.bands)}
            placed.sort(key=lambda entry: entry[0].index)
            hubs = [
                (_HUB_ID[station], _HUB_X[b.index], b.min_row + _HUB_Y[hemisphere][b.index], b.segments)
                for b, _, _, _ in placed
            ]
            if any(not lat_layout.hubs_clear(hubs[i], hubs[j])
                   for i in range(len(hubs)) for j in range(i + 1, len(hubs))):
                first_error = first_error or "polar ring stations fail cross-band spherical clearance"
                continue

            delivery = spray.delivery if (spray is not None and spray.needs_supply(recipe)) else None
            rings = tuple(
                PolarRing(by_index[b.index], 0, 0, row, take, arms, delivery=delivery,
                          sorter=sorter, planet_band=b.index)
                for b, take, row, arms in placed
            )
            totals = Counter()
            out_coaters = 0
            for r in rings:
                totals.update(r.row.counts)
                out_coaters += r.row.output_coaters
            buildings = totals.total()
            footprint = sum(r.row.width * r.row.height for r in rings)
            power = _power_kw(totals, station, spray, sorter, out_coaters, upgrades)

            feeds = NO_FEEDS
            if auto_sources and objective == "throughput" and delivery is not None:
                feeds = SprayFeeds(reused=len(rings)) if delivery == station else SprayFeeds(boxes=len(rings))

            if objective == "throughput":
                key = (-achieved, feeds, footprint, buildings, power)
            elif objective == "power":
                key = (-achieved, power, buildings, footprint)
            elif objective == "footprint":
                key = (-achieved, footprint, buildings, power)
            else:
                key = (-achieved, buildings, footprint, power)

            stage = Stage(recipe, achieved / recipe.outputs[_PHOTON], spray)
            plan = PolarPlan(spec, achieved, stage, rings, feeds if feeds.total else None, 0)
            if best is None or key < best[0]:
                best = key, plan

    unused = supply_map.keys() - seen_imports
    if unused:
        raise ValueError(f"{ITEMS[min(unused)]} is not an external input at this depth")
    if best is None:
        raise ValueError(first_error or "no feasible polar ring layout found")
    return best[1]
