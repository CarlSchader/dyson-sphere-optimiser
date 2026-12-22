"""Machine banks fed by a straight arm of a multi-port logistics station.

Local +X points away from the station. The caller routes and counts all
belts, coaters and spray delivery. This module owns the machines, their
individual sorter contacts, the Tesla towers and the per-line flow limits.
"""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from itertools import permutations

from . import layout
from ._row_rates import Limits
from .catalog import MACHINES, Machine, Recipe
from .codec import Building
from .proliferation import Spray
from .upgrades import Upgrades

_MAX_WIDTH = 200
_POLE = MACHINES[2201]
_PITCH = {"smelter": 3, "assembler": 4, "lab": 6, "chemical": 8, "refinery": 8, "collider": 9}
_Banks = tuple[tuple[int, tuple[int | None, ...]], ...]

# Belts are indexed south to north. Each bank lists (machine y, socket
# columns). Three-belt assemblers stagger by half a pitch; at coincident
# columns the north arm always stops north of the opposite arm, avoiding
# crossed sorters. Four belts instead surround a single row of machines.
_YS = {2: (-1, 0), 3: (-1, 0, 1), 4: (-3, -2, 2, 3)}
_BANKS = {
    2: ((2, (-1, 0)), (-3, (-1, 0))),
    3: ((3, (0, 1, -1)), (-3, (-1, 1, 0))),
    4: ((0, (-1, 0, 0, -1)),),
}

# In a split 2:1 arm each opposing bank owns one outer belt. Only the
# middle belt is shared. Large facilities instead use a single wide bank.
_SPLIT = ((3, (None, -1, 0)), (-3, (-1, 0, None)))
_SINGLE = {
    ("lab", 3): ((4, (0, -1, 1)),),
    ("chemical", 2): ((2, (0, -1)),),
    ("chemical", 3): ((3, (0, -1, 1)),),
    ("refinery", 3): ((3, (0, -1, 1)),),
    # The collider's socket columns are all WEST of its origin, in metres.
    # Its broad body needs three clear grid cells to the nearest belt.
    ("collider", 2): ((3, (-2, -1)),),
    ("collider", 3): ((4, (-3, -2, -1)),),
    ("collider", 4): ((0, (-2, -1, -1, -2)),),
}


def _lanes(kind: str, n: int) -> tuple[int, ...]:
    return (-4, -3, 3, 4) if (kind, n) == ("collider", 4) else _YS[n]


@lru_cache(maxsize=64)
def _socket(kind: str, center: int, lane: int, column: int) -> tuple[float, int, int]:
    """Signed socket offset, slot index and arm reach from the actual frame."""
    frame = layout._FRAMES[kind]
    if lane > center:
        face, slots = frame.north_m, frame.north
    else:
        face, slots = -frame.south_m, frame.south
    offset = face / layout._GRID
    return offset, slots[frame.x_m.index(column)], round(abs(lane - center - offset))


def _center(i: int, banks: _Banks, pitch: int) -> tuple[int, int, tuple[int | None, ...]]:
    column, bank = divmod(i, len(banks))
    y, sockets = banks[bank]
    # Round up the end clearance, including for odd-width folded banks.
    return (pitch + 1) // 2 + pitch * column + bank * (pitch // 2), y, sockets


@lru_cache(maxsize=1024)
def _power(last: int, lanes: int, pitch: int) -> tuple[tuple[int, int], ...]:
    if pitch == 9 and lanes == 4:
        # Four belts surround the collider. Putting poles in its narrow
        # inter-machine gap fails under E/W compression. Stagger the two
        # exterior rows (also clears the next arm's opposing row of poles).
        sites = []
        for x, y in ((3, -5), (8, 5)):
            sites.append((x, y))
            while last - 2 - x > 6:
                x += 12
                sites.append((x, y))
        return tuple(sites)
    if pitch == 4:
        # The gap between assemblers at pitch four admits a tower. Its
        # 8.34-cell radius covers both banks including all sorter pickups.
        xs = [0]
        while last - xs[-1] > 6:
            xs.append(min(last - last % 4, xs[-1] + 12))
        y = 0 if lanes == 4 else 2
    else:
        # No space for poles inside the smelter banks. At the edge their
        # farthest consumer is 7 or 8 cells away. Wide plants use one side.
        if pitch >= 6:
            xs, y, step = [pitch // 2], -2, 10
        else:
            xs, y, step = ([2], 5, 4) if lanes == 3 else ([2], 4, 6)
        while last - xs[-1] > step // 2:
            xs.append(min(last, xs[-1] + step))
    return tuple((x, y) for x in xs)


@lru_cache(maxsize=1024)
def _profiles(kind, inputs, quantities, machine_rate, sorter, station, upgrades):
    """Nondominated assignments in (full bank pair, odd last machine) rates."""
    n = len(quantities)
    rates = []
    for cy, sockets in _SINGLE.get((kind, n), _BANKS[n]):
        arms = []
        for y, dx in zip(_lanes(kind, n), sockets):
            _, _, reach = _socket(kind, cy, y, dx)
            arms.append(tuple(60 * upgrades.sorter_rate(sorter, reach, station, j < inputs) / q
                              for j, q in enumerate(quantities)))
        rates.append(arms)
    assignments = []
    for order in permutations(range(n)):
        local = [min(machine_rate, *(arm[j] for arm, j in zip(arms, order))) for arms in rates]
        assignments.append((sum(local), local[0], order))
    # One full period covers one machine in each bank. Odd lengths have
    # an extra machine in the first bank, so both components matter.
    best_single = 0
    kept = []
    for pair, single, order in sorted(assignments, reverse=True):
        if single > best_single:
            kept.append((pair, single, order))
            best_single = single
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class Line:
    count: int
    capacity: Fraction  # cycles/min; the host must also enforce aggregate spray supply
    counts: dict[int, int]
    width: int
    items: tuple[int, ...]
    ys: tuple[int, ...]
    ends: tuple[int, ...]  # local X of last belt node, inclusive
    towers: tuple[tuple[int, int], ...]
    _recipe: Recipe
    _machine: Machine
    _sorter: Machine
    _spray: Spray | None
    lab_layers: tuple[int, ...] = ()

    @property
    def bases(self) -> int:
        """Number of horizontal machine sites, not the installed layer count."""
        return len(self.lab_layers) or self.count

    def append_to(self, buildings: list[Building], x: int, y: int, direction: int,
                  belt_indices: tuple[dict[int, int], ...]) -> None:
        """Populate a routed bundle. Keys in each lane index are *local* Xs.

        A westbound arm is a half turn, not a mirror: rotate both axes, all
        machine faces and sorter directions. Socket numbers remain local.
        """
        if direction not in (-1, 1) or len(belt_indices) != len(self.items):
            raise ValueError("invalid line orientation or belt bundle")
        for u, v in self.towers:
            buildings.append(Building(_POLE.id, _POLE.model, x + direction * u, y + direction * v))
        self.append_bank(buildings, x, y, direction, belt_indices, self.bases)

    @property
    def banks(self) -> _Banks:
        n = len(self.items)
        if len(set(self.items)) != n:
            return _SPLIT
        return _SINGLE.get((self._machine.kind, n), _BANKS[n])

    def append_bank(self, buildings: list[Building], x: int, y: int, direction: int,
                    belt_indices: tuple[dict[int, int], ...], bases: int, *,
                    pitch: int | None = None, first_base: int = 0) -> None:
        """Stamp a run in cargo order, retaining its original tower heights."""
        kind = self._machine.kind
        if pitch is None:
            pitch = _PITCH[kind]
        yaw = (layout._FRAMES[kind].yaw + (0 if direction == 1 else 180)) % 360
        banks = self.banks
        for i in range(bases):
            u, v, sockets = _center(i, banks, pitch)
            mx, my = x + direction * u, y + direction * v
            machine = len(buildings)
            buildings.append(layout.facility(self._recipe, self._machine, mx, my, yaw, self._spray))
            if self.lab_layers:
                for level in range(1, self.lab_layers[first_base + i]):
                    buildings.append(replace(buildings[machine], z=3 * level, input=len(buildings) - 1))
            for item, lane_y, dx, indices in zip(self.items, self.ys, sockets, belt_indices):
                if dx is None:
                    continue
                demand = item in self._recipe.inputs
                face, slot, reach = _socket(kind, v, lane_y, dx)
                # Link to the native cargo pivot nearest the contact, not
                # the coordinate in metres (-3 m is -2.385 grid cells).
                belt_dx = round(dx / layout._GRID)
                belt = indices[u + belt_dx]
                sx = mx + direction * dx / layout._GRID
                socket = (sx, my + direction * face, 0)
                contact = (sx, y + direction * lane_y, 0)
                a, b = (contact, socket) if demand else (socket, contact)
                arm_yaw = 0 if b[1] > a[1] else 180
                # Both pose and belt reverse for westbound work. Offset is
                # measured in cargo steps along the directed belt, not east.
                offset = round((dx / layout._GRID - belt_dx) * (20 if demand else -20))
                buildings.append(Building(
                    self._sorter.id, self._sorter.model, *a, arm_yaw, *b, arm_yaw,
                    input=belt if demand else machine, output=machine if demand else belt,
                    input_from_slot=-1 if demand else slot, input_to_slot=1,
                    output_to_slot=slot if demand else -1,
                    input_offset=offset if demand else 0, output_offset=0 if demand else offset,
                    filter_id=0 if demand else item, params=(reach,),
                ))


def options(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, station: str,
            *, spray: Spray | None = None, upgrades: Upgrades = Upgrades(),
            max_lab_height: int | None = None) -> Iterator[Line]:
    """Enumerate lengths through belt saturation or the 200-cell arm boundary."""
    inputs = len(recipe.inputs)
    n = inputs + len(recipe.outputs)
    kind = machine.kind
    if (kind != recipe.kind or n not in _YS or station not in ("ils", "pls")
            or (kind not in ("assembler", "smelter") and (kind, n) not in _SINGLE)
            or sorter.kind != "sorter" or belt.kind != "belt"
            or not inputs or not recipe.outputs or recipe.inputs.keys() & recipe.outputs.keys()):
        return
    amounts = layout.loads(recipe, spray)
    materials = tuple(amounts)
    quantities = tuple(amounts.values())  # ingredients, then product(s)
    incoming = 60 * upgrades.belt_rate(belt, sorter, station, True) / max(quantities[:inputs])
    outgoing = 60 * upgrades.belt_rate(belt, sorter, station, False) / max(quantities[inputs:])
    belt_cap = min(incoming, outgoing)
    rate = 60 * machine.speed / recipe.seconds
    if spray:
        rate *= spray.speed_factor
    height = 1
    lab = kind == "lab"
    if lab:
        height = upgrades.lab_cap if max_lab_height is None else max_lab_height
        if type(height) is not int or not 1 <= height <= upgrades.lab_cap:
            raise ValueError(f"maximum lab height must be between 1 and {upgrades.lab_cap}")
    profiles = _profiles(kind, inputs, quantities, rate * height, sorter, station, upgrades)
    pitch = _PITCH[kind]
    banks = _SINGLE.get((kind, n), _BANKS[n])
    for bases in range(1, len(banks) * (_MAX_WIDTH // pitch) + 1):
        last, _, sockets = _center(bases - 1, banks, pitch)
        # A collider extends 3.54 cells east of its origin, into the fourth
        # cell. Include that complete terminal site in the occupied margin.
        width = last + max(2, pitch // 2) + int(kind == "collider")
        if width > _MAX_WIDTH:
            break
        whole, odd = divmod(bases, len(banks))
        local, order = max((pair * whole + single * odd, order) for pair, single, order in profiles)
        items = tuple(materials[i] for i in order)
        towers = _power(last, n, pitch)
        ends = tuple(last + max(dx, 0) for dx in sockets)
        if lab:
            choices = Limits(rate, profiles[0][0], belt_cap).stacks(bases, height)
        else:
            choices = [((), min(local, belt_cap))]
        for layers, capacity in choices:
            installed = sum(layers) if layers else bases
            bill = {machine.id: installed, sorter.id: bases * n, _POLE.id: len(towers)}
            yield Line(installed, capacity, bill, width, items, _lanes(kind, n), ends, towers,
                       recipe, machine, sorter, spray, layers)
        if local >= belt_cap and not lab:
            break

    if n != 2 or incoming == outgoing or len(banks) != 2:
        return
    # An extra belt can relieve a skewed input/output ratio. Partition its
    # load by physical bank before imposing the one common belt's limit.
    split = 0 if incoming < outgoing else 1
    outer, common = materials[split], materials[1 - split]
    unit = min(rate, 60 * upgrades.sorter_rate(sorter, 1, station, split == 0) / amounts[outer],
               60 * upgrades.sorter_rate(sorter, 2, station, split != 0) / amounts[common])
    shared = max(incoming, outgoing)
    for count in range(2, 2 * (_MAX_WIDTH // pitch) + 1):
        last, _, _ = _center(count - 1, _SPLIT, pitch)
        if last + 2 > _MAX_WIDTH:
            break
        south, north = count // 2, (count + 1) // 2
        local = min(unit * south, belt_cap) + min(unit * north, belt_cap)
        towers = _power(last, 3, pitch)
        bill = {machine.id: count, sorter.id: count * 2, _POLE.id: len(towers)}
        yield Line(count, min(local, shared), bill, last + 2, (outer, common, outer),
                   _YS[3], (last,) * 3, towers, recipe, machine, sorter, spray)
        if local >= shared or unit * south >= belt_cap:
            break
