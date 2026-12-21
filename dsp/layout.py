"""Single-recipe east/west rows for clear, flat equatorial terrain.

Geometry facts: DSP 0.10.35.29659 prefab slots and colliders (dsp-workshop/
catalog, MIT). Belt/port and sorter poses checked against game exports in
hanazuki/dsp-blueprints and direvus/dyson-sphere-program-blueprints (MIT).
Coordinates are grid cells, not metres. +Y is north, yaw is clockwise.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import atan2, degrees
from typing import NamedTuple

from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine, Recipe
from .codec import Building
from .stations import station_params

MAX_COUNT = 40
_GRID = 1.257894  # metres per cell at the equator
_TOWER = MACHINES[2201]
_STATION_ID = {"pls": 2103, "ils": 2104}
STATION_PITCH = {"pls": 14, "ils": 27}  # includes station exclusion radius and margin


@dataclass
class Estimate:
    width: int  # safe repeat pitches in cells, not just the drag selection
    height: int
    capacity: Fraction  # recipe cycles per minute
    counts: dict[int, int]


@dataclass
class Row(Estimate):
    buildings: list[Building]
    ports: tuple[str, ...]


class _Frame(NamedTuple):
    west: int  # cells to reserved tower sites on either side of the machine
    east: int
    north: tuple[int, ...]  # sorter sockets, closest belt first
    south: tuple[int, ...]
    north_m: float  # machine centre to socket, in metres
    south_m: float
    yaw: int = 0
    x_m: tuple[int, ...] = (0, -1, 1)


# Rotating refineries puts both three-socket faces parallel to the belts.
_FRAMES = {
    "smelter": _Frame(2, 2, (1, 0, 2), (7, 8, 6), 1, 1),
    "assembler": _Frame(2, 2, (1, 0, 2), (7, 8, 6), 1.1, 1.1),
    "lab": _Frame(3, 3, (1, 2, 0), (7, 6, 8), 2.3, 2.3),
    "refinery": _Frame(4, 4, (4, 5, 3), (1, 0, 2), 1.1, 1.1, 90),
    "chemical": _Frame(4, 4, (1, 0, 2), (5, 6, 4), 2.1, 0.9),
    "collider": _Frame(6, 5, (0, 1, 2), (8, 7, 6), 2.3, 2.3, x_m=(-1, -2, -3)),
}

_Point = tuple[float, float, float]


class _Lane(NamedTuple):
    station: int  # building index; stations are emitted first
    port: int
    lead: tuple[_Point, ...]  # socket through final corner, station to machine
    run: range  # remaining straight belt Xs, without materializing the whole path
    y: int
    slot: int
    dx: float  # sorter socket offsets in grid units
    dy: float
    reach: int
    end_lab: int | None = None  # optional dedicated end-of-row science output


class _Geometry(NamedTuple):
    width: int
    height: int
    y: int
    machines: range
    towers: tuple[tuple[int, int], ...]
    stations: tuple[int, ...]
    lanes: tuple[_Lane, ...]


def _lead(side: int, direction: int, reach: int, distance: int) -> tuple[int, list[_Point]]:
    """Non-crossing fan out from a station at the origin, reflected as needed.

    The inner belt leaves the east (or west) face. The next two leave
    north/south, turning one cell farther out on each successive path.
    The first two nodes of a port belt are inside the station footprint.
    """
    lateral = 1 if reach == 1 else 3 - reach
    mouth = ((2.1464, 0.0091 if lateral else 0.0062),
             (3.0207, 0.0225 if lateral else 0.0196))
    if reach == 1:
        port = 10 + side if direction == 1 else 4 - side
        points = [(radius, 0.9985, z) for radius, z in mouth]
        points.extend((4, d, 0) for d in range(1, distance + 1))
    else:
        port = 1 - direction * lateral if side == 1 else 7 + direction * lateral
        points = [(0.9985 * lateral, radius, z) for radius, z in mouth]
        corner = 2 + reach
        points.extend((lateral, d, 0) for d in range(4, corner + 1))
        if distance < corner:  # small machines: step inward after clearing the mouth
            points.extend((x, corner, 0) for x in range(lateral + 1, corner + 2))
            points.append((corner + 1, distance, 0))
    return port, [(direction * x, side * y, z) for x, y, z in points]


def _lab_output(lab: int, x: int, y: int, end: int, stations: tuple[int, ...]) -> _Lane:
    """With all six bank sockets in use, unload each lab from its outer end."""
    side = 1 if end else -1
    lead = ()
    run = range(x + side * 3, x + side * 5, side)
    if stations:
        hub = stations[end]
        lead = ((hub - side * 2.1464, y, 0.0062), (hub - side * 3.0207, y, 0.0196))
        run = range(hub - side * 4, x + side * 2, -side)
    return _Lane(end, 4 if end else 10, lead, run, y, 10 if end else 4,
                 side * 2.3 / _GRID, 0, 1, lab)


@lru_cache(maxsize=512)
def _geometry(kind: str, lanes: int, station: str, count: int) -> _Geometry:
    frame = _FRAMES[kind]
    pitch = frame.west + frame.east
    # Wider machines need a third cell to reach the innermost belt.
    north = round(frame.north_m / _GRID) + 1
    south = round(frame.south_m / _GRID) + 1
    banks = min(lanes, 6)
    extra = int(lanes > banks)  # one more cell at each end for lab output belts
    stations = ()
    start = frame.west + (extra if station == "none" else 0)
    if station != "none":
        stations = (5,)
        start += stations[0] + 6
    machines = range(start, start + pitch * count, pitch)
    left, right = start - frame.west, machines[-1] + frame.east
    if stations:
        height = STATION_PITCH[station]
        y = height // 2
        if lanes > STATION_SLOTS[station]:
            # Service the entire south bank from the opposite end. Even the
            # smallest row must respect both stations' exclusion radii.
            stations += (max(right + 6, stations[0] + height),)
            width = stations[1] - stations[0] + height
        else:
            width = max(height, right + 3)
    else:
        y = south + banks // 2 - 1
        height = y + north + (banks + 1) // 2
        width = right + 3

    # Tesla towers cover 8.34 grids, link over 17.88. A 12-cell maximum
    # interval covers even a sorter starting on a belt five cells away.
    towers = [left]
    step = (12 // machines.step) * machines.step
    while machines[-1] - towers[-1] > 6:
        towers.append(min(right, towers[-1] + step))
    if len(stations) == 2 and stations[1] - towers[-1] > 8:
        towers.append(stations[1] - 5)

    tracks = []
    for i in range(banks):
        side = 1 if i % 2 == 0 else -1
        depth = i // 2
        distance = (north if side == 1 else south) + depth
        slot = (frame.north if side == 1 else frame.south)[depth]
        slot_y = frame.north_m if side == 1 else -frame.south_m
        end = int(len(stations) == 2 and side == -1)
        lead = ()
        port = -1
        run = range(left - extra, right + extra + 1)
        if stations:
            direction = -1 if end else 1
            port, turns = _lead(side, direction, depth + 1, distance)
            lead = tuple((stations[end] + x, y + dy, z) for x, dy, z in turns)
            run = range(int(lead[-1][0]) + direction, left - 1 if end else right + 1, direction)
        tracks.append(_Lane(end, port, lead, run, y + side * distance, slot,
                            frame.x_m[depth] / _GRID, slot_y / _GRID, depth + 1))
    if extra:
        for i, x in enumerate(machines):
            end = 1 if not stations and count == 1 else i
            tracks.append(_lab_output(i, x, y, end, stations))
    # Move power off the centre line when end belts run through those gaps.
    power = tuple((x, y + extra) for x in towers)
    return _Geometry(width, height, y, machines, power, stations, tuple(tracks))


def _plan(recipe, machine, belt, sorter, station, count):
    if type(count) is not int or not 1 <= count <= MAX_COUNT:
        raise ValueError(f"row size must be between 1 and {MAX_COUNT}")
    if station != "none" and station not in _STATION_ID:
        raise ValueError(f"unknown station: {station}")
    if machine.kind != recipe.kind or recipe.kind not in _FRAMES:
        raise ValueError(f"no {machine.kind} layout for a {recipe.kind} recipe")
    if belt.kind != "belt" or sorter.kind != "sorter":
        raise ValueError("a belt and sorter tier are required")
    if recipe.inputs.keys() & recipe.outputs.keys():
        raise ValueError("feedback recipes require a recirculation layout")
    loads = recipe.inputs | recipe.outputs
    if not recipe.inputs or not recipe.outputs or recipe.seconds <= 0 or min(loads.values()) <= 0:
        raise ValueError("rows require positive input, output and cycle quantities")
    # Put the largest transfers on the shortest arms. There is one shared
    # belt per material, but a dedicated sorter per machine and material.
    if len(loads) <= 6:
        items = sorted(loads, key=loads.get, reverse=True)
    elif recipe.kind == "lab" and len(recipe.inputs) == 6 and len(recipe.outputs) == 1:
        if count > 2:
            raise ValueError("six-input labs require an exposed end: at most two per row")
        items = sorted(recipe.inputs, key=loads.get, reverse=True) + list(recipe.outputs) * count
    else:
        raise ValueError("more than six belts requires a six-input matrix lab")
    shape = _geometry(recipe.kind, len(loads), station, count)
    sorter_load = max(loads[item] * lane.reach for item, lane in zip(items, shape.lanes))
    rate = min(machine.speed * count / recipe.seconds,
               sorter.speed * count / sorter_load,
               belt.speed / max(loads.values())) * 60
    counts = {machine.id: count, sorter.id: count * len(loads), _TOWER.id: len(shape.towers),
              belt.id: sum(len(lane.lead) + len(lane.run) for lane in shape.lanes)}
    if shape.stations:
        counts[_STATION_ID[station]] = len(shape.stations)
    return Estimate(shape.width, shape.height, rate, counts), shape, items


def estimate(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
             station: str, count: int) -> Estimate:
    """Score an exact placement without constructing individual buildings."""
    return _plan(recipe, machine, belt, sorter, station, count)[0]


def capacity(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
             station: str, count: int) -> Fraction:
    return estimate(recipe, machine, belt, sorter, station, count).capacity


def _belt(buildings, belt, lane, item, demand):
    """Emit the directed chain, returning belt indices along the straight run."""
    path = [*lane.lead, *((x, lane.y, 0) for x in lane.run)]
    if lane.lead and not demand:
        path.reverse()
    first = len(buildings)
    last = first + len(path) - 1
    indices = {}
    for i, (x, y, z) in enumerate(path):
        # Corners face the bisector of the incoming and outgoing tangents.
        prev = path[max(0, i - 1)]
        nxt = path[min(len(path) - 1, i + 1)]
        yaw = degrees(atan2(nxt[0] - prev[0], nxt[1] - prev[1])) % 360
        idx = len(buildings)
        if y == lane.y:
            indices[x] = idx
        buildings.append(Building(belt.id, belt.model, x, y, z, yaw, input_to_slot=1,
                                  output=idx + 1 if idx < last else -1,
                                  output_to_slot=1 if idx < last else 0))
    edge = buildings[first if demand else last]
    edge.params = (item, 0)  # belt signal, also identifies exposed connections
    if lane.lead:
        if demand:
            edge.input, edge.input_from_slot = lane.station, lane.port
        else:
            edge.output, edge.output_to_slot = lane.station, lane.port
    return indices, edge


def _arm(sorter, lane, machine, indices, x, y, demand, item):
    """Snap the belt contact to the machine socket's axis, not its centre."""
    sx = x + lane.dx
    socket = (sx, y + lane.dy, 0)
    pickup = (sx, lane.y, 0) if lane.end_lab is None else (x + (3 if lane.dx > 0 else -3), y, 0)
    # Offsets are signed cargo-path steps measured along the directed belt.
    belt_x = round(pickup[0])
    belt = indices[belt_x]
    direction = lane.run.step if demand or not lane.lead else -lane.run.step
    offset = round((pickup[0] - belt_x) * direction * 20)
    a, b = (pickup, socket) if demand else (socket, pickup)
    yaw = degrees(atan2(b[0] - a[0], b[1] - a[1])) % 360
    return Building(sorter.id, sorter.model, *a, yaw, *b, yaw,
                    input=belt if demand else machine, output=machine if demand else belt,
                    input_from_slot=-1 if demand else lane.slot, input_to_slot=1,
                    output_to_slot=lane.slot if demand else -1,
                    input_offset=offset if demand else 0, output_offset=0 if demand else offset,
                    filter_id=0 if demand else item, params=(lane.reach,))


def row(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
        station: str, count: int) -> Row:
    """Materialize a repeatable row, with labelled edges if stationless."""
    score, shape, items = _plan(recipe, machine, belt, sorter, station, count)
    buildings = []
    ports = []
    for i, x in enumerate(shape.stations):
        hub = MACHINES[_STATION_ID[station]]
        served = {item: lane.port for item, lane in zip(items, shape.lanes) if lane.station == i}
        demand = [item for item in served if item in recipe.inputs]
        supply = [item for item in served if item in recipe.outputs]
        bindings = {port: item if item in recipe.inputs else 0 for item, port in served.items()}
        settings = station_params(station, demand, supply, bindings)
        buildings.append(Building(hub.id, hub.model, x, shape.y, params=settings))
    for x, y in shape.towers:
        buildings.append(Building(_TOWER.id, _TOWER.model, x, y))
    first = len(buildings)
    for x in shape.machines:
        facility = Building(machine.id, machine.model, x, shape.y,
                            yaw=_FRAMES[machine.kind].yaw, recipe=recipe.id, params=(0,))
        if machine.kind == "lab":
            facility.params = (1, 0)  # matrix production, not research
            facility.output_from_slot = facility.input_from_slot = 15
            facility.output_to_slot = facility.input_to_slot = 14
        buildings.append(facility)
    for item, lane in zip(items, shape.lanes):
        demand = item in recipe.inputs
        indices, edge = _belt(buildings, belt, lane, item, demand)
        if not shape.stations:
            side = "west" if edge.x == 0 else "east"
            action = "input" if demand else "output"
            ports.append(f"{side} {action} ({edge.x},{edge.y}): {ITEMS[item]} [{item}]")
        for i, x in enumerate(shape.machines):
            if lane.end_lab is None or i == lane.end_lab:
                buildings.append(_arm(sorter, lane, first + i, indices, x, shape.y, demand, item))
    return Row(score.width, score.height, score.capacity, score.counts, buildings, tuple(ports))
