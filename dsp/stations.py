"""DSP logistics station storage, belt bindings and transport settings."""

from .catalog import ITEMS, STATION_SLOTS, STATION_STORAGE

# Center-to-center repeat pitch in grid cells including low-latitude margin.
STATION_PITCH = {"pls": 14, "ils": 27}

_SUPPLY = 1
_DEMAND = 2


def station_params(
    kind: str, demand: list[int], supply: list[int], ports: dict[int, int], *, output_stack: int = 0
) -> tuple[int, ...]:
    """Build the 2048 signed parameter words for a PLS or ILS.

    Port numbers are zero-based, counterclockwise from the north face's
    rightmost socket at yaw zero. A value of 0 means a belt *into* the
    station; otherwise it is the item to put on that outgoing belt.
    output_stack is station-wide: 0 follows game research, 1..4 fixes the
    outgoing cargo height. It does not pile cargo entering the station.
    """
    if kind not in STATION_SLOTS:
        raise ValueError(f"unknown logistics station: {kind}")
    if type(output_stack) is not int or not 0 <= output_stack <= 4:
        raise ValueError("station output_stack must be 0 (technology limit) or 1 to 4")
    items = [*demand, *supply]
    if len(items) > STATION_SLOTS[kind]:
        raise ValueError(f"{kind.upper()} has only {STATION_SLOTS[kind]} storage slots")

    params = [0] * 2048
    storage = {}
    for i, item in enumerate(items):
        if type(item) is not int or item not in ITEMS:
            raise ValueError(f"invalid station item: {item}")
        if item in storage:
            raise ValueError(f"duplicate station item: {item}")
        storage[item] = i + 1  # Output belts reference one-based storage indices.
        local = _DEMAND if i < len(demand) else _SUPPLY
        remote = local if kind == "ils" else 0
        offset = i * 6
        params[offset:offset + 4] = item, local, remote, STATION_STORAGE[kind]

    for port, item in ports.items():
        if type(port) is not int or not 0 <= port < 12:
            raise ValueError(f"invalid station port: {port}")
        if type(item) is not int or (item != 0 and item not in storage):
            raise ValueError(f"station port {port}: no storage for item {item}")
        offset = 192 + port * 4
        if item == 0:
            params[offset] = 2  # Incoming cargo is matched by item, not port filter.
        else:
            params[offset:offset + 2] = 1, storage[item]

    # Per-tick energy for 60/12 MW charging, global drones, unlimited vessel
    # range, orbital collectors, warpers required past 12 AU, 10%/100% loads.
    charge = 1_000_000 if kind == "ils" else 200_000
    params[320:328] = charge, -100_000_000, 240_000_000, 1, 480_000, 1, 10, 100
    params[328] = output_stack
    return tuple(params)
