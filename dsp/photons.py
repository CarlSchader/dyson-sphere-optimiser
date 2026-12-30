"""Vanilla Ray Receiver Critical Photon physics, helpers, and standard rows.

Ray Receivers (2208) draw power from the Dyson Sphere rather than the local
electric grid (0 kW working draw, no proliferator power penalty) and act as
power nodes themselves (10.5 m cover radius, 22.5 m link distance).
Photons leave port 0 unstacked (1-high); lenses enter port 1 at a fixed
0.1/min per receiver regardless of proliferation, which applies speedup only.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import atan2, degrees
from typing import NamedTuple

from . import layout
from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine, Recipe, Research
from .codec import Building
from .delivery import Delivery, delivery
from .proliferation import Spray
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import Point, belt_path, coater, emit_belt

RAY_RECEIVER = Machine(2208, 73, "receiver", Fraction(1), 0)
LENS_MODES = ("auto", "graviton", "none", "dark-fog")
LENS_ITEMS = {"graviton": 1209, "dark-fog": 1211}
PORT_OFFSET = 1.1209  # 1.41 m / GRID_METRES: native port 0/1 offset at yaw 0

_PHOTON = 1208
_STATION_ID = {"pls": 2103, "ils": 2104}
_TOWER = MACHINES[2201]
_LENS_NAMES = {
    "none": "Critical Photon (Ray Receiver)",
    "graviton": "Critical Photon (Graviton Lens)",
    "dark-fog": "Critical Photon (Dark Fog Lens)",
}
_PORT_DIRS = ((0, 1), (1, 0), (0, -1), (-1, 0))


@dataclass(frozen=True)
class Photons:
    """Critical Photon generation summary attached to a photon Result."""

    lenses: str                      # resolved mode: "none", "graviton", or "dark-fog"
    lens_item: int | None            # None, 1209, or 1211
    receivers: int                   # total Ray Receivers across all stamps/repeats
    rate_per_receiver: Fraction      # Critical Photons/min per receiver
    dyson_mw_per_receiver: Fraction  # Dyson Sphere MW received per receiver (100% continuous)
    dyson_mw: Fraction               # total Dyson Sphere MW received
    lens_rate: Fraction              # total lenses/min consumed (0 when lenses == "none")


def resolve_lenses(lenses: str, research: Research) -> str:
    """Validate unlocks and resolve 'auto' to 'graviton' (if unlocked) or 'none'."""
    if not isinstance(lenses, str) or lenses not in LENS_MODES:
        raise ValueError(f"lenses must be one of: {', '.join(LENS_MODES)}")
    if not isinstance(research, Research):
        raise ValueError("expected a Research profile")
    if 72 not in research.recipes:
        raise ValueError("Critical Photon generation requires Ray Receiver research (recipe 72)")
    if 74 not in research.recipes:
        raise ValueError("Critical Photon generation requires Dirac Inversion Mechanism research (recipe 74)")
    if lenses == "auto":
        return "graviton" if 101 in research.recipes else "none"
    if lenses == "graviton" and 101 not in research.recipes:
        raise ValueError("Graviton Lens is locked by research (recipe 101)")
    if lenses == "dark-fog" and 162 not in research.recipes:
        raise ValueError("Dark Fog Lens is locked by research (recipe 162)")
    return lenses


def receiver_rate(lenses: str, spray: Spray | None = None) -> tuple[Fraction, Fraction]:
    """Return (photons/min, dyson_mw) per receiver at 100% continuous receiving."""
    if not isinstance(lenses, str) or lenses not in ("none", "graviton", "dark-fog"):
        raise ValueError("expected resolved lens mode 'none', 'graviton', or 'dark-fog'")
    if spray is not None:
        if not isinstance(spray, Spray):
            raise ValueError("Expected a concrete Spray policy")
        if lenses == "none":
            if spray.target == "inputs":
                raise ValueError("lens-free ray receivers have no lens input to coat")
        elif spray.mode == "extra":
            raise ValueError("ray receiver lenses use speedup proliferation only, not extra products")
    if lenses == "none":
        return Fraction(6), Fraction(120)
    base_photons, base_mw = (12, 240) if lenses == "graviton" else (24, 480)
    # Only coating lenses with speedup accelerates photon collection; painting
    # outgoing photons alone leaves receiver rate and Dyson draw at 1x.
    mult = (spray.speed_factor
            if spray is not None and spray.mode == "speed" and spray.target != "outputs"
            else Fraction(1))
    return Fraction(base_photons) * mult, Fraction(base_mw) * mult


def photon_recipe(lenses: str, spray: Spray | None = None) -> Recipe:
    """Synthetic recipe for Critical Photon generation via Ray Receivers.

    Lensed receivers use a 600-second cycle (1 lens per 10 min) with the
    speedup multiplier baked into outputs[1208], so per-receiver cycles/min is
    always 60 / recipe.seconds without multiplying by spray.speed_factor again.
    """
    photons_per_min, _ = receiver_rate(lenses, spray)
    if lenses == "none":
        return Recipe(
            id=0, kind="receiver", seconds=Fraction(10),
            inputs={}, outputs={_PHOTON: 1}, name=_LENS_NAMES[lenses], productive=False,
        )
    # 10-minute cycle yields exact integer photons for all proliferator tiers
    # (120/150/180/240 for graviton, 240/300/360/480 for dark-fog).
    per_cycle = photons_per_min * 10
    assert per_cycle.denominator == 1
    return Recipe(
        id=0, kind="receiver", seconds=Fraction(600),
        inputs={LENS_ITEMS[lenses]: 1}, outputs={_PHOTON: int(per_cycle)},
        name=_LENS_NAMES[lenses], productive=False,
    )


def receiver_building(x: float, y: float, yaw: float = 0) -> Building:
    """One Ray Receiver configured for Critical Photon generation (params=(1208,))."""
    return Building(RAY_RECEIVER.id, RAY_RECEIVER.model, x, y, yaw=yaw, params=(_PHOTON,))


def port_dir(yaw: int, port: int) -> tuple[int, int]:
    """Cardinal outward unit direction for port 0 (output) or port 1 (input)."""
    if port not in (0, 1):
        raise ValueError("Ray Receiver port must be 0 (output) or 1 (input)")
    turns = round(yaw / 90) % 4
    return _PORT_DIRS[(turns + 2 * port) % 4]


def port_pos(x: float, y: float, yaw: int, port: int) -> Point:
    """Equatorial belt-mouth position for port 0 (photons) or port 1 (lenses)."""
    dx, dy = port_dir(yaw, port)
    return x + dx * PORT_OFFSET, y + dy * PORT_OFFSET, 0


def emit_photon_tap(
    buildings: list[Building], belt: Machine, rr_idx: int, trunk_idx: int, *,
    x: float, y: float, yaw: int = 0, steps: int = 1, merge_slot: int = 2,
) -> int:
    """Emit port-0 output nodes from a Ray Receiver and T-merge into trunk_idx."""
    if type(steps) is not int or steps < 1 or merge_slot not in (1, 2, 3):
        raise ValueError("photon tap needs positive grid steps and belt merge slot 1..3")
    dx, dy = port_dir(yaw, 0)
    points = [port_pos(x, y, yaw, 0)]
    points.extend((x + dx * d, y + dy * d, 0) for d in range(2, 2 + steps))
    first = emit_belt(buildings, belt, points)
    buildings[first].input = rr_idx
    buildings[first].input_from_slot = 0
    buildings[first].params = (_PHOTON, 0)
    buildings[-1].output = trunk_idx
    buildings[-1].output_to_slot = merge_slot
    return first


def emit_lens_tap(
    buildings: list[Building], belt: Machine, sorter: Machine, rr_idx: int,
    trunk_idx: int, lens_item: int, *, x: float, y: float, yaw: int = 0,
) -> int:
    """Emit a 2-node port-1 lens stub and a 1-cell belt-to-belt filtered sorter."""
    dx, dy = port_dir(yaw, 1)
    stub_head = (x + dx * 2, y + dy * 2, 0)
    stub = emit_belt(buildings, belt, [stub_head, port_pos(x, y, yaw, 1)])
    buildings[stub + 1].output = rr_idx
    buildings[stub + 1].output_to_slot = 1
    src = buildings[trunk_idx]
    syaw = degrees(atan2(stub_head[0] - src.x, stub_head[1] - src.y)) % 360
    buildings.append(Building(
        sorter.id, sorter.model, src.x, src.y, 0, syaw, stub_head[0], stub_head[1], 0, syaw,
        input=trunk_idx, output=stub, input_from_slot=-1, input_to_slot=1,
        output_to_slot=-1, filter_id=lens_item, params=(1,),
    ))
    return stub


def _infer_lenses(recipe: Recipe, lenses: str | None) -> str:
    if not isinstance(recipe, Recipe) or recipe.id != 0 or recipe.kind != "receiver":
        raise ValueError("expected a Ray Receiver photon recipe")
    if set(recipe.outputs) != {_PHOTON} or recipe.outputs[_PHOTON] <= 0 or recipe.seconds <= 0:
        raise ValueError("photon recipe must output Critical Photons only")
    if not recipe.inputs:
        inferred = "none"
    elif recipe.inputs == {1209: 1}:
        inferred = "graviton"
    elif recipe.inputs == {1211: 1}:
        inferred = "dark-fog"
    else:
        raise ValueError("photon recipe inputs must be empty or one lens item")
    if lenses is not None and lenses != inferred:
        raise ValueError(f"photon recipe lenses ({inferred}) do not match lenses={lenses!r}")
    return inferred


def _coats(recipe: Recipe, spray: Spray | None) -> tuple[bool, bool, bool]:
    if spray is None:
        return False, False, False
    lens = next(iter(recipe.inputs), None)
    coat_lens = lens is not None and spray.coats(recipe, lens, demand=True)
    coat_photon = spray.coats(recipe, _PHOTON, demand=False)
    return coat_lens or coat_photon, coat_lens, coat_photon


class _Plan(NamedTuple):
    score: layout.Estimate
    lenses: str
    pitch: int
    y: int
    start: int
    stations: tuple[int, ...]
    towers: tuple[tuple[int, int], ...]
    photon_lead: tuple[Point, ...]
    lens_lead: tuple[Point, ...]
    run_start: int
    source: Delivery | None
    reuse: bool
    coat_lens: bool
    coat_photon: bool


def _plan(recipe, belt, sorter, station, count, lenses, spray, upgrades, pitch) -> _Plan:
    if type(count) is not int or not 1 <= count <= layout.MAX_COUNT:
        raise ValueError(f"row size must be between 1 and {layout.MAX_COUNT}")
    if station != "none" and station not in _STATION_ID:
        raise ValueError(f"unknown station: {station}")
    if type(pitch) is not int or pitch not in (8, 9, 10):
        raise ValueError("receiver pitch must be 8, 9, or 10")
    if (not isinstance(belt, Machine) or belt.kind != "belt"
            or not isinstance(sorter, Machine) or sorter.kind != "sorter"):
        raise ValueError("a belt and sorter tier are required")
    if not isinstance(upgrades, Upgrades):
        raise ValueError("expected an Upgrades profile")

    resolved = _infer_lenses(recipe, lenses)
    photons_per_min, _ = receiver_rate(resolved, spray)
    cycles_per_rec = Fraction(60) / recipe.seconds
    if cycles_per_rec * recipe.outputs[_PHOTON] != photons_per_min:
        raise ValueError("photon recipe output rate does not match lens and spray policy")
    coated, coat_lens, coat_photon = _coats(recipe, spray)

    lens_item = LENS_ITEMS.get(resolved)
    hub = station != "none"
    stations = (5,) if hub else ()
    if hub:
        start = 21 if coated else 16
        y = 0 if coated else STATION_PITCH[station] // 2
        # One bridge Tesla tower covers the hub (and coaters when sprayed)
        # and links to the first Ray Receiver; receivers link themselves.
        towers = ((11, y),)
        _, photon_turns = layout._lead(1, 1, 1, 3)
        photon_lead = tuple((5 + u, y + v, z) for u, v, z in photon_turns)
        if lens_item is not None:
            _, lens_turns = layout._lead(-1, 1, 1, 3)
            lens_lead = tuple((5 + u, y + v, z) for u, v, z in lens_turns)
        else:
            lens_lead = ()
        run_start = int(photon_lead[-1][0]) + 1
    else:
        start = 9 if coated else 4
        y = 0 if coated else 4
        towers = ()
        photon_lead = ()
        lens_lead = ()
        run_start = 0

    last_x = start + pitch * (count - 1)
    # Dish overhang reaches 4 cells beyond centre; +5 leaves a clear margin
    # against adjacent copies' stations or dishes even under compression.
    width = max(STATION_PITCH[station] if hub else pitch * count, last_x + 5)
    height = STATION_PITCH[station] if hub else 9

    # Output belt carries unstacked 1-high Critical Photons; station inputs
    # can stack lenses. Each receiver consumes 0.1 lenses/min via a 1-cell arm.
    per_rec = cycles_per_rec
    shared = Fraction(60) * belt.speed / recipe.outputs[_PHOTON]
    if lens_item is not None:
        per_rec = min(per_rec, 60 * upgrades.sorter_rate(sorter, 1, station, True) / recipe.inputs[lens_item])
        shared = min(shared, 60 * upgrades.belt_rate(belt, sorter, station, True) / recipe.inputs[lens_item])

    run_len = last_x - run_start + 1
    belt_count = len(photon_lead) + run_len + 2 * count
    if lens_item is not None:
        belt_count += len(lens_lead) + run_len + 2 * count

    counts = {RAY_RECEIVER.id: count, belt.id: belt_count}
    if lens_item is not None:
        counts[sorter.id] = count
    if towers:
        counts[_TOWER.id] = len(towers)
    if stations:
        counts[_STATION_ID[station]] = len(stations)

    source, reuse = None, False
    if coated:
        bus_x = 14 if hub else 2
        ys = []
        if coat_photon:
            ys.append(3)
        if coat_lens:
            ys.append(-3)
        west_items = {_PHOTON} | ({lens_item} if lens_item is not None else set())
        reuse = station == spray.delivery and len(west_items | {spray.item}) <= STATION_SLOTS[station]
        power_nodes = towers or ((start, 0),)
        source = delivery(
            spray, belt, sorter, station=station, stations=stations, reuse=reuse,
            buses=((bus_x, min(ys), max(ys)),), towers=power_nodes, width=width, upgrades=upgrades,
            cargo_top=3,  # photon return, even when only the lenses are painted
        )
        shared = min(shared, source.max_rate / spray.per_cycle(recipe))
        counts[2313] = int(coat_photon) + int(coat_lens)
        for item, n in source.counts.items():
            counts[item] = counts.get(item, 0) + n
        width, height = source.right - source.left, source.top - source.bottom

    score = layout.Estimate(
        width, height, min(count * per_rec, shared), counts,
        output_coaters=int(coat_photon),
    )
    return _Plan(
        score, resolved, pitch, y, start, stations, towers,
        photon_lead, lens_lead, run_start, source, reuse, coat_lens, coat_photon,
    )


def row_estimate(
    recipe: Recipe, belt: Machine, sorter: Machine, station: str, count: int, *,
    lenses: str | None = None, spray: Spray | None = None,
    upgrades: Upgrades = Upgrades(), pitch: int = 8,
) -> layout.Estimate:
    """Price one straight Ray Receiver row without materializing its belts."""
    return _plan(recipe, belt, sorter, station, count, lenses, spray, upgrades, pitch).score


def row(
    recipe: Recipe, belt: Machine, sorter: Machine, station: str, count: int, *,
    lenses: str | None = None, spray: Spray | None = None,
    upgrades: Upgrades = Upgrades(), pitch: int = 8,
) -> layout.Row:
    """Materialize a straight Ray Receiver photon row with optional lenses and spray."""
    plan = _plan(recipe, belt, sorter, station, count, lenses, spray, upgrades, pitch)
    score, resolved, y = plan.score, plan.lenses, plan.y
    lens_item = LENS_ITEMS.get(resolved)
    left, bottom = (plan.source.left, plan.source.bottom) if plan.source else (0, 0)
    xs = tuple(plan.start + plan.pitch * i for i in range(count))

    buildings: list[Building] = []
    ports: list[str] = []
    if plan.stations:
        hub = MACHINES[_STATION_ID[station]]
        demand = [lens_item] if lens_item is not None else []
        bindings = {11: 0}
        if lens_item is not None:
            bindings[9] = lens_item
        if plan.reuse:
            if spray.item not in demand:
                demand.append(spray.item)
            bindings[2] = spray.item
        settings = station_params(station, demand, [_PHOTON], bindings, output_stack=upgrades.station_stack)
        buildings.append(Building(hub.id, hub.model, plan.stations[0], y, params=settings))
    for tx, ty in plan.towers:
        buildings.append(Building(_TOWER.id, _TOWER.model, tx, ty))

    rr_first = len(buildings)
    for rx in xs:
        buildings.append(receiver_building(rx, y, 0))

    # Photon return trunk runs west along y + 3. The easternmost receiver
    # initiates the trunk from port 0; earlier receivers T-merge via slot 2.
    last_x = xs[-1]
    photon_path = [port_pos(last_x, y, 0, 0), (last_x, y + 2, 0)]
    photon_path.extend((u, y + 3, 0) for u in range(last_x, plan.run_start - 1, -1))
    photon_path.extend(reversed(plan.photon_lead))
    p_first, p_edge = belt_path(
        buildings, belt, photon_path, _PHOTON, False,
        0 if plan.stations else -1, 11 if plan.stations else -1,
    )
    buildings[p_first].input = rr_first + count - 1
    buildings[p_first].input_from_slot = 0
    if not plan.stations:
        ports.append(f"west output ({p_edge.x - left},{p_edge.y - bottom}): {ITEMS[_PHOTON]} [{_PHOTON}]")
    if plan.coat_photon:
        bus_x = 14 if plan.stations else 2
        buildings.append(coater(bus_x + 1, y + 3, 90))
    trunk_y = y + 3
    p_trunk = {u: idx for idx, (u, v, _) in enumerate(photon_path, p_first) if v == trunk_y}
    for i in range(count - 1):
        emit_photon_tap(buildings, belt, rr_first + i, p_trunk[xs[i]], x=xs[i], y=y, yaw=0, steps=1, merge_slot=2)

    # Lens feed trunk runs east along y - 3, branching via 1-cell N/S sorters.
    if lens_item is not None:
        lens_path = list(plan.lens_lead)
        lens_path.extend((u, y - 3, 0) for u in range(plan.run_start, last_x + 1))
        l_first, l_edge = belt_path(
            buildings, belt, lens_path, lens_item, True,
            0 if plan.stations else -1, 9 if plan.stations else -1,
        )
        if not plan.stations:
            ports.append(f"west input ({l_edge.x - left},{l_edge.y - bottom}): {ITEMS[lens_item]} [{lens_item}]")
        if plan.coat_lens:
            bus_x = 14 if plan.stations else 2
            buildings.append(coater(bus_x + 1, y - 3, 90))
        l_trunk = {u: idx for idx, (u, v, _) in enumerate(lens_path, l_first) if v == y - 3}
        for i, rx in enumerate(xs):
            emit_lens_tap(buildings, belt, sorter, rr_first + i, l_trunk[rx], lens_item, x=rx, y=y, yaw=0)

    if plan.source:
        plan.source.append_to(buildings)
        ports.extend(plan.source.ports)
        for b in buildings:
            b.x -= left
            b.y -= bottom
            if b.x2 is not None:
                b.x2 -= left
            if b.y2 is not None:
                b.y2 -= bottom

    return layout.Row(
        score.width, score.height, score.capacity, score.counts,
        buildings, tuple(ports), output_coaters=score.output_coaters,
    )
