"""Opposing Fractionators beside a continuous, elevated Hydrogen supply.

The upper belt passes east through the north row of parallel splitters,
turns once and comes back through the south row. Each lower pair of sockets
belongs to a *private* return. Only the two outside belts carry Deuterium.
All coordinates are in the common, unshifted station/box frame.
"""

from collections import Counter
from dataclasses import dataclass

from . import splitters
from .catalog import AUX_MACHINES, MACHINES
from .codec import Building
from .fractionation import FRACTIONATOR, Fractionation
from .wiring import emit_belt

_POLE = MACHINES[2201]
_PILER = AUX_MACHINES[2040]


def mouth(x, y, port, turn=0):
    """Rigid Fractionator fitting: local slots 0/1/2 face north/east/west."""
    side = (turn + (0, 1, -1)[port]) % 4
    dx, dy = ((0, 1), (1, 0), (0, -1), (-1, 0))[side]
    return ((x + 1.11297 * dx, y + 1.11297 * dy, .0037),
            (x + 1.98745 * dx, y + 1.98745 * dy, .012))


def _piler(bs, x, y, yaw):
    i = len(bs)
    bs.append(Building(_PILER.id, _PILER.model, x, y, yaw=yaw, output_to_slot=14,
                       input_from_slot=15, output_from_slot=15, input_to_slot=14))
    return i


def _port(b, slot):
    """Resolve local socket IDs to world directions, retaining the belt level."""
    turn = int(b.yaw // 90)
    if b.item == FRACTIONATOR.id:
        return mouth(b.x, b.y, slot, turn)
    if b.item == _PILER.id:
        side = turn + 2 * slot  # output 0, input 1
    elif b.model == 39:
        side = turn + (2 if slot >= 2 else 0)  # two parallel sockets at each end
    else:
        side = slot
    pts = splitters.mouth((b.x, b.y), side % 4)
    if b.model == 39 and slot in (1, 3):
        return tuple((x, y, 1) for x, y, _ in pts)
    return pts


def _link(bs, belt, src, outlet, dst, inlet, middle=()):
    """Directed port-to-port belt, with the two rigid mouths included."""
    path = [*_port(bs[src], outlet), *middle, *reversed(_port(bs[dst], inlet))]
    first = emit_belt(bs, belt, path)
    bs[first].input, bs[first].input_from_slot = src, outlet
    bs[-1].output, bs[-1].output_to_slot = dst, inlet


def _inlet(bs, belt, end, dst, slot, middle=()):
    first = emit_belt(bs, belt, [*middle, *reversed(_port(bs[dst], slot))])
    bs[end].output, bs[end].output_to_slot = first, 1
    bs[-1].output, bs[-1].output_to_slot = dst, slot


def _loop(bs, belt, x, side, stacked, collector):
    """Rotate the whole ground circuit half a turn for the southern row."""
    d = side
    junction = len(bs)
    # Parallel (Tab) model B: ports 0 and 2 are ground, 1 and 3 upper.
    # Returning Hydrogen has first claim on the ground outlet. Do not send
    # makeup into the private loop at the expense of a waiting return.
    bs.append(Building(2020, 39, x, d, yaw=90 if d == 1 else 270, output_to_slot=14,
                       input_from_slot=15, output_from_slot=15, input_to_slot=14,
                       params=(1, 0, 1, 0, 0, 0)))
    machine = len(bs)
    bs.append(Building(FRACTIONATOR.id, FRACTIONATOR.model, x, 5 * d, yaw=0 if d == 1 else 180))
    intake = [(x - 2 * d, d, 0), *((x - 3 * d, y * d, 0) for y in range(1, 6))]
    _link(bs, belt, junction, 2, machine, 2, intake)
    turn = x + 3 * d
    if stacked:
        piler = _piler(bs, turn, 3 * d, 180 if d == 1 else 0)
        _link(bs, belt, machine, 1, piler, 1, [(turn, 5 * d, 0)])
        _link(bs, belt, piler, 0, junction, 0, [(turn, d, 0), (x + 2 * d, d, 0)])
    else:
        path = [(turn, y * d, 0) for y in range(5, 0, -1)]
        _link(bs, belt, machine, 1, junction, 0, [*path, (x + 2 * d, d, 0)])
    first = emit_belt(bs, belt, _port(bs[machine], 0))
    bs[first].input, bs[first].input_from_slot = machine, 0
    bs[-1].output, bs[-1].output_to_slot = collector, 2 if d == 1 else 3
    return junction


@dataclass(frozen=True)
class Bank:
    """A variable number of columns, including a possible odd last machine."""

    model: Fractionation
    count: int
    pitch: int
    turn: int  # x where the outside collectors turn towards the logistics head

    @property
    def first(self):
        # Two unstacked feeds need two first-stage pilers, a merge and a
        # second stage. An already stacked source needs less approach space.
        return self.turn + (12 if self.model.feeds == 2 else 7 if self.model.feed_pilers else 4)

    @property
    def rows(self):
        return tuple(range(self.first, self.first + n * self.pitch, self.pitch)
                     for n in ((self.count + 1) // 2, self.count // 2))

    @property
    def right(self):
        return self.rows[0][-1] + 5

    def counts(self, belt):
        """Everything beyond the short feeder and collector leads."""
        north, south = self.rows
        extra = self.model.feed_pilers
        piled = self.model.loop_stack > 1
        # Ground: intake, discharge/return (via a piler if stacked), tap.
        ground = self.count * (10 + (11 if piled else 10) + 2)
        # Upper: initial ramp, one straight connection between neighbors,
        # then the east U-turn including the offset of an odd final column.
        raised = {0: 6, 1: 10, 3: 27}[extra] + (self.count - 2) * (self.pitch + 1)
        raised += 9 + north[-1] - south[-1]
        products = sum(xs[-1] + 4 - self.turn for xs in (north, south))
        counts = Counter({FRACTIONATOR.id: self.count, 2020: self.count + int(extra == 3),
                          2201: len(north) + int(bool(extra)), belt.id: ground + raised + products})
        if piled:
            counts[2040] = self.count + extra
        return counts

    def _feed(self, bs, belt, inputs, first):
        u = self.turn
        if not self.model.feed_pilers:
            # A native four-high station feed or a deliberately single-height run.
            _inlet(bs, belt, inputs[0], first, 3,
                   [(u - 1, 1, .5), (u, 1, 1), (u + 1, 1, 1), (u + 2, 1, 1)])
            return
        if self.model.feeds == 2:
            # Two full single belts become one full two-high belt. Two inline
            # pilers alone would leave gaps after the first and miss pairings.
            merge = len(bs)
            bs.append(splitters.splitter(u + 2, 0))
            for end, y, slot in zip(inputs, (2, -2), (0, 2), strict=True):
                p = _piler(bs, u, y, 90)
                _inlet(bs, belt, end, p, 1)
                _link(bs, belt, p, 0, merge, slot, [(u + 2, y, 0)])
            p = _piler(bs, u + 5, 0, 90)
            _link(bs, belt, merge, 1, p, 1)
            bs.append(Building(_POLE.id, _POLE.model, u + 3, 2))
            ramp = [(u + 7, 0, 0)]
        else:
            p = _piler(bs, u, 1, 90)
            _inlet(bs, belt, inputs[0], p, 1)
            bs.append(Building(_POLE.id, _POLE.model, u, -1))
            ramp = []
        x = bs[p].x
        ramp.extend(((x + 2, 1, 0), (x + 3, 1, .5), (x + 4, 1, 1), (x + 5, 1, 1)))
        _link(bs, belt, p, 0, first, 3, ramp)

    def append_to(self, bs, belt, trunks):
        """Extend the existing short leads without adding a logistics endpoint."""
        arms = []
        for side, xs, trunk in zip((1, -1), self.rows, trunks[-2:], strict=True):
            path = [(x, 8 * side, 0) for x in range(xs[-1] + 1, self.turn - 1, -1)]
            path.extend(((self.turn, 7 * side, 0), (self.turn, 6 * side, 0)))
            start = emit_belt(bs, belt, path)
            bs[-1].output, bs[-1].output_to_slot = trunk[self.turn], 1
            bs[trunk[self.turn]].yaw = 225 if side == 1 else 315
            arms.append([_loop(bs, belt, x, side, self.model.loop_stack > 1,
                               start + xs[-1] + 1 - x) for x in xs])
        north, south = arms
        for x in self.rows[0]:
            bs.append(Building(_POLE.id, _POLE.model, x + 1, 0))
        self._feed(bs, belt, [t[self.turn - 2] for t in trunks[:-2]], north[0])
        for row, d in ((north, 1), (south[::-1], -1)):
            for a, b in zip(row, row[1:]):
                straight = [(x, d, 1) for x in range(bs[a].x + 2 * d, bs[b].x - d, d)]
                _link(bs, belt, a, 1, b, 3, straight)
        east = bs[north[-1]].x
        bend = [(east + 2, 1, 1), (east + 3, 1, 1), (east + 3, 0, 1), (east + 3, -1, 1)]
        bend.extend((x, -1, 1) for x in range(east + 2, bs[south[-1]].x + 1, -1))
        _link(bs, belt, north[-1], 1, south[-1], 3, bend)
