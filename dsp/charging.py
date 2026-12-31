"""Vanilla Energy Exchanger physics and belt fittings in Charge mode."""

from fractions import Fraction

from .catalog import ACCUMULATOR_MJ, CHARGING, MACHINES, Machine
from .codec import Building
from .delivery import transfer
from .proliferation import Spray
from .wiring import emit_belt

EMPTY, FULL = 2206, 2207
EXCHANGER = MACHINES[2209]
CHARGE_MODE = (1,)  # -1 discharges, 0 idles. Never assign crafting recipe 77.
PITCH = 10  # the elevated 11.7 m square is wider than the ground footprint
MARGIN = 6
LANES = (-5, 4)  # local empty feed and full collector
STUBS = 5  # three belt nodes into port 2; two from port 0 to a T-junction


def rate(spray: Spray | None) -> Fraction:
    """Full cells/min at the rated transfer power and sufficient grid surplus."""
    return 60 / CHARGING.seconds * (spray.speed_factor if spray else 1)


def append_to(bs: list[Building], belt: Machine, sorter: Machine, x: int, y: int,
              d: int, feed: int, collector: int) -> None:
    """Wire one charger; rotating the entire bank preserves local slot IDs."""
    idx = len(bs)
    bs.append(Building(EXCHANGER.id, EXCHANGER.model, x, y, yaw=0 if d == 1 else 180,
                       params=CHARGE_MODE))

    def mouth(side):
        return ((x, y + side * 2.265766, .0002), (x, y + side * 3.140075, .0142))

    # The exchanger has belt ports, not sorter sockets. An intake arm
    # takes empties from the trunk onto a dedicated short, inward belt.
    first = emit_belt(bs, belt, [(x, y - 4 * d, 0), *reversed(mouth(-d))])
    bs[-1].output, bs[-1].output_to_slot = idx, 2
    transfer(bs, sorter, feed, first, EMPTY)
    first = emit_belt(bs, belt, mouth(d))
    bs[first].input, bs[first].input_from_slot = idx, 0
    bs[-1].output, bs[-1].output_to_slot = collector, 2
