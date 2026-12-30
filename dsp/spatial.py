"""Bounded placement and routing alternatives for small smelters and assemblers.

Geometry and power are solved once per footprint, not once per machine tier,
recipe or objective. Estimates and materialized buildings use the very same
routes. This is a heuristic, not a global optimality certificate.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
from itertools import permutations
from math import atan2, degrees
from typing import NamedTuple

from . import layout
from ._routing import MAX_COUNT, Arm, Cell, Pose, Sketch, search
from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine, Recipe
from .codec import Building
from .delivery import delivery
from .proliferation import Spray
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import belt_path, coater

_HUB = {"pls": 2103, "ils": 2104}
_PITCH = {"smelter": 3, "assembler": 4}
_GRID = 1.257894  # equatorial metres per cell


class _Shape(NamedTuple):
    sketch: Sketch
    shift: int  # local search x origin in the finished line
    towers: tuple[Cell, ...]
    belts: int  # all cargo belts, excluding the spray supply
    width: int
    bottom: int
    top: int
    groups: tuple[tuple[tuple[int, ...], int], ...]  # reaches by lane, multiplicity


def _port(y: int) -> int:
    return 8 if y == -4 else 10 + y


def _lead(y: int):
    # The fourth belt needs a separate station face. It leaves the eastmost
    # south socket and turns east at y=-4, clear of the other three mouths.
    if y == -4:
        return [(5.9985, -2.1464, 0.0091), (5.9985, -3.0207, 0.0225),
                (6, -4, 0), (7, -4, 0), (8, -4, 0)]
    return [(7.1464, y * 0.9985, 0.0091 if y else 0.0062),
            (8.0207, y * 0.9985, 0.0225 if y else 0.0196)]


def _distance(a: Cell, b: Cell) -> int:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def _power(targets, sites) -> tuple[Cell, ...]:
    """Greedy connected set cover. Empty result means reject the placement."""
    towers = []
    pending = set(targets)
    while pending:
        left = min(pending)
        best = None
        for cell in sites:
            if _distance(left, cell) > 64:
                continue
            # Round the Tesla tower's 8.34-cell radius and 17.88-cell link
            # down. Three-cell separation also works under latitude compression.
            if towers and not 9 <= min(_distance(cell, t) for t in towers) <= 289:
                continue
            covered = {p for p in pending if _distance(p, cell) <= 64}
            score = len(covered), -abs(cell[1]), -cell[0]
            if best is None or score > best[0]:
                best = score, cell, covered
        if not best:
            return ()
        towers.append(best[1])
        pending -= best[2]
    return tuple(towers)


def _place(sketch, pitch, station, coated):
    hub = station != "none"
    # Optional pre-roll leaves five straight cells for each input or output coater.
    first = 9 if hub else 0  # hub at (5, 0); first full grid belt four east
    bus = 14 if hub else 2
    shift = bus + 3 if coated else first
    bounds = sketch.occupied | sketch.tracks
    blocked = {(x + shift, y) for x, y in bounds}
    targets = set()
    for machine in sketch.machines:
        x = shift + machine.x
        targets.add((x, machine.y))
        for arm in machine.arms:
            i, j = arm.target
            targets.add((shift + i, j))
            # Include the rounded slot position as well as the belt contact.
            targets.add((x + max(-1, min(1, i - machine.x)),
                         machine.y + max(-1, min(1, j - machine.y))))
    if hub:
        targets.add((5, 0))
    if coated:
        for route in sketch.paths:
            y = route[0][1]
            targets.add((bus + 1, y))  # conservative even for the output lane
            blocked.update((x, y) for x in range(first, shift))
        blocked.update((bus, y) for y in range(-6, 7))
    # In belt-only pastes, reserve one extra grid on the north/east sides of
    # assemblers (pitch four rather than three). Keep towers off the seams.
    width = shift + max(max(x for x, _ in bounds) + 1, sketch.machines[-1].x + pitch - 1)
    bottom = min(y for _, y in bounds)
    top = max(max(y for _, y in bounds) + 1, max(m.y for m in sketch.machines) + pitch - 1)
    if hub:
        size = STATION_PITCH[station]
        width = max(size, width)
        bottom, top = -(size // 2), (size + 1) // 2
    if coated:
        bottom, top = min(bottom, -6), max(top, 7)
    # A solid bank of smelters at pitch three may need both outside edges
    # for power. Try successively wider clearances rather than drop the line.
    for _ in range(3):
        sites = [(x, y) for x in range(max(1, first), width - 1)
                 for y in range(max(bottom + 1, -5), min(top - 1, 6)) if (x, y) not in blocked]
        towers = _power(targets, sites)
        if towers:
            groups = Counter(tuple(a.reach for a in p.arms) for p in sketch.machines)
            belts = len(sketch.tracks) + len(sketch.paths) * (shift - first)
            if hub:
                belts += sum(len(_lead(path[0][1])) for path in sketch.paths)
            return _Shape(sketch, shift, towers, belts, width, bottom, top, tuple(groups.items()))
        if hub or coated:
            break
        width, bottom, top = width + 1, bottom - 1, top + 1
    return None


@lru_cache(maxsize=640)
def _shapes(lanes: int, pitch: int, count: int, station: str, coated: bool) -> tuple[_Shape, ...]:
    shapes = []
    for sketch in search(lanes, pitch, count):
        shape = _place(sketch, pitch, station, coated)
        if shape:
            shapes.append(shape)
    return tuple(shapes)


def _supply(shape, items, recipe, belt, sorter, station, spray, upgrades):
    ys = [path[0][1] for item, path in zip(items, shape.sketch.paths) if spray.coats(recipe, item)]
    bus = shape.shift - 3
    reuse = (station == spray.delivery and spray.item not in recipe.outputs
             and len(set(items) | {spray.item}) <= STATION_SLOTS[station])
    source = delivery(spray, belt, sorter, station=station, stations=(5,) if station in _HUB else (),
                      reuse=reuse, buses=((bus, min(ys), max(ys)),), towers=shape.towers,
                      width=shape.width, upgrades=upgrades, cargo_top=max(p[0][1] for p in shape.sketch.paths))
    return source, reuse


@lru_cache(maxsize=4096)
def _rates(spans, amounts, machine_rate, sorter, station, upgrades):
    """One machine's cycle rate for each permutation of items onto lanes."""
    # The final material is the output. Each assignment must move its item
    # quantity AND direction to the new arm, not just permute the quantities.
    lanes = []
    for reach in spans:
        pickup = upgrades.sorter_rate(sorter, reach, station, True)
        discharge = upgrades.sorter_rate(sorter, reach, station, False)
        lanes.append((*(pickup / q for q in amounts[:-1]), discharge / amounts[-1]))
    return tuple(min(machine_rate, *(lane[j] for lane, j in zip(lanes, order)))
                 for order in permutations(range(len(amounts))))


@lru_cache(maxsize=4096)
def _allocations(groups, amounts, machine_rate, sorter, station, upgrades, painted):
    """Sum the local maxima, keeping rate vs. spray-belt length tradeoffs.

    Paths start in south-to-north order. The southernmost coater determines
    feed length, even when it coats a return or some inputs arrive sprayed.
    """
    rates = [(_rates(spans, amounts, machine_rate, sorter, station, upgrades), n)
             for spans, n in groups]
    best = {}
    # Preserve the input-only tie break on unsprayed placements.
    mask = painted or (True,) * (len(amounts) - 1) + (False,)
    for i, order in enumerate(permutations(range(len(amounts)))):
        south = next(j for j, material in enumerate(order) if mask[material])
        rate = sum(values[i] * n for values, n in rates)
        if south not in best or rate > best[south][0]:
            best[south] = rate, order
    choices = []
    for south in sorted(best, reverse=True):
        if not choices or best[south][0] > choices[-1][0]:
            choices.append(best[south])
    return tuple(choices)


def _plans(recipe, machine, belt, sorter, station, count, spray, upgrades):
    if (type(count) is not int or not 1 <= count <= MAX_COUNT or recipe.kind not in _PITCH
            or machine.kind != recipe.kind or belt.kind != "belt" or sorter.kind != "sorter"
            or station not in ("none", "pls", "ils") or len(recipe.inputs) not in (1, 2, 3)
            or len(recipe.outputs) != 1 or recipe.inputs.keys() & recipe.outputs.keys()):
        return ()
    amounts = layout.loads(recipe, spray)
    if recipe.seconds <= 0 or min(amounts.values()) <= 0:
        return ()
    materials = (*recipe.inputs, *recipe.outputs)
    quantities = tuple(amounts[i] for i in materials)
    n = len(materials)
    speed = machine.speed * spray.speed_factor if spray else machine.speed
    machine_rate = speed / recipe.seconds
    # Only station-fed lanes receive the station stack multiplier. The
    # machine output has one shared belt fed by the actual unloading sorters.
    belt_cap = min(upgrades.belt_rate(belt, sorter, station, True) / max(quantities[:-1]),
                   upgrades.belt_rate(belt, sorter, station, False) / quantities[-1])
    painted = ()
    if spray is not None and spray.needs_supply(recipe):
        painted = tuple(spray.coats(recipe, item) for item in materials)
    plans = []
    for shape in _shapes(n, _PITCH[recipe.kind], count, station, bool(painted)):
        choices = _allocations(shape.groups, quantities, machine_rate, sorter, station, upgrades, painted)
        if not painted:
            choices = choices[-1:]
        for local_rate, order in choices:
            items = tuple(materials[i] for i in order)
            rate = 60 * min(local_rate, belt_cap)
            counts = {machine.id: count, sorter.id: count * n, 2201: len(shape.towers),
                      belt.id: shape.belts}
            if station in _HUB:
                counts[_HUB[station]] = 1
            width, height = shape.width, shape.top - shape.bottom
            source, reuse = None, False
            if painted:
                source, reuse = _supply(shape, items, recipe, belt, sorter, station, spray, upgrades)
                rate = min(rate, source.max_rate / spray.per_cycle(recipe))
                counts[2313] = sum(painted)
                for item, amount in source.counts.items():
                    counts[item] = counts.get(item, 0) + amount
                width, height = source.right - source.left, source.top - source.bottom
            score = layout.Estimate(width, height, rate, counts,
                                    output_coaters=int(bool(painted) and painted[-1]))
            plans.append((score, shape, items, source, reuse))
            if rate == 60 * belt_cap:
                break  # A longer spray bus cannot improve this assignment.
    return plans


def candidates(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
               station: str, count: int, *, spray: Spray | None = None,
               upgrades: Upgrades = Upgrades()) -> tuple[layout.Estimate, ...]:
    """Additional repeatable tiles. Unsupported cases contribute no alternatives."""
    return tuple(p[0] for p in _plans(recipe, machine, belt, sorter, station, count, spray, upgrades))


def _arm(sorter: Machine, pose: Pose, arm: Arm, shift, machine, machine_idx, belt_idx, demand, item):
    # Native front slots 0,1,2 rotate with the machine; split banks also use
    # rear slots 6,7,8. Aim at the pivot of a *straight* belt (zero offset).
    face = 1 if machine.kind == "smelter" else 1.1
    dx, dy = (arm.slot - 1, face) if arm.slot < 3 else (7 - arm.slot, -face)
    if pose.yaw == 180:
        dx, dy = -dx, -dy
    elif pose.yaw == 270:
        dx, dy = -dy, dx
    socket = shift + pose.x + dx / _GRID, pose.y + dy / _GRID
    pickup = shift + arm.target[0], arm.target[1]
    a, b = (pickup, socket) if demand else (socket, pickup)
    yaw = degrees(atan2(b[0] - a[0], b[1] - a[1])) % 360
    return Building(sorter.id, sorter.model, *a, 0, yaw, *b, 0, yaw,
                    input=belt_idx if demand else machine_idx,
                    output=machine_idx if demand else belt_idx,
                    input_from_slot=-1 if demand else arm.slot, input_to_slot=1,
                    output_to_slot=arm.slot if demand else -1,
                    filter_id=0 if demand else item, params=(arm.reach,))


def row(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine,
        station: str, count: int, variant: int, *, spray: Spray | None = None,
        upgrades: Upgrades = Upgrades()) -> layout.Row:
    """Materialize the variant with the same index returned by candidates()."""
    plans = _plans(recipe, machine, belt, sorter, station, count, spray, upgrades)
    if type(variant) is not int or not 0 <= variant < len(plans):
        raise ValueError("invalid spatial variant")
    score, shape, items, source, reuse = plans[variant]
    left, bottom = (source.left, source.bottom) if source else (0, shape.bottom)
    buildings = []
    ports = []
    hub = station in _HUB
    sketch, shift = shape.sketch, shape.shift
    if hub:
        st = MACHINES[_HUB[station]]
        requested = list(recipe.inputs)
        bindings = {_port(route[0][1]): item if item in requested else 0
                    for item, route in zip(items, sketch.paths)}
        if reuse:
            if spray.item not in requested:
                requested.append(spray.item)
            bindings[2] = spray.item
        params = station_params(station, requested, list(recipe.outputs), bindings,
                                output_stack=upgrades.station_stack)
        buildings.append(Building(st.id, st.model, 5, 0, params=params))
    for x, y in shape.towers:
        buildings.append(Building(2201, MACHINES[2201].model, x, y))
    first = len(buildings)
    for pose in sketch.machines:
        buildings.append(layout.facility(recipe, machine, pose.x + shift, pose.y, pose.yaw, spray))
    for i, (item, route) in enumerate(zip(items, sketch.paths)):
        demand = item in recipe.inputs
        y = route[0][1]
        path = _lead(y) if hub else []
        if not hub:
            action = "input" if demand else "output"
            ports.append(f"west {action} ({-left},{y-bottom}): {ITEMS[item]} [{item}]")
        path.extend((x, y, 0) for x in range(9 if hub else 0, shift))
        path.extend((x + shift, j, 0) for x, j in route)
        if not demand:
            path.reverse()
        start, _ = belt_path(buildings, belt, path, item, demand, 0 if hub else -1, _port(y))
        indices = {(x, j): start + k for k, (x, j, _) in enumerate(path)}
        if source is not None and spray.coats(recipe, item):
            buildings.append(coater(shift - 2, y))
        for j, pose in enumerate(sketch.machines):
            arm = pose.arms[i]
            idx = indices[arm.target[0] + shift, arm.target[1]]
            buildings.append(_arm(sorter, pose, arm, shift, machine, first + j, idx, demand, item))
    if source:
        source.append_to(buildings)
        ports.extend(source.ports)
    for b in buildings:
        b.x -= left
        b.y -= bottom
        if b.x2 is not None:
            b.x2 -= left
            b.y2 -= bottom
    return layout.Row(score.width, score.height, score.capacity, score.counts, buildings, tuple(ports),
                      output_coaters=score.output_coaters)
