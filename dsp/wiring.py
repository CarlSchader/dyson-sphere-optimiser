"""Native cargo-belt and spray-coater records shared by placement strategies."""

from collections.abc import Sequence
from math import atan2, degrees

from .catalog import AUX_MACHINES, Machine
from .codec import Building

Point = tuple[float, float, float]


def coater(x: int, y: int, yaw: int = 90) -> Building:
    """Belt add-on; cargo underneath, elevated spray belt one cell behind."""
    unit = AUX_MACHINES[2313]
    return Building(unit.id, unit.model, x, y, yaw=yaw, output_to_slot=14,
                    input_from_slot=15, output_from_slot=15, input_to_slot=14)


def emit_belt(buildings: list[Building], belt: Machine, path: Sequence[Point]) -> int:
    """Stamp consecutive XYZ nodes in cargo order; do not expand waypoints.

    The return value is the first building index; each path point adds one
    building. This keeps the mapping from belt points to sorter links stable.
    """
    if not path:
        raise ValueError("belt path cannot be empty")
    first = len(buildings)
    last = first + len(path) - 1
    for i, (x, y, z) in enumerate(path):
        # Corners face the bisector of the incoming and outgoing tangents.
        prev = path[max(0, i - 1)]
        nxt = path[min(len(path) - 1, i + 1)]
        yaw = degrees(atan2(nxt[0] - prev[0], nxt[1] - prev[1])) % 360
        idx = len(buildings)
        buildings.append(Building(belt.id, belt.model, x, y, z, yaw, input_to_slot=1,
                                  output=idx + 1 if idx < last else -1,
                                  output_to_slot=1 if idx < last else 0))
    return first


def belt_path(buildings: list[Building], belt: Machine, path: Sequence[Point],
              item: int, demand: bool, station: int = -1, port: int = -1) -> tuple[int, Building]:
    """Label a directed node-by-node chain and attach its source or sink, if any."""
    first = emit_belt(buildings, belt, path)
    edge = buildings[first if demand else -1]
    edge.params = (item, 0)
    if station >= 0:
        if demand:
            edge.input, edge.input_from_slot = station, port
        else:
            edge.output, edge.output_to_slot = station, port
    return first, edge
