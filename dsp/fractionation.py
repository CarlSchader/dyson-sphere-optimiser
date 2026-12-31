"""Expected vanilla DSP Fractionator rates, independent of layout geometry.

Recipe 115 represents one *successful* conversion. Rejected Hydrogen keeps
its spray marks and circulates again. Only the replacement crosses the feed
belt, not the full trial rate. See docs/fractionation.md.
"""

from dataclasses import dataclass
from fractions import Fraction

from .catalog import MACHINES, Machine
from .proliferation import Spray
from .upgrades import Upgrades

HYDROGEN = 1120
DEUTERIUM = 1121
FRACTIONATOR = MACHINES[2314]
LOOP_MODES = ('auto', 'individual', 'shared', 'opposed')


@dataclass(frozen=True)
class Fractionation:
    """Physical limits per machine and per independently supplied bank."""

    loop: str
    loop_stack: int
    output_stack: int
    passes: Fraction  # Hydrogen/min at full circulation, per Fractionator
    probability: Fraction
    refill: Fraction  # replacement Hydrogen/min per machine
    collection: Fraction  # Deuterium/min per machine
    feed: Fraction  # total fresh Hydrogen/min for all feeds of one bank
    drain: Fraction  # total collector rating/min (two independent sides if opposed)
    machine_kw: Fraction
    collect_by_sorter: bool
    feeds: int = 1  # fresh lanes per bank, before conditioning
    feed_pilers: int = 0  # additional to the piler on each opposed return
    inlet_stack: int = 1

    @property
    def per_machine(self) -> Fraction:
        return min(self.passes * self.probability, self.refill, self.collection)

    def collected(self, machines: int, *, plain: bool = False) -> Fraction:
        per = min(self.per_machine, self.passes / 100) if plain else self.per_machine
        if self.loop == 'opposed':
            # Odd counts have one longer side. Spare capacity on the other
            # collector cannot remove a backed-up machine's product.
            return sum(min(n * per, self.drain / 2) for n in ((machines + 1) // 2, machines // 2))
        return min(machines * per, self.drain)

    def capacity(self, machines: int, *, plain: bool = False) -> Fraction:
        return min(self.feed, self.collected(machines, plain=plain))


def _working_kw(passes: Fraction, spray: Spray | None) -> Fraction:
    # Flat through 30 passes/s, then 36 kW per additional pass/s.
    kw = FRACTIONATOR.kw + max(0, passes - 1800) * Fraction(3, 5)
    return kw * (spray.power_factor if spray else 1)


def rates(belt: Machine, sorter: Machine, station: str, upgrades: Upgrades,
          spray: Spray | None, *, loop: str, collect_by_sorter: bool,
          splitter_boxes: bool = False, pilers: bool = False) -> Fractionation:
    """Rate a full return belt with replenishment before *every* machine.

    A Pile Sorter can refill partial stacks. An ordinary sorter only gets
    credit for single cargo, even with station stacking research. Deuterium
    leaves port zero unstacked unless an actual collector arm piles it.
    """
    if (loop not in LOOP_MODES[1:] or (loop == 'shared' and not collect_by_sorter)
            or (loop == 'opposed' and collect_by_sorter)):
        raise ValueError('invalid Fractionator loop or collector')
    if spray and spray.mode == 'extra':
        raise ValueError('Fractionators support speedup only, not extra products')
    mode = 'none' if splitter_boxes else station
    probability = (spray.speed_factor if spray else Fraction(1)) / 100
    inlet = upgrades.lane_stack(sorter, mode, True)
    feed = 60 * upgrades.belt_rate(belt, sorter, mode, True)
    if loop == 'opposed':
        stack = 4 if pilers else 1
        passes = 60 * belt.speed * stack
        # Full one-high sources need *two* first-stage streams to fill a
        # second piler. Two-high sources need just the final stage.
        conditioning = 0 if not pilers or inlet == 4 else 1 if inlet >= 2 else 3
        feeds = 2 if conditioning == 3 else 1
        output = 60 * belt.speed
        if mode == 'box':
            output = min(output, 60 * upgrades.sorter_rate(sorter, 1, 'none', True))
        return Fractionation(loop, stack, 1, passes, probability, passes, 60 * belt.speed,
                             min(passes, feeds * feed), 2 * output, _working_kw(passes, spray),
                             False, feeds, conditioning, inlet)
    stack = upgrades.pile_unload if sorter.id == 2014 else 1
    output_stack = stack if collect_by_sorter else 1
    passes = 60 * belt.speed * stack
    refill_reach = 1 if loop == 'individual' else 3
    refill = 60 * min(upgrades.sorter_rate(sorter, refill_reach, mode, True),
                      upgrades.sorter_rate(sorter, refill_reach, 'none', False))
    collection = 60 * belt.speed
    if collect_by_sorter:
        reach = 1 if loop == 'individual' else 2
        # Before piling, each arm picks up from one unstacked port stub.
        collection = min(collection, 60 * upgrades.return_rate(sorter, reach, 1))
    drain = 60 * belt.speed * output_stack
    if mode == 'box':
        drain = min(drain, 60 * upgrades.sorter_rate(sorter, 1, 'box' if collect_by_sorter else 'none', True))
    return Fractionation(loop, stack, output_stack, passes, probability, refill, collection,
                         feed, drain, _working_kw(passes, spray), collect_by_sorter, inlet_stack=inlet)
