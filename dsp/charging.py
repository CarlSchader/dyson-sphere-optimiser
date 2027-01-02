"""Energy Exchanger operations and their native belt fittings."""

from fractions import Fraction

from .catalog import ACCUMULATOR_MJ, CHARGING, MACHINES, Machine, Recipe
from .chain import Plan, Stage
from .codec import Building
from .delivery import transfer
from .proliferation import Spray, validate_spray
from .wiring import emit_belt

EMPTY, FULL = 2206, 2207
EXCHANGER = MACHINES[2209]
CHARGE_MODE, DISCHARGE_MODE = (1,), (-1,)  # 0 idles. Never assign crafting recipe 77.
MODES = ('charge', 'discharge', 'balanced')
# This reverse operation must NOT be a crafting alternative for empty
# Accumulators: making full and empty cells out of one another isn't a source.
DISCHARGING = Recipe(0, 'exchanger', CHARGING.seconds, {FULL: 1}, {EMPTY: 1},
                     'Accumulator discharge', productive=False)
MW_PER_CELL_MIN = Fraction(ACCUMULATOR_MJ, 60)
PITCH = 10  # the elevated 11.7 m square is wider than the ground footprint
MARGIN = 6
LANES = (-5, 4)  # local empty feed and full collector
STUBS = 5  # three belt nodes into port 2; two from port 0 to a T-junction


def rate(spray: Spray | None) -> Fraction:
    """Cells/min at the rated transfer power and sufficient grid load or surplus."""
    return 60 / CHARGING.seconds * (spray.speed_factor if spray else 1)


def discharge_plans(policy, research, info, *, precoated_cells=0):
    """Net balance at the design deficit. Recharged cells stay inside the stamp."""
    if EXCHANGER.id not in research.machines or DISCHARGING.unlock_id not in research.recipes:
        raise ValueError('Energy Exchanger is locked: research Interstellar Power Transmission (1512)')
    if policy.recipes - {0}:
        raise ValueError('only --spray-recipe 0 applies to Energy Exchangers')
    options = (None,)
    if precoated_cells:
        # The upstream charging site already paid for the paint. Require
        # uniform incoming stock; there is no make-up coater on this site.
        options = (Spray(precoated_cells, 'speed', policy.delivery, target='none',
                         precoated=((FULL, Fraction(1)),)),)
    elif policy.tier:
        effect = 'off' if policy.target == 'outputs' else 'extra' if policy.mode == 'extra' else 'speed'
        spray = Spray(policy.tier, effect, policy.delivery, policy.self_spray, target=policy.physical_target)
        validate_spray(DISCHARGING, spray, research)
        options = (spray, None) if policy.target == 'auto' else (spray,)
    info.graphs = 1
    for spray in options:
        if info.evaluated >= info.budget:
            info.truncated = True
            return
        info.evaluated += 1
        stage = Stage(DISCHARGING, Fraction(1), spray)
        imports = {FULL: Fraction(1)}
        if spray and stage.spray_rate:
            imports[spray.item] = stage.spray_rate
        yield Plan((stage,), imports, {}, (0,))


def append_to(bs: list[Building], belt: Machine, sorter: Machine, x: int, y: int,
              d: int, feed: int, collector: int, *, discharge=False) -> None:
    """Wire one exchanger; reversing its energy mode doesn't reverse its belt fittings."""
    idx = len(bs)
    bs.append(Building(EXCHANGER.id, EXCHANGER.model, x, y, yaw=0 if d == 1 else 180,
                       params=DISCHARGE_MODE if discharge else CHARGE_MODE))

    def mouth(side):
        return ((x, y + side * 2.265766, .0002), (x, y + side * 3.140075, .0142))

    # The exchanger has belt ports, not sorter sockets. An intake arm
    # takes cells from the trunk onto a dedicated short, inward belt.
    first = emit_belt(bs, belt, [(x, y - 4 * d, 0), *reversed(mouth(-d))])
    bs[-1].output, bs[-1].output_to_slot = idx, 2
    transfer(bs, sorter, feed, first, FULL if discharge else EMPTY)
    # A balanced bank has a symmetric five-cell pitch to both trunks.
    output = mouth(d)
    if bs[collector].y == y + 5 * d:
        output += ((x, y + 4 * d, 0),)
    first = emit_belt(bs, belt, output)
    bs[first].input, bs[first].input_from_slot = idx, 0
    bs[-1].output, bs[-1].output_to_slot = collector, 2
