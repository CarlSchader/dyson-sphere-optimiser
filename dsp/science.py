"""Vanilla research-mode Matrix Lab physics, validation, and standard rows.

In research mode both Matrix Lab (2901) and Self-evolution Lab (2902) run at
the same 1x research speed: 60 * (1 + research_speed) Hash/s per lab.
Proliferation grants extra hashes (and draws extra lab power) without changing
the matrix consumption rate per lab; forceAcceleration stays 0 on every layer.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import NamedTuple

from . import layout
from ._row_rates import Limits
from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine, Recipe, Research, _key, item_id
from .codec import Building
from .delivery import Delivery, delivery
from .proliferation import Spray
from .upgrades import Upgrades
from .wiring import coater

COLORED_MATRICES = (6001, 6002, 6003, 6004, 6005)
MATRICES = (*COLORED_MATRICES, 6006)
DEFAULT_HASHES_PER_MATRIX = 900

_COLOR_ALIASES = {
    "blue": 6001, "red": 6002, "yellow": 6003,
    "purple": 6004, "green": 6005, "white": 6006,
}
_COLOR_NAMES = {
    6001: "Blue", 6002: "Red", 6003: "Yellow",
    6004: "Purple", 6005: "Green", 6006: "White",
}
_NUMBER = re.compile(r"(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)")
_STATION_ID = {"pls": 2103, "ils": 2104}
_TOWER = MACHINES[2201]


@dataclass(frozen=True)
class Science:
    """Research-mode summary attached to a science-consuming Result."""

    matrices: tuple[int, ...]
    research_speed: int
    hashes_per_matrix: Fraction
    base_hash_rate: Fraction  # Hash/min without proliferation extra-hash bonus
    hash_rate: Fraction       # Effective Hash/min including proliferation extra-hash bonus

    @property
    def base_hash_per_sec(self) -> Fraction:
        return self.base_hash_rate / 60

    @property
    def hash_per_sec(self) -> Fraction:
        return self.hash_rate / 60


def _matrix_id(value: str | int) -> int:
    if isinstance(value, str):
        token = value.strip()
        if not token:
            raise ValueError("matrix name cannot be empty")
        found = _COLOR_ALIASES.get(_key(token))
        mid = item_id(token) if found is None else found
    elif type(value) is int:
        mid = item_id(value)
    else:
        raise ValueError(f"invalid science matrix: {value!r}")
    if mid not in MATRICES:
        raise ValueError(f"{ITEMS[mid]} [{mid}] is not a science matrix")
    return mid


def parse_matrices(matrices: Iterable[str | int] | str | int | None = None) -> tuple[int, ...]:
    """Resolve matrix names, color aliases, or IDs into canonical ID order."""
    if matrices is None:
        return (6006,)
    if isinstance(matrices, str):
        raw: Iterable[str | int] = [matrices]
    elif type(matrices) is int:
        raw = (matrices,)
    elif isinstance(matrices, Iterable) and not isinstance(matrices, (bytes, bytearray)):
        raw = matrices
    else:
        raise ValueError("matrices must be a matrix name, ID, or collection of matrices")

    seen: set[int] = set()
    for entry in raw:
        if isinstance(entry, str):
            parts = [part.strip() for part in entry.split(",")]
            if any(not part for part in parts):
                raise ValueError("matrix name cannot be empty")
            for part in parts:
                seen.add(_matrix_id(part))
        else:
            seen.add(_matrix_id(entry))
    if not seen:
        raise ValueError("at least one science matrix is required")
    if 6006 in seen and len(seen) > 1:
        raise ValueError("Universe Matrix (white) cannot be combined with colored matrices")
    return tuple(sorted(seen))


def default_research_speed(research: Research) -> int:
    """Default Research Speed level: 3 once Information Matrix is unlocked, else 0."""
    if not isinstance(research, Research):
        raise ValueError("expected a Research profile")
    return 3 if 55 in research.recipes else 0


def validate_research_speed(level: int) -> int:
    """Validate a non-negative integer Research Speed upgrade level."""
    if type(level) is not int or level < 0 or level.bit_length() > 256:
        raise ValueError("research_speed must be a non-negative integer within 256 bits")
    return level


def parse_hashes_per_matrix(value: str | int | float | Fraction) -> Fraction:
    """Parse a positive finite hashes-per-matrix cost within 256 bits."""
    if type(value) is int or isinstance(value, Fraction):
        number = Fraction(value)
    elif isinstance(value, (str, float)):
        text = str(value).strip()
        if len(text) > 80 or not _NUMBER.fullmatch(text):
            raise ValueError("hashes_per_matrix must be a positive number or fraction, e.g. 900")
        try:
            number = Fraction(text)
        except ZeroDivisionError:
            raise ValueError("hashes_per_matrix denominator cannot be zero") from None
    else:
        raise ValueError("hashes_per_matrix must be a positive number")
    if number <= 0 or max(number.numerator.bit_length(), number.denominator.bit_length()) > 256:
        raise ValueError("hashes_per_matrix must be positive and fit in a 256-bit fraction")
    return number


def research_recipe(
    matrices: Iterable[str | int] | str | int | None = None,
    research_speed: int = 0,
    hashes_per_matrix: str | int | float | Fraction = DEFAULT_HASHES_PER_MATRIX,
) -> Recipe:
    """Synthetic research-mode recipe consumed at 1x speed by any lab tier."""
    ids = parse_matrices(matrices)
    level = validate_research_speed(research_speed)
    hpm = parse_hashes_per_matrix(hashes_per_matrix)
    if len(ids) == 1:
        name = f"{ITEMS[ids[0]]} research"
    else:
        name = f"{'+'.join(_COLOR_NAMES[m] for m in ids)} Matrix research"
    return Recipe(
        id=0, kind="lab", seconds=hpm / (60 * (1 + level)),
        inputs=dict.fromkeys(ids, 1), outputs={}, name=name, productive=True,
    )


def lab_facility(machine: Machine, x: int, y: int, yaw: int = 0) -> Building:
    """One native research-mode lab layer: recipe 0, mode 2, forceAcceleration 0."""
    if not isinstance(machine, Machine) or machine.kind != "lab":
        raise ValueError("research-mode facility requires a matrix lab")
    return Building(
        machine.id, machine.model, x, y, yaw=yaw, recipe=0,
        output_from_slot=15, input_from_slot=15,
        output_to_slot=14, input_to_slot=14,
        params=(2, 0),
    )


def _validate_recipe(recipe: Recipe) -> None:
    if (not isinstance(recipe, Recipe) or recipe.id != 0 or recipe.kind != "lab"
            or recipe.outputs or not 1 <= len(recipe.inputs) <= 5 or recipe.seconds <= 0):
        raise ValueError("expected a research-mode lab recipe with 1 to 5 matrix inputs and no outputs")
    if any(type(i) is not int or i not in MATRICES or q <= 0 for i, q in recipe.inputs.items()):
        raise ValueError("research-mode recipe inputs must be positive science matrix quantities")
    if 6006 in recipe.inputs and len(recipe.inputs) > 1:
        raise ValueError("Universe Matrix (white) cannot be combined with colored matrices")


def _validate_spray(recipe: Recipe, spray: Spray | None) -> bool:
    if spray is None:
        return False
    if not isinstance(spray, Spray):
        raise ValueError("Expected a concrete Spray policy")
    if spray.mode == "speed":
        raise ValueError("research-mode labs support extra-hash proliferation only, not speedup")
    if spray.target == "outputs":
        raise ValueError("research-mode labs have no outputs to coat")
    return spray.target in ("inputs", "both") and any(
        spray.coats(recipe, item, demand=True) for item in recipe.inputs
    )


def _supply(shape, recipe, items, station, belt, sorter, spray, upgrades):
    buses = []
    for end in (0, 1):
        ys = [lane.y for item, lane in zip(items, shape.lanes, strict=True)
              if lane.station == end and spray.coats(recipe, item, demand=True)]
        if ys:
            if end and not buses:
                buses.append((layout._bus_x(shape, 0), 0, 0))
            buses.append((layout._bus_x(shape, end), min(ys), max(ys)))
    west = {item for item, lane in zip(items, shape.lanes, strict=True) if lane.station == 0}
    reuse = station == spray.delivery and len(west | {spray.item}) <= STATION_SLOTS[station]
    source = delivery(
        spray, belt, sorter, station=station, stations=shape.stations,
        reuse=reuse, buses=tuple(buses), towers=shape.towers, width=shape.width,
        upgrades=upgrades,
    )
    return source, reuse


class _Design(NamedTuple):
    score: layout.Estimate
    shape: layout._Geometry
    items: tuple[int, ...]
    source: Delivery | None
    reuse: bool
    limits: Limits


def _plan(recipe, machine, belt, sorter, station, count, spray, upgrades, lab_layers) -> _Design:
    if type(count) is not int or not 1 <= count <= layout.MAX_COUNT:
        raise ValueError(f"row size must be between 1 and {layout.MAX_COUNT}")
    if station != "none" and station not in _STATION_ID:
        raise ValueError(f"unknown station: {station}")
    _validate_recipe(recipe)
    if not isinstance(machine, Machine) or machine.kind != "lab":
        raise ValueError("research rows require a matrix lab")
    if (not isinstance(belt, Machine) or belt.kind != "belt"
            or not isinstance(sorter, Machine) or sorter.kind != "sorter"):
        raise ValueError("a belt and sorter tier are required")
    if not isinstance(upgrades, Upgrades):
        raise ValueError("expected an Upgrades profile")
    if lab_layers is not None:
        if not isinstance(lab_layers, tuple) or len(lab_layers) != count:
            raise ValueError("lab_layers needs one height per lab base")
        if any(type(h) is not int or not 1 <= h <= upgrades.lab_cap for h in lab_layers):
            raise ValueError(f"lab heights must be between 1 and {upgrades.lab_cap}")

    coated = _validate_spray(recipe, spray)
    items = tuple(sorted(recipe.inputs, key=recipe.inputs.get, reverse=True))
    shape = layout._geometry("lab", len(items), station, count, coated, False)
    per_base = min(
        60 * upgrades.sorter_rate(sorter, lane.reach, station, True) / recipe.inputs[item]
        for item, lane in zip(items, shape.lanes, strict=True)
    )
    belt_rate = 60 * upgrades.belt_rate(belt, sorter, station, True)
    shared = min(belt_rate / recipe.inputs[item] for item in items)

    installed = sum(lab_layers) if lab_layers is not None else count
    counts = {
        machine.id: installed,
        sorter.id: count * len(items),
        _TOWER.id: len(shape.towers),
        belt.id: sum(len(lane.lead) + len(lane.run) for lane in shape.lanes),
    }
    if shape.stations:
        counts[_STATION_ID[station]] = len(shape.stations)
    width, height = shape.width, shape.height
    source, reuse = None, False
    if coated:
        source, reuse = _supply(shape, recipe, items, station, belt, sorter, spray, upgrades)
        shared = min(shared, source.max_rate / spray.per_cycle(recipe))
        counts[2313] = sum(1 for item in items if spray.coats(recipe, item, demand=True))
        for item, n in source.counts.items():
            counts[item] = counts.get(item, 0) + n
        width, height = source.right - source.left, source.top - source.bottom

    # Both lab tiers consume matrices at the same 1x research speed; spray
    # adds bonus hashes rather than accelerating matrix consumption.
    limits = Limits(Fraction(60) / recipe.seconds, per_base, shared)
    score = layout.Estimate(width, height, limits.capacity(count, lab_layers), counts, output_coaters=0)
    return _Design(score, shape, items, source, reuse, limits)


def row_options(
    recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, station: str, count: int,
    *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(), max_lab_height: int | None = None,
) -> Iterator[tuple[tuple[int, ...], layout.Estimate]]:
    """Yield balanced research-lab stacks and scores for one ground-row width."""
    if not isinstance(upgrades, Upgrades):
        raise ValueError("expected an Upgrades profile")
    cap = upgrades.lab_cap if max_lab_height is None else max_lab_height
    if type(cap) is not int or not 1 <= cap <= upgrades.lab_cap:
        raise ValueError(f"maximum lab height must be between 1 and {upgrades.lab_cap}")
    design = _plan(recipe, machine, belt, sorter, station, count, spray, upgrades, None)
    for layers, rate in design.limits.stacks(count, cap):
        bill = design.score.counts | {machine.id: sum(layers)}
        yield layers, replace(design.score, capacity=rate, counts=bill)


def row(
    recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
    station: str, count: int, *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
    lab_layers: tuple[int, ...] | None = None,
) -> layout.Row:
    """Materialize a standard research-mode lab row with 1 to 5 input belts."""
    score, shape, items, source, reuse, _ = _plan(
        recipe, machine, belt, sorter, station, count, spray, upgrades, lab_layers,
    )
    left, bottom = (source.left, source.bottom) if source else (0, 0)
    buildings: list[Building] = []
    ports: list[str] = []
    for i, x in enumerate(shape.stations):
        hub = MACHINES[_STATION_ID[station]]
        served = {item: lane.port for item, lane in zip(items, shape.lanes, strict=True) if lane.station == i}
        demand = list(served)
        bindings = {port: item for item, port in served.items()}
        if i == 0 and reuse:
            if spray.item not in demand:
                demand.append(spray.item)
            bindings[2] = spray.item
        settings = layout.station_params(station, demand, [], bindings, output_stack=upgrades.station_stack)
        buildings.append(Building(hub.id, hub.model, x, shape.y, params=settings))
    for x, y in shape.towers:
        buildings.append(Building(_TOWER.id, _TOWER.model, x, y))
    first = len(buildings)
    yaw = layout._FRAMES["lab"].yaw
    for x in shape.machines:
        buildings.append(lab_facility(machine, x, shape.y, yaw))
    if lab_layers is not None:
        for base, height in enumerate(lab_layers, first):
            below = base
            for level in range(1, height):
                buildings.append(replace(buildings[base], z=3 * level, input=below))
                below = len(buildings) - 1
    for item, lane in zip(items, shape.lanes, strict=True):
        paint = source is not None and spray.coats(recipe, item, demand=True)
        indices, edge = layout._belt(buildings, belt, lane, item, True)
        if not shape.stations:
            side = "west" if edge.x == 0 else "east"
            ports.append(f"{side} input ({edge.x - left},{edge.y - bottom}): {ITEMS[item]} [{item}]")
        if paint:
            sign = -1 if lane.station else 1
            x = layout._bus_x(shape, lane.station) + sign
            buildings.append(coater(x, lane.y, 90 if sign > 0 else 270))
        for i, x in enumerate(shape.machines):
            buildings.append(layout._arm(sorter, lane, first + i, indices, x, shape.y, True, item))
    if source:
        source.append_to(buildings)
        ports.extend(source.ports)
        for b in buildings:
            b.x -= left
            b.y -= bottom
            if b.x2 is not None:
                b.x2 -= left
            if b.y2 is not None:
                b.y2 -= bottom
    return layout.Row(
        score.width, score.height, score.capacity, score.counts,
        buildings, tuple(ports), output_coaters=0,
    )
