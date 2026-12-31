"""Native belt-fed Fractionator banks with closed Hydrogen returns.

Yaw zero: product exits north (0), Hydrogen enters west (2) and leaves
through the east socket (1). Each machine has a priority junction or a
replenishing arm; fresh cargo never blocks an unprioritized return.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from math import ceil

from . import array_spray, arrays, layout, warpers
from ._fanout import Arm, Fanout, Lane, _trace
from .catalog import ITEMS, MACHINES, Machine, Research
from .chain import Stage
from .codec import Building
from .delivery import Delivery, delivery, transfer
from .fractionation import DEUTERIUM, FRACTIONATOR, HYDROGEN, Fractionation, rates
from .fractionator_banks import Bank, mouth as _mouth
from .packing import MAX_HEIGHT, MAX_WIDTH
from .proliferation import Spray
from .stations import STATION_PITCH, station_params
from .upgrades import Upgrades
from .wiring import coater, emit_belt

_HUB = {'ils': 2104, 'pls': 2103}
_ITEMS = (HYDROGEN, DEUTERIUM)
_POLE = MACHINES[2201]


def _connect(bs, belt, src, dst, path):
    """Connect a return port to a Fractionator input, with two rigid fittings each."""
    a, b = bs[src], bs[dst]
    first = emit_belt(bs, belt, [*_mouth(a.x, a.y, 1), *path, *reversed(_mouth(b.x, b.y, 2))])
    bs[first].input, bs[first].input_from_slot = src, 1
    bs[-1].output, bs[-1].output_to_slot = dst, 2
    return first


def _individual(bs, belt, sorter, machines, xs, y, fresh):
    for machine, x in zip(machines, xs):
        path = [(x + 3, y - v, 0) for v in range(3)]
        path.extend((u, y - 3, 0) for u in range(x + 3, x - 4, -1))
        path.extend((x - 3, y - v, 0) for v in range(2, -1, -1))
        first = _connect(bs, belt, machine, machine, path)
        # Past the two mouth nodes, the central return cell is directly
        # opposite the fresh lane. Never put cargo into the product tap.
        transfer(bs, sorter, fresh[x], first + 2 + len(path) // 2, HYDROGEN)


def _shared(bs, belt, sorter, machines, xs, y, fresh):
    # Adjacent machines are connected in series. Only the last outlet turns
    # back. Each fresh-H arm crosses three cells to its own straight pickup.
    for i, (machine, x) in enumerate(zip(machines, xs)):
        prev = xs[i - 1]
        if i:
            path = [(u, y, 0) for u in range(prev + 3, x - 2)]
        else:
            path = [(prev + 3, y - v, 0) for v in range(3)]
            path.extend((u, y - 3, 0) for u in range(prev + 3, x - 5, -1))
            path.extend(((x - 4, y - 2, 0), (x - 4, y - 1, 0), (x - 4, y, 0), (x - 3, y, 0)))
        _connect(bs, belt, machines[i - 1], machine, path)
        transfer(bs, sorter, fresh[x - 3], len(bs) - 3, HYDROGEN, reach=3)


def _collect(bs, belt, sorter, machines, xs, y, trunk, model):
    for machine, x in zip(machines, xs):
        first = emit_belt(bs, belt, _mouth(x, y, 0))
        bs[first].input, bs[first].input_from_slot = machine, 0
        if model.collect_by_sorter:
            transfer(bs, sorter, first + 1, trunk[x], DEUTERIUM, reach=2 if model.loop == 'shared' else 1)
        else:
            # The product belt runs west. Join from the south, not the
            # straight input already occupied by the next machine's cargo.
            bs[first + 1].output, bs[first + 1].output_to_slot = trunk[x], 2


@dataclass(frozen=True)
class _Request:
    stage: Stage
    belt: Machine
    sorter: Machine
    station: str
    upgrades: Upgrades
    warpers: str
    splitter_boxes: bool
    model: Fractionation

    @property
    def spray(self) -> Spray | None:
        spray = self.stage.spray
        return spray if spray and spray.needs_supply(self.stage.recipe) else None

    @property
    def shared(self) -> bool:
        return self.model.loop == 'shared'

    @property
    def opposed(self) -> bool:
        return self.model.loop == 'opposed'

    @property
    def cargo(self) -> tuple[int, ...]:
        if self.opposed:
            return (HYDROGEN,) * self.model.feeds + (DEUTERIUM,) * 2
        return _ITEMS

    @property
    def paint(self) -> tuple[bool, ...]:
        spray = self.spray
        return tuple(bool(spray and spray.coats(self.stage.recipe, i)) for i in self.cargo)


@dataclass(frozen=True)
class _Head:
    arms: tuple[Arm, ...]
    towers: tuple[tuple[int, int], ...]
    source: Delivery | array_spray.Delivery | None
    reuse: int | None
    feeds: tuple[warpers.Feed, ...]
    stock: tuple[tuple[int, int], ...]
    counts: dict[int, int]
    left: int
    bottom: int
    right: int
    top: int


def _opposed_leads(req, start):
    """Fan the outside Deuterium returns around one or two fresh lanes."""
    feeds = ((11, 2), (9, -2)) if req.model.feeds == 2 else ((11, 1),)
    paths = []
    for port, y in (*feeds, (0, 5), (8, -5)):
        if req.station not in _HUB:
            paths.append(Lane(-1, (), y))
        elif port in (9, 11):
            paths.append(_trace(port, 1, ((4, port - 10), (4, y), (start, y))))
        else:
            paths.append(_trace(port, 1, ((1, 4 if y > 0 else -4), (1, y), (start, y))))
    return tuple(paths)


def _fan(req, size, dense):
    """Reserve the north-west corner for spray and warper service."""
    hub = req.station in _HUB
    start = (16 if req.spray else 10) if hub else (7 if req.spray else 5)
    start -= 2 if dense else 0
    arms = []
    for j in (0, -1, 1, -2, 2)[:size]:
        y = j * (10 if dense else 12) - (4 if hub and req.shared else 0)
        fresh, product = (y + 3, y + 4) if req.shared else (y - 4, y + 3)
        if req.opposed:
            lanes = _opposed_leads(req, start)
        elif not hub:
            lanes = (Lane(-1, (), fresh), Lane(-1, (), product))
        elif j == 0:
            lanes = tuple(_trace(port, 1, ((4, port - 10), (4, h), (start, h)))
                          for port, h in ((9, fresh), (10 if req.shared else 11, product)))
        else:
            sign = 1 if j > 0 else -1
            lanes = []
            for k, h in enumerate((fresh, product)):
                order = (abs(j) - 1) * 2 + (k if sign > 0 else 1 - k)
                port = order if sign > 0 else 8 - order
                x = 1 - order if order < 3 else -4
                corner = (x, sign * (4 if order < 3 else 1))
                lanes.append(_trace(port, 1, (corner, (x, h), (start, h))))
            lanes = tuple(lanes)
        tower = (7, y + int(req.shared)) if hub else (1, 0)
        if req.opposed:
            tower = (7, 3) if hub else (1, 4)
        arms.append(Arm(start, y, 1, lanes, tower))
    towers = tuple(a.tower for a in arms)
    if req.opposed:
        x, y = towers[0]
        towers += ((x, -y),)
    used = list(towers)
    used.extend((x, y) for a in arms for lane in a.lanes for x, y, _ in lane.lead[2:])
    ports = frozenset(l.port for a in arms for l in a.lanes)
    if len(set(used)) != len(used) or (hub and len(ports) != len(req.cargo) * size):
        raise ValueError('overlapping Fractionator station approaches')
    return Fanout(tuple(arms), ports, frozenset(used)), towers


def _head(req: _Request, size: int, dense: bool) -> _Head | None:
    fan, towers = _fan(req, size, dense)
    arms, station, spray = fan.arms, req.station, req.spray
    hub = station in _HUB
    box = station == 'box'
    source = reuse = None
    feeds = stock = ()
    counts = Counter({2201: len(towers)})
    left, right = (-5, STATION_PITCH[station] - 5) if hub else ((-4, 6) if box else (0, 6))
    bottom = min(a.y for a in arms) - (5 if req.shared else 6)
    top = max(a.y for a in arms) + 7
    if req.opposed:
        bottom, top = -9, 10
    if box:
        n = len(req.cargo)
        counts.update({2101: n, 2107: n, 2020 if req.splitter_boxes else req.sorter.id: n})
        if req.splitter_boxes:
            counts[req.belt.id] += 2 * n
        top = max(top, 9 if req.shared else 7)
    if hub:
        counts[_HUB[station]] = 1
        counts[req.belt.id] += sum(len(l.lead) for a in arms for l in a.lanes)
        if spray and spray.delivery == station and 2 not in fan.ports:
            reuse = 2
        service = station, spray, None, _ITEMS, req.warpers, req.belt, req.sorter
        primary = arrays._warpers(fan, reuse, *service)
        if primary is None:
            return None
        feeds, stock = primary
    if spray:
        painted = [l.y for a in arms for l, coat in zip(a.lanes, req.paint) if coat]
        counts[2313] = len(painted)
        if hub:
            clear = max(3, *(v for _, v in fan.occupied), *(f.top - 1 for f in feeds))
            try:
                source = array_spray.route(spray, req.belt, req.sorter, station=station, reuse_port=reuse,
                                           buses=((11, min(painted), max(painted)),), towers=towers,
                                           upgrades=req.upgrades, clear_y=clear + int(spray.self_spray), turn_y=0)
            except ValueError:
                return None
            fitted = arrays._warpers(fan, reuse, station, spray, source, _ITEMS,
                                      req.warpers, req.belt, req.sorter)
            if fitted is None:
                return None
            feeds, stock = fitted
        else:
            source = delivery(spray, req.belt, req.sorter, station=station, stations=(), reuse=False,
                              buses=((2, min(painted), max(painted)),), towers=towers, width=right,
                              upgrades=req.upgrades, cargo_top=5 if req.opposed else 4,
                              splitter_boxes=req.splitter_boxes)
    for extra in (source, *feeds):
        if extra:
            counts.update(extra.counts)
            left, bottom = min(left, extra.left), min(bottom, extra.bottom)
            right, top = max(right, extra.right), max(top, extra.top)
    if hub:
        top = max(top, bottom + STATION_PITCH[station])
    if top - bottom > MAX_HEIGHT:
        return None
    return _Head(arms, towers, source, reuse, feeds, stock, dict(counts), left, bottom, right, top)


@dataclass(frozen=True)
class Candidate:
    request: _Request
    head: _Head
    length: int
    pitch: int
    estimate: layout.Estimate
    bank: Bank | None = None

    @property
    def fractionation(self) -> Fractionation:
        return self.request.model

    @property
    def count(self) -> int:
        return self.length * self.arms

    @property
    def arms(self) -> int:
        return len(self.head.arms)

    @property
    def warpers_fitted(self) -> bool:
        return self.request.station in _HUB

    @property
    def open_warpers(self) -> int:
        return sum(f.depot is None for f in self.head.feeds)

    def row(self) -> layout.Row:
        r, h = self.request, self.head
        hub = r.station in _HUB
        bs, ports = [], []
        if hub:
            need = [HYDROGEN]
            bindings = {l.port: item if item == HYDROGEN else 0
                        for a in h.arms for l, item in zip(a.lanes, r.cargo, strict=True)}
            if h.reuse is not None:
                need.append(r.spray.item)
                bindings[h.reuse] = r.spray.item
            settings = station_params(r.station, need, [DEUTERIUM], bindings, output_stack=r.upgrades.station_stack)
            machine = MACHINES[_HUB[r.station]]
            bs.append(Building(machine.id, machine.model, 0, 0, params=settings))
        bs.extend(Building(_POLE.id, _POLE.model, *site) for site in h.towers)
        for arm in h.arms:
            if not self.bank:
                start = arm.x + (4 if r.shared else 3)
                xs = range(start, start + self.pitch * self.length, self.pitch)
                machines = range(len(bs), len(bs) + self.length)
                bs.extend(Building(FRACTIONATOR.id, FRACTIONATOR.model, x, arm.y) for x in xs)
            trunks = []
            for lead, item, paint in zip(arm.lanes, r.cargo, r.paint, strict=True):
                incoming = item == HYDROGEN
                stop = self.bank.turn + (-1 if incoming else 1) if self.bank else xs[-1] + 2
                run = range(arm.x if hub else 0, stop)
                box = None
                if r.station == 'box':
                    box = (0, lead.y + 2, 7) if r.shared and not incoming else (-2, lead.y, 4)
                if not hub and not incoming:
                    run = run[::-1]
                lane = layout._Lane(0, lead.port, lead.lead, run, lead.y, 0, 0, 0, 1, box=box)
                indices, edge = layout._belt(bs, r.belt, r.sorter, lane, item, incoming,
                                             splitter_boxes=r.splitter_boxes)
                trunks.append(indices)
                if r.station == 'none':
                    role = 'input' if incoming else 'output'
                    ports.append(f'west {role} ({edge.x - h.left},{edge.y - h.bottom}): {ITEMS[item]} [{item}]')
                if paint:
                    bs.append(coater(12 if hub else 3, lead.y))
            if self.bank:
                self.bank.append_to(bs, r.belt, trunks)
                continue
            if r.shared:
                _shared(bs, r.belt, r.sorter, machines, xs, arm.y, trunks[0])
                bs.extend(Building(_POLE.id, _POLE.model, x - 3, arm.y - 1) for x in xs)
            else:
                _individual(bs, r.belt, r.sorter, machines, xs, arm.y, trunks[0])
                bs.extend(Building(_POLE.id, _POLE.model, x, arm.y + 4) for x in xs)
            _collect(bs, r.belt, r.sorter, machines, xs, arm.y, trunks[1], r.model)
        if hub:
            exposed = arrays.finish(bs, h.source, h.feeds, h.stock, h.left, h.bottom)
            e = self.estimate
            return layout.Row(e.width, e.height, e.capacity, e.counts.copy(), bs, exposed,
                              output_coaters=e.output_coaters)
        return layout._finish_row(self.estimate, bs, ports, h.source, h.left, h.bottom)

    def compact_rows(self) -> Iterator[layout.Row]:
        head = _head(self.request, self.arms, True)
        if head:
            yield _candidate(self.request, head, self.length, True).row()


def _candidate(req: _Request, head: _Head, n: int, dense: bool) -> Candidate:
    arms = len(head.arms)
    cap = arms * req.model.capacity(n)
    if head.source:
        cap = min(cap, head.source.max_rate / req.stage.spray.per_cycle(req.stage.recipe))
    if req.opposed:
        start = head.arms[0].x
        bank = Bank(req.model, n, 7 if dense else 8, start + 2)
        counts = bank.counts(req.belt)
        counts.update(head.counts)
        offset = start if req.station in _HUB else 0
        counts[req.belt.id] += (bank.turn - 1 - offset) * req.model.feeds + (bank.turn + 1 - offset) * 2
        estimate = layout.Estimate(max(head.right, bank.right) - head.left, head.top - head.bottom,
                                   cap, dict(counts), output_coaters=sum(req.paint[-2:]))
        return Candidate(req, head, n, bank.pitch, estimate, bank)
    pitch = (6 if req.shared else 7) + int(not dense)
    arm = head.arms[0]
    last = arm.x + (4 if req.shared else 3) + (n - 1) * pitch
    width = max(head.right, last + 5) - head.left
    counts = Counter(head.counts)
    counts[FRACTIONATOR.id] += n * arms
    counts[2201] += n * arms
    counts[req.sorter.id] += n * arms * (1 + int(req.model.collect_by_sorter))
    trunks = 2 * (last + 2 - (arm.x if req.station in _HUB else 0))
    # The shared loop starts with one 19-node turn-around. Each additional
    # machine extends the south return by `pitch`, and the north run by
    # `pitch - 1` (two fittings on each side, no belt at the machine centre).
    loop = 19 + (2 * pitch - 1) * (n - 1) if req.shared else 17 * n
    counts[req.belt.id] += arms * (trunks + loop + 2 * n)
    estimate = layout.Estimate(width, head.top - head.bottom, cap, dict(counts),
                               output_coaters=arms * int(req.paint[1]))
    return Candidate(req, head, n, pitch, estimate)


def _banks(req: _Request, size: int, constrained: bool, limit: int | None) -> Iterator[Candidate]:
    """Try closer spacing early when a hard constraint may exclude the normal bank."""
    model = req.model
    maximum = ceil(min(model.feed, model.drain) / model.per_machine)
    if req.opposed:
        maximum = max(2, min(ceil(model.feed / model.per_machine) + 1,
                             2 * ceil(model.drain / 2 / model.per_machine)))
    start = 2 if req.opposed else 1
    for dense in (False, True):
        head = _head(req, size, dense)
        if not head:
            continue
        for n in range(start, maximum + 1):
            candidate = _candidate(req, head, n, dense)
            e = candidate.estimate
            if e.width > MAX_WIDTH or (limit is not None and sum(e.counts.values()) > limit):
                break
            yield candidate
            if e.capacity < size * model.capacity(n):
                if not constrained:
                    return  # shared coater feed saturated; a tighter pitch cannot help
                break
            if not constrained:
                # Even with no building cap, the equatorial width limit can
                # bind. Try the tighter pitch only for otherwise missing sizes.
                start = n + 1
        if start > maximum:
            return


def candidates(stage: Stage, belt: Machine, sorter: Machine, station: str, research: Research,
               *, warpers: str, loop_mode: str, joint: bool, constrained: bool,
               limit: int | None) -> Iterator[Candidate]:
    """Compare physical designs; all cargo and recycle belts use the selected tier."""
    split = station == 'box' and sorter.id != 2014 and 87 in research.recipes
    loops = ('individual', 'shared', 'opposed') if joint else ('individual',)
    if loop_mode == 'opposed' and 87 not in research.recipes:
        raise ValueError('opposed Fractionators require Splitter research (recipe 87)')
    if loop_mode != 'auto':
        loops = (loop_mode,)
    for loop in loops:
        if loop == 'opposed':
            if 87 not in research.recipes:
                continue
            collectors = (False,)
        elif loop == 'shared':
            collectors = (True,)
        else:
            collectors = (False, True) if sorter.id == 2014 else (False,)
        for collect in collectors:
            for boxes in (False, True) if split else (False,):
                model = rates(belt, sorter, station, research.upgrades, stage.spray, loop=loop,
                              collect_by_sorter=collect, splitter_boxes=boxes, pilers=120 in research.recipes)
                req = _Request(stage, belt, sorter, station, research.upgrades, warpers, boxes, model)
                for size in range(1, 6 if joint and station in _HUB and not req.opposed else 2):
                    yield from _banks(req, size, constrained, limit)
