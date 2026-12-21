"""Unfiltered, ground-level priority junctions (native Splitter layout A)."""

from .catalog import AUX_MACHINES
from .codec import Building
from .wiring import Point

# Unlike station sockets, the four splitter ports run clockwise from north.
_NORMAL = ((0, 1), (1, 0), (0, -1), (-1, 0))


def _check_port(port: int) -> None:
    if type(port) is not int or not 0 <= port < 4:
        raise ValueError("splitter port must be 0 (N), 1 (E), 2 (S) or 3 (W)")


def splitter(x: float, y: float, *, priority_output: int | None = None,
             priority_input: int | None = None) -> Building:
    """Configure priority on belt-bound ports of an unrotated four-way splitter.

    The linked belts determine port direction. Do not set an item filter:
    matching cargo must be free to use the overflow when the return is full.
    """
    if priority_output is not None and priority_input == priority_output:
        raise ValueError("splitter input and output must use distinct ports")
    settings = [0] * 6  # four priority flags, preset mask, preset item filter
    for port in (priority_output, priority_input):
        if port is not None:
            _check_port(port)
            settings[port] = 1
    unit = AUX_MACHINES[2020]
    return Building(unit.id, unit.model, x, y, output_to_slot=14, input_from_slot=15,
                    output_from_slot=15, input_to_slot=14, params=tuple(settings))


def mouth(center: tuple[float, float], port: int) -> tuple[Point, Point]:
    """First two belt nodes, from the socket outward. Continue at distance 2.

    Stamp in reverse order for incoming belts. Offsets match equatorial
    game exports; see docs/blueprint-format.md. Keep the fractional nodes.
    """
    _check_port(port)
    x, y = center
    dx, dy = _NORMAL[port]
    return ((x + 0.19875 * dx, y + 0.19875 * dy, 0.0001),
            (x + 1.0732 * dx, y + 1.0732 * dy, 0.0034))
