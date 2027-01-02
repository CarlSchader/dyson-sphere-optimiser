"""Matched Energy Exchanger banks with a local priority circuit.

In arm-local coordinates the chargers are west of two splitters and the
opposite-facing dischargers are east of them. The inner belts form a loop;
the outside belts cross only the western bank and carry net imports/exports.

    empties out  <--------------+
                <--- empties -- S <-- empties ---
                   chargers     |    dischargers
                ----- full ---> M --- full ----->
    full in     ----------------+

S prioritizes routing empties to chargers. M prioritizes recharged cells.
Neither splitter has an item filter: a full local branch must allow overflow.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from . import charging, splitters
from .catalog import MACHINES, Machine
from .codec import Building
from .wiring import emit_belt

LANES = (-7, 7)
_OFFSET = 5


@dataclass(frozen=True)
class Loop:
    chargers: range
    clearance: int  # grid steps from the junctions to the nearest exchanger on each side

    @property
    def junction(self):
        return self.chargers[-1] + self.clearance

    @property
    def dischargers(self):
        start = self.junction + self.clearance
        return range(start, start + len(self.chargers) * self.chargers.step, self.chargers.step)

    def bill(self, counts, belt):
        # Machine arms and regular stubs are priced by the common line
        # planner. Both sides need one additional outlet node per machine.
        counts[2020] += 2
        counts[2201] += 1  # bridge both banks, including on widened grids
        counts[belt.id] += 2 * len(self.chargers)
        # Two exterior sockets plus four inner ones, two fittings per socket.
        # Each inner trunk stops one cell beyond its outermost exchanger.
        counts[belt.id] += 12 + 2 * (self.dischargers[-1] - self.chargers[0])

    def tail(self, x, y, d, incoming):
        """Belt fittings in outside-to-junction order; reverse for the export."""
        side = -d if incoming else d
        centre = (x + d * self.junction, y + side * _OFFSET)
        return tuple(reversed(splitters.mouth(centre, 0 if side > 0 else 2)))

    def append_to(self, bs: list[Building], belt: Machine, sorter: Machine, x: int, y: int, d: int,
                  feed: int, drain: int):
        """Attach the last import and first export belt nodes to the loop."""
        mid = x + d * self.junction
        west, east, north, south = (3, 1, 0, 2) if d > 0 else (1, 3, 2, 0)
        bs.append(Building(2201, MACHINES[2201].model, mid, y))
        merge, split = len(bs), len(bs) + 1
        bs.append(splitters.splitter(mid, y - d * _OFFSET, priority_input=west))
        bs.append(splitters.splitter(mid, y + d * _OFFSET, priority_output=west))
        bs[feed].output, bs[feed].output_to_slot = merge, south
        bs[drain].input, bs[drain].input_from_slot = split, north

        def trunk(junction, port, end, outward):
            side = 1 if port == east else -1
            centre = (mid, bs[junction].y)
            # Work from the socket outwards, then reverse the whole return.
            run = range(self.junction + 2 * side, end + 2 * side, side)
            path = [*splitters.mouth(centre, port), *((x + d * u, centre[1], 0) for u in run)]
            if not outward:
                path.reverse()
            first = emit_belt(bs, belt, path)
            if outward:
                bs[first].input, bs[first].input_from_slot = junction, port
            else:
                bs[-1].output, bs[-1].output_to_slot = junction, port
            return {u: first + 2 + i if outward else first + len(run) - 1 - i for i, u in enumerate(run)}

        for discharging, sites in ((False, self.chargers), (True, self.dischargers)):
            port = east if discharging else west
            end = sites[-1] if discharging else sites[0]
            incoming = trunk(merge if discharging else split, port, end, True)
            outgoing = trunk(split if discharging else merge, port, end, False)
            for u in sites:
                charging.append_to(bs, belt, sorter, x + d * u, y, d if discharging else -d,
                                   incoming[u], outgoing[u], discharge=discharging)


def circuits(bs: list[Building]) -> dict[int, int]:
    """Trace closed, priority-correct pairs: empty overflow end -> pair count.

    Follow belt links, including direct-port T junctions and belt-to-belt
    pickup arms. Neither a signal on a loose belt nor two matching machine
    counts establish a functioning return path.
    """
    belts = {i for i, b in enumerate(bs) if 2001 <= b.item <= 2003}
    before, inputs, outputs = defaultdict(list), defaultdict(list), defaultdict(list)
    for i in belts:
        b = bs[i]
        if b.output in belts:
            before[b.output].append(i)
        elif b.output >= 0 and bs[b.output].item == 2020:
            inputs[b.output].append(i)
        if b.input >= 0 and bs[b.input].item == 2020:
            outputs[b.input].append(i)

    def chain(start, *, reverse=False):
        seen, pending = set(), [start]
        while pending:
            i = pending.pop()
            if i in belts and i not in seen:
                seen.add(i)
                pending.extend(before.get(i, ()) if reverse else (bs[i].output,))
        return seen

    def sources(end, mode):
        return frozenset(bs[i].input for i in chain(end, reverse=True) if bs[i].input >= 0
                         and bs[i].input_from_slot == 0 and bs[bs[i].input].item == charging.EXCHANGER.id
                         and bs[bs[i].input].params == mode)

    # Index the short input spurs by the trunk cell where the sorter picks up.
    pickups = {}
    for arm in bs:
        if not 2011 <= arm.item <= 2014 or arm.input not in belts or arm.output not in belts:
            continue
        for j in chain(arm.output):
            k = bs[j].output
            if k >= 0 and bs[k].item == charging.EXCHANGER.id and bs[j].output_to_slot == 2:
                pickups[arm.input] = (k, arm.filter_id)

    def sinks(start, item):
        return frozenset(pickups[i][0] for i in chain(start) if i in pickups and pickups[i][1] == item)

    merges, splits = set(), {}
    for i, ins in inputs.items():
        outs = outputs[i]
        if bs[i].filter_id or sum(bs[i].params[:4]) != 1:
            continue
        if len(ins) == 2 and len(outs) == 1:
            marked = [j for j in ins if bs[i].params[bs[j].output_to_slot]]
            if len(marked) != 1:
                continue
            feed, = set(ins) - set(marked)
            if not any(bs[k].params == (charging.FULL, 0) for k in chain(feed, reverse=True)):
                continue
            merges.add((sources(marked[0], charging.CHARGE_MODE), sinks(outs[0], charging.FULL)))
        elif len(ins) == 1 and len(outs) == 2:
            marked = [j for j in outs if bs[i].params[bs[j].input_from_slot]]
            if len(marked) != 1:
                continue
            drain, = set(outs) - set(marked)
            pair = sinks(marked[0], charging.EMPTY), sources(ins[0], charging.DISCHARGE_MODE)
            for k in chain(drain):
                if bs[k].params == (charging.EMPTY, 0):
                    splits[k] = pair
    return {k: len(c) for k, (c, d) in splits.items() if c and len(c) == len(d) and (c, d) in merges}
