"""Single-recipe east/west rows for clear, flat equatorial terrain.

Geometry facts: DSP 0.10.35.29659 prefab slots and colliders (dsp-workshop/
catalog, MIT). Belt/port and sorter poses checked against game exports in
hanazuki/dsp-blueprints and direvus/dyson-sphere-program-blueprints (MIT).
Coordinates are grid cells, not metres. +Y is north, yaw is clockwise.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import lru_cache
from math import atan2, degrees
from typing import NamedTuple

from . import splitters
from ._row_rates import Limits, transport
from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine, Recipe
from .codec import Building
from .delivery import Delivery, cargo_box, delivery, depot_distributor
from .proliferation import Spray, validate_spray
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import Point, belt_path, coater, emit_belt as emit_belt

MAX_COUNT = 40
_GRID = 1.257894  # metres per cell at the equator
_TOWER = MACHINES[2201]
_STATION_ID = {"pls": 2103, "ils": 2104}
_BUS_OFFSET = 9  # first clear crossing after a station's belt fan-out


@dataclass
class Estimate:
    width: int  # safe repeat pitches in cells, not just the drag selection
    height: int
    capacity: Fraction  # recipe cycles per minute
    counts: dict[int, int]
    output_coaters: int = field(default=0, kw_only=True)  # physical returns, including repeated lanes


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

class _Lane(NamedTuple):
    station: int  # building index; stations are emitted first
    port: int
    lead: tuple[Point, ...]  # socket through final corner, station to machine
    run: range  # remaining straight belt Xs, without materializing the whole path
    y: int
    slot: int
    dx: float  # sorter socket offsets in grid units
    dy: float
    reach: int
    end_lab: int | None = None  # optional dedicated end-of-row science output
    box: tuple[int, int, int] | None = None  # depot x, y and central sorter socket


class _Geometry(NamedTuple):
    width: int
    height: int
    y: int
    machines: range
    towers: tuple[tuple[int, int], ...]
    stations: tuple[int, ...]
    lanes: tuple[_Lane, ...]


def _lead(side: int, direction: int, reach: int, distance: int) -> tuple[int, list[Point]]:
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


def _lab_output(lab: int, x: int, y: int, end: int, stations: tuple[int, ...],
                coat_ends: bool) -> _Lane:
    """With all six bank sockets in use, unload each lab from its outer end."""
    side = 1 if end else -1
    lead = ()
    # The exposed east return needs a straight tail for its coater; the west
    # return already has one in the extra approach reserved for the inputs.
    stop = x + (10 if coat_ends else 5) if end else -1
    run = range(x + side * 3, stop, side)
    if stations:
        hub = stations[end]
        lead = ((hub - side * 2.1464, y, 0.0062), (hub - side * 3.0207, y, 0.0196))
        run = range(hub - side * 4, x + side * 2, -side)
    return _Lane(end, 4 if end else 10, lead, run, y, 10 if end else 4,
                 side * 2.3 / _GRID, 0, 1, lab)


def _box_lanes(lanes: list[_Lane]) -> list[_Lane]:
    """Stagger depots along the two banks without crossing adjacent belts.

    The inner lane uses a depot straight off its west end. Each outer lane
    gets a perpendicular arm facing away from the machines. Only a third
    lane needs an extra three-cell step to clear its neighbor's depot.
    """
    result = []
    for lane in lanes:
        if lane.end_lab is not None:
            # White science unloads through one or both ends of the row.
            d = lane.run.step
            box = lane.run[-1] + 2 * d, lane.y, 4 if d < 0 else 10
            result.append(lane._replace(box=box))
            continue
        side = 1 if lane.dy > 0 else -1
        depth = max(other.reach for other in lanes if side * other.dy > 0)
        x = -3 if depth == 3 and lane.reach < 3 else 0
        if lane.reach == 1:
            box = x - 2, lane.y, 4
        else:
            box = x, lane.y + 2 * side, 7 if side > 0 else 1
        result.append(lane._replace(run=range(x, lane.run.stop), box=box))
    return result


@lru_cache(maxsize=512)
def _geometry(kind: str, lanes: int, station: str, count: int, coated: bool = False,
              coat_ends: bool = False, tight_box: bool = False) -> _Geometry:
    frame = _FRAMES[kind]
    pitch = frame.west + frame.east
    # Wider machines need a third cell to reach the innermost belt.
    north = round(frame.north_m / _GRID) + 1
    south = round(frame.south_m / _GRID) + 1
    banks = min(lanes, 6)
    extra = int(lanes > banks)  # one more cell at each end for lab output belts
    stations = ()
    # Leave five straight cargo cells per coater before the first sorter.
    # In station builds the extra headroom also clears the station bends.
    approach = 14 if coated else 6
    # A closed box row can put the first contact at x=5, just past the
    # coater. End-unloading labs require a different approach at each end.
    if tight_box and (station != 'box' or extra):
        raise ValueError('short box approaches require side-loading box rows')
    lead_in = 4 if tight_box else 7
    start = frame.west + extra + (lead_in if coated else 0)
    if station in _STATION_ID:
        stations = (5,)
        start = stations[0] + approach + frame.west
    machines = range(start, start + pitch * count, pitch)
    left, right = start - frame.west, machines[-1] + frame.east
    if stations:
        height = STATION_PITCH[station]
        y = height // 2
        if lanes > STATION_SLOTS[station]:
            # Service the entire south bank from the opposite end. Even the
            # smallest row must respect both stations' exclusion radii.
            stations += (max(right + approach, stations[0] + height),)
            width = stations[1] - stations[0] + height
        else:
            width = max(height, right + 3)
    else:
        y = south + banks // 2 - 1
        height = y + north + (banks + 1) // 2
        width = right + 3
        if coat_ends and count == 2:
            width = machines[-1] + 11

    # Tesla towers cover 8.34 grids, link over 17.88. A 12-cell maximum
    # interval covers even a sorter starting on a belt five cells away.
    towers = [left]
    step = (12 // machines.step) * machines.step
    while machines[-1] - towers[-1] > 6:
        towers.append(min(right, towers[-1] + step))
    if coated:
        # Delivery uses the row centre as y=0, then supplies the final bounds.
        y = 0
        if stations:
            towers.insert(0, stations[0] + 6)
            if len(stations) == 2:
                towers.append(stations[1] - 6)
    elif len(stations) == 2 and stations[1] - towers[-1] > 8:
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
        run = range(0, right + extra + 1)
        if stations:
            direction = -1 if end else 1
            port, turns = _lead(side, direction, depth + 1, distance)
            lead = tuple((stations[end] + x, y + dy, z) for x, dy, z in turns)
            run = range(int(lead[-1][0]) + direction, left - 1 if end else right + 1, direction)
        tracks.append(_Lane(end, port, lead, run, y + side * distance, slot,
                            frame.x_m[depth] / _GRID, slot_y / _GRID, depth + 1))
    if extra:
        for i, x in enumerate(machines):
            # Only a loose, uncoated output needs to exit east. A lone
            # boxed tower uses the powered west bank for its supplier.
            end = 1 if station == 'none' and count == 1 and not coat_ends else i
            tracks.append(_lab_output(i, x, y, end, stations, coat_ends))
    if station == 'box':
        tracks = _box_lanes(tracks)
        if tight_box:
            # No east connection: keep one belt node beyond the last sorter
            # contact for its signed cargo offset, not an entire machine margin.
            tracks = [lane._replace(run=range(lane.run.start, round(machines[-1] + lane.dx) + 2))
                      for lane in tracks]
        if coated:
            towers.insert(0, 0)  # bridge the coater approach to the box bank
    # Move power off the centre line when end belts run through those gaps.
    power = tuple((x, y + extra) for x in towers)
    return _Geometry(width, height, y, machines, power, stations, tuple(tracks))


def loads(recipe: Recipe, spray: Spray | None = None) -> dict[int, Fraction | int]:
    """Absolute material amount per craft on each dedicated cargo belt."""
    if recipe.inputs.keys() & recipe.outputs.keys():
        raise ValueError("feedback recipes require a recirculation layout")
    if spray is None:
        return recipe.inputs | recipe.outputs
    validate_spray(recipe, spray)
    return recipe.inputs | {item: n * spray.yield_factor for item, n in recipe.outputs.items()}


def facility(recipe: Recipe, machine: Machine, x: int, y: int, yaw: int,
             spray: Spray | None = None) -> Building:
    """Set the production mode and the recipe-specific force-acceleration flag."""
    speed = int(spray is not None and spray.mode == "speed")
    building = Building(machine.id, machine.model, x, y, yaw=yaw, recipe=recipe.id, params=(speed,))
    if machine.kind == "lab":
        building.params = (1, speed)  # matrix production, not research
        building.output_from_slot = building.input_from_slot = 15
        building.output_to_slot = building.input_to_slot = 14
    return building


def _bus_x(shape: _Geometry, end: int) -> int:
    if not shape.stations:
        return shape.machines[-1] + 7 if end else 2
    return shape.stations[end] + (-_BUS_OFFSET if end else _BUS_OFFSET)


def _supply(shape, recipe, items, station, belt, sorter, spray, upgrades, splitter_boxes, *, east_box=False):
    # Both cargo directions use the same transverse supply. If only the
    # eastern bank needs coating, keep the western descent of the U intact.
    buses = []
    for end in (0, 1):
        ys = [lane.y for item, lane in zip(items, shape.lanes)
              if lane.station == end and spray.coats(recipe, item)]
        if ys:
            if end and not buses:
                buses.append((_bus_x(shape, 0), 0, 0))
            buses.append((_bus_x(shape, end), min(ys), max(ys)))
    west = {item for item, lane in zip(items, shape.lanes) if lane.station == 0}
    reuse = (station in _STATION_ID and station == spray.delivery and spray.item not in recipe.outputs
             and len(west | {spray.item}) <= STATION_SLOTS[station])
    source = delivery(spray, belt, sorter, station=station, stations=shape.stations,
                      reuse=reuse, buses=tuple(buses), towers=shape.towers, width=shape.width,
                      upgrades=upgrades, cargo_top=max(lane.y for lane in shape.lanes if not lane.station),
                      splitter_boxes=splitter_boxes, east_box=east_box)
    return source, reuse


def _bounds(shape, source):
    """Half-open repeat bounds shared by pricing and both row emitters."""
    if source:
        left, bottom, right, top = source.left, source.bottom, source.right, source.top
    else:
        left, bottom, right, top = 0, 0, shape.width, shape.height
    for lane in shape.lanes:
        if lane.box:
            x, y, _ = lane.box
            left, bottom = min(left, x - 2), min(bottom, y - 2)
            right, top = max(right, x + 3), max(top, y + 3)
    return left, bottom, right, top


def _transport_mode(station, sorter, splitter_boxes):
    if not splitter_boxes:
        return station
    if station != 'box' or sorter.id == 2014:
        raise ValueError('splitter boxes require box logistics and Mk.I–III sorters')
    # The splitter replaces the depot arm, not the machine arms. Its single
    # unstacked port has the same transport limits as an exposed belt.
    return 'none'


def _price_row(shape, source, counts, belt, sorter, splitter_boxes):
    if shape.lanes[0].box:
        n = len(shape.lanes)
        for item in (2101, 2107, 2020 if splitter_boxes else sorter.id):
            counts[item] = counts.get(item, 0) + n
        if splitter_boxes:
            counts[belt.id] += 2 * n  # each splitter has a two-record belt mouth
    left, bottom, right, top = _bounds(shape, source)
    return right - left, top - bottom


class _Design(NamedTuple):
    score: Estimate
    shape: _Geometry
    items: tuple[int, ...]
    source: Delivery | None
    reuse: bool
    limits: Limits


def _plan(recipe, machine, belt, sorter, station, count, spray, upgrades, lab_layers, splitter_boxes,
          box_fit=None) -> _Design:
    if type(count) is not int or not 1 <= count <= MAX_COUNT:
        raise ValueError(f"row size must be between 1 and {MAX_COUNT}")
    if station not in ("none", "box") and station not in _STATION_ID:
        raise ValueError(f"unknown station: {station}")
    if machine.kind != recipe.kind or recipe.kind not in _FRAMES:
        raise ValueError(f"no {machine.kind} layout for a {recipe.kind} recipe")
    if belt.kind != "belt" or sorter.kind != "sorter":
        raise ValueError("a belt and sorter tier are required")
    if not isinstance(upgrades, Upgrades):
        raise ValueError("expected an Upgrades profile")
    if lab_layers is not None:
        if recipe.kind != "lab" or not isinstance(lab_layers, tuple) or len(lab_layers) != count:
            raise ValueError("lab_layers needs one height per lab base")
        if any(type(h) is not int or not 1 <= h <= upgrades.lab_cap for h in lab_layers):
            raise ValueError(f"lab heights must be between 1 and {upgrades.lab_cap}")
    amounts = loads(recipe, spray)
    if not recipe.inputs or not recipe.outputs or recipe.seconds <= 0 or min(amounts.values()) <= 0:
        raise ValueError("rows require positive input, output and cycle quantities")
    end_outputs = len(amounts) > 6
    if end_outputs:
        if recipe.kind != "lab" or len(recipe.inputs) != 6 or len(recipe.outputs) != 1:
            raise ValueError("more than six belts requires a six-input matrix lab")
        if count > 2:
            raise ValueError("six-input labs require an exposed end: at most two per row")
    coated = spray is not None and spray.needs_supply(recipe)
    coat_ends = (end_outputs and station in ('none', 'box') and coated
                 and spray.coats(recipe, next(iter(recipe.outputs))))
    shape = _geometry(recipe.kind, len(amounts), station, count, coated, coat_ends, box_fit is not None)
    items, per_base, shared = transport(
        tuple(recipe.inputs.items()), tuple((i, amounts[i]) for i in recipe.outputs),
        tuple(lane.reach for lane in shape.lanes), end_outputs,
        _transport_mode(station, sorter, splitter_boxes), belt, sorter, upgrades,
    )
    installed = sum(lab_layers) if lab_layers is not None else count
    counts = {machine.id: installed, sorter.id: count * len(amounts), _TOWER.id: len(shape.towers),
              belt.id: sum(len(lane.lead) + len(lane.run) for lane in shape.lanes)}
    if shape.stations:
        counts[_STATION_ID[station]] = len(shape.stations)
    source, reuse = None, False
    output_coaters = 0
    if coated:
        source, reuse = _supply(shape, recipe, items, station, belt, sorter, spray, upgrades,
                                splitter_boxes, east_box=box_fit == 'side')
        shared = min(shared, source.max_rate / spray.per_cycle(recipe))
        painted = [item for item in items if spray.coats(recipe, item)]
        counts[2313] = len(painted)
        output_coaters = sum(item in recipe.outputs for item in painted)
        for item, n in source.counts.items():
            counts[item] = counts.get(item, 0) + n
    width, height = _price_row(shape, source, counts, belt, sorter, splitter_boxes)
    speed = machine.speed if spray is None else machine.speed * spray.speed_factor
    limits = Limits(60 * speed / recipe.seconds, per_base, shared)
    score = Estimate(width, height, limits.capacity(count, lab_layers), counts,
                     output_coaters=output_coaters)
    return _Design(score, shape, items, source, reuse, limits)


def estimate(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
             station: str, count: int, *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
             lab_layers: tuple[int, ...] | None = None, splitter_boxes: bool = False) -> Estimate:
    """Score a placement. Count is horizontal bases; omitted heights mean one level."""
    return _plan(recipe, machine, belt, sorter, station, count, spray, upgrades, lab_layers, splitter_boxes).score


def capacity(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
             station: str, count: int, *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
             lab_layers: tuple[int, ...] | None = None, splitter_boxes: bool = False) -> Fraction:
    return estimate(recipe, machine, belt, sorter, station, count, spray=spray,
                    upgrades=upgrades, lab_layers=lab_layers, splitter_boxes=splitter_boxes).capacity


def lab_options(
    recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, station: str, count: int,
    *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(), max_lab_height: int | None = None,
    splitter_boxes: bool = False,
) -> Iterator[tuple[tuple[int, ...], Estimate]]:
    """Yield balanced stacks and scores, excluding totals dominated by fewer bases."""
    if not isinstance(upgrades, Upgrades):
        raise ValueError("expected an Upgrades profile")
    if machine.kind != "lab":
        raise ValueError("lab options require a matrix lab")
    cap = upgrades.lab_cap if max_lab_height is None else max_lab_height
    if type(cap) is not int or not 1 <= cap <= upgrades.lab_cap:
        raise ValueError(f"maximum lab height must be between 1 and {upgrades.lab_cap}")
    if len(recipe.inputs) == 6 and count > 2:
        return
    design = _plan(recipe, machine, belt, sorter, station, count, spray, upgrades, None, splitter_boxes)
    for layers, rate in design.limits.stacks(count, cap):
        bill = design.score.counts | {machine.id: sum(layers)}
        yield layers, replace(design.score, capacity=rate, counts=bill)


def _belt(buildings, belt, sorter, lane, item, demand, *, splitter_boxes=False, tail=()):
    """Emit a cargo line and index its straight section for the sorters."""
    path = list(lane.lead)
    path.extend((x, lane.y, 0) for x in lane.run)
    path.extend(tail)
    if (lane.lead or tail) and not demand:
        path.reverse()
    hub, port = (lane.station if lane.lead else -1), lane.port
    if splitter_boxes:
        x, y, slot = lane.box
        hub, port = len(buildings), slot // 3  # cardinal depot sockets map to N/E/S/W
        depot_distributor(buildings, x, y, item, demand=demand, on_splitter=True)
        lead = splitters.mouth((x, y), port)
        if demand:
            path[:0] = lead
        else:
            path.extend(reversed(lead))
    first, edge = belt_path(buildings, belt, path, item, demand, hub, port)
    indices = {x: index for index, (x, y, _) in enumerate(path, first) if y == lane.y}
    if lane.box and not splitter_boxes:
        cargo_box(buildings, sorter, indices[edge.x], item, lane.box, demand=demand)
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


def _finish_row(score, buildings, ports, source, left, bottom):
    if source:
        source.append_to(buildings)
        ports.extend(source.ports_at(left, bottom))
    if left or bottom:
        for b in buildings:
            b.x -= left
            b.y -= bottom
            if b.x2 is not None:
                b.x2 -= left
            if b.y2 is not None:
                b.y2 -= bottom
    return Row(score.width, score.height, score.capacity, score.counts, buildings, tuple(ports),
               output_coaters=score.output_coaters)


def row(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
        station: str, count: int, *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
        lab_layers: tuple[int, ...] | None = None, splitter_boxes: bool = False,
        box_fit: str | None = None) -> Row:
    """Materialize a row. Each optional lab height includes the ground lab."""
    if box_fit not in (None, 'short', 'side'):
        raise ValueError('invalid box approach')
    score, shape, items, source, reuse, _ = _plan(
        recipe, machine, belt, sorter, station, count, spray, upgrades, lab_layers, splitter_boxes, box_fit,
    )
    left, bottom, _, _ = _bounds(shape, source)
    buildings = []
    ports = []
    for i, x in enumerate(shape.stations):
        hub = MACHINES[_STATION_ID[station]]
        served = {item: lane.port for item, lane in zip(items, shape.lanes) if lane.station == i}
        demand = [item for item in served if item in recipe.inputs]
        supply = [item for item in served if item in recipe.outputs]
        bindings = {port: item if item in recipe.inputs else 0 for item, port in served.items()}
        if i == 0 and reuse:
            if spray.item not in demand:
                demand.append(spray.item)
            bindings[2] = spray.item
        settings = station_params(station, demand, supply, bindings, output_stack=upgrades.station_stack)
        buildings.append(Building(hub.id, hub.model, x, shape.y, params=settings))
    for x, y in shape.towers:
        buildings.append(Building(_TOWER.id, _TOWER.model, x, y))
    first = len(buildings)
    for x in shape.machines:
        buildings.append(facility(recipe, machine, x, shape.y, _FRAMES[machine.kind].yaw, spray))
    # The 4 m vertical lab joint is three blueprint layers. Upper labs only
    # reference the lab beneath; keep the ground indices contiguous for arms.
    if lab_layers is not None:
        for base, height in enumerate(lab_layers, first):
            below = base
            for level in range(1, height):
                buildings.append(replace(buildings[base], z=3 * level, input=below))
                below = len(buildings) - 1
    for item, lane in zip(items, shape.lanes):
        demand = item in recipe.inputs
        paint = source is not None and spray.coats(recipe, item)
        if (paint or lane.box) and not demand and not shape.stations and lane.end_lab is None:
            # Put the collection box or output coater downstream of every
            # machine. Both live at the west end of the row.
            lane = lane._replace(run=lane.run[::-1])
        indices, edge = _belt(buildings, belt, sorter, lane, item, demand, splitter_boxes=splitter_boxes)
        if not shape.stations and not lane.box:
            side = "west" if edge.x == 0 else "east"
            action = "input" if demand else "output"
            ports.append(f"{side} {action} ({edge.x - left},{edge.y - bottom}): {ITEMS[item]} [{item}]")
        if paint:
            # The lower belt may run in either direction. Coater yaw selects
            # the side for the raised supply, not the direction of cargo flow.
            sign = -1 if lane.station else 1
            x = _bus_x(shape, lane.station) + sign
            buildings.append(coater(x, lane.y, 90 if sign > 0 else 270))
        for i, x in enumerate(shape.machines):
            if lane.end_lab is None or i == lane.end_lab:
                buildings.append(_arm(sorter, lane, first + i, indices, x, shape.y, demand, item))
    return _finish_row(score, buildings, ports, source, left, bottom)
