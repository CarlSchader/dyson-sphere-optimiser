"""Power and supply the external and recycled cargo coaters of a refinery."""

from functools import lru_cache

from .array_spray import Delivery, route
from .catalog import Machine
from .proliferation import Spray
from .shared_routes import Cell
from .upgrades import Upgrades


@lru_cache(maxsize=256)
def delivery(spray: Spray, belt: Machine, sorter: Machine, *, station: str,
             reuse_port: int | None, buses: tuple[tuple[int, int, int], ...],
             towers: tuple[Cell, ...], clear_y: int, bottom: int,
             upgrades: Upgrades = Upgrades()) -> Delivery:
    """Run a single elevated canister feed across whichever strips need it.

    Bus tuples give X and the first and last coated Y (inclusive). A western
    crossing paints fresh or exported cargo, and an eastern one paints only
    recycled input, *after* the priority split. If both are needed, turn south
    of the banks; neither a seed inlet nor a gross discharge gets a coater.
    The caller powers the crossings and reserves the two vertical columns.
    """
    buses = tuple(sorted(buses))
    first = 2 if station == "none" else 11
    if (not 1 <= len(buses) <= 2 or len({x for x, _, _ in buses}) != len(buses)
            or any(x < first or not bottom <= low <= high <= clear_y for x, low, high in buses)):
        raise ValueError("invalid refinery spray bus or bank clearance")
    return route(spray, belt, sorter, station=station, reuse_port=reuse_port,
                 buses=buses, towers=towers, upgrades=upgrades,
                 clear_y=max(clear_y, 3), turn_y=bottom - 1)
