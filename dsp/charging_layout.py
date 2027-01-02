"""Belt-fed Energy Exchanger rows and multi-line logistics stations.

A short input spur feeds each exchanger from the incoming cell trunk.
The opposite socket goes straight onto the return belt, so that collector
always carries single cargo. Balanced lines add priority return circuits.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from . import arrays, charging, exchange_loop, layout
from ._fanout import Arm, Lane
from .catalog import ITEMS, MACHINES, STATION_SLOTS, Machine, Research
from .chain import Stage
from .charging import EMPTY, FULL, EXCHANGER
from .codec import Building
from .delivery import Delivery, delivery
from .packing import MAX_HEIGHT, MAX_WIDTH
from .proliferation import Spray
from .stations import station_params
from .upgrades import Upgrades
from .wiring import coater

_POLE = MACHINES[2201]


@dataclass(frozen=True)
class _Request:
    stage: Stage
    belt: Machine
    sorter: Machine
    station: str
    upgrades: Upgrades
    warpers: str
    splitter_boxes: bool
    balanced: bool
    projected: bool

    def loop(self, sites):
        # A compressed longitude grid can close the gap between the
        # splitter and the upper housing. Seven cells clear even at 0.845x.
        return exchange_loop.Loop(sites, 7 if self.projected else 6)

    @property
    def discharging(self):
        return self.stage.recipe == charging.DISCHARGING

    @property
    def items(self):
        return (FULL, EMPTY) if self.discharging else (EMPTY, FULL)

    @property
    def lanes(self):
        return exchange_loop.LANES if self.balanced else charging.LANES

    @property
    def spray(self) -> Spray | None:
        s = self.stage.spray
        return s if s and s.needs_supply(self.stage.recipe) else None

    @property
    def coated(self) -> frozenset[int]:
        s = self.spray
        return frozenset(i for i in self.items if s and s.coats(self.stage.recipe, i))

    @property
    def limits(self) -> tuple[Fraction, Fraction]:
        """Per machine and per physical feed/collector pair, items/min."""
        mode = layout._transport_mode(self.station, self.sorter, self.splitter_boxes)
        u, sorter = self.upgrades, self.sorter
        # The local loop can supply *all* pickups from unstacked port
        # returns; a station's stacking setting never piles those cells.
        stack = 1 if self.balanced else u.lane_stack(sorter, mode, True)
        arm = u.return_rate(sorter, 1, stack)
        feed = u.belt_rate(self.belt, sorter, mode, True)
        drain = self.belt.speed
        if mode == 'box':
            drain = min(drain, u.sorter_rate(sorter, 1, 'none', True))
        return min(charging.rate(self.stage.spray), 60 * arm), 60 * min(feed, drain)


@dataclass(frozen=True)
class _Head:
    """Fixed cargo approach and auxiliary equipment, shared across lengths."""

    arms: tuple[Arm, ...]
    hub: arrays._Head | None
    supply: Delivery | None
    counts: dict[int, int]
    left: int
    bottom: int
    right: int
    top: int


def _heads(r: _Request, multi: bool, tight: bool) -> Iterator[_Head]:
    belt, sorter, spray, coated = r.belt, r.sorter, r.spray, r.coated
    lower, upper = r.lanes
    bottom, top = lower - 2, upper + 3
    if r.station in STATION_SLOTS:
        # Approach through two adjacent sockets, then spread the two belts
        # after the coaters to leave a full Exchanger footprint between them.
        args = ((-1, 0), r.items, frozenset(r.items[:1]), coated, r.station, spray,
                belt, sorter, r.upgrades, r.warpers, (-bottom, top))
        heads = arrays._heads(*args)
        # Price the actual spray approach before choosing the bank. The
        # later compact pass changes exchanger pitch, not station sockets.
        if spray and (spray.delivery == r.station or (tight and spray.delivery == 'box' and not spray.self_spray)):
            heads += arrays._heads(*args, short=True)
        for h in heads:
            if not multi and len(h.fan.arms) != 1:
                continue
            arms = h.fan.arms
            lo, hi = h.bottom, h.top
            if r.balanced:
                # Keep station sockets, necks, coater strips and poles fixed.
                # Widen the lane bundles only after the last shared bend.
                arms = tuple(a._replace(y=a.y * 4 // 3) for a in arms)
                lo = min(lo, min(a.y for a in arms) + bottom)
                hi = max(hi, max(a.y for a in arms) + top)
            yield _Head(arms, h, None, h.counts, h.left, lo, h.right, hi)
        return

    box = r.station == 'box'
    lanes = (Lane(-1, (), lower), Lane(-1, (), upper))
    arm = Arm(0, 0, 1, lanes, (1, 0))
    counts = Counter({2201: 1})
    left, right = (-4 if box else 0), 6
    if box:
        counts.update({2101: 2, 2107: 2, 2020 if r.splitter_boxes else sorter.id: 2})
        if r.splitter_boxes:
            counts[belt.id] += 4
    supply = None
    if spray:
        ys = [lane.y for item, lane in zip(r.items, lanes) if item in coated]
        counts[2313] = len(ys)
        supply = delivery(spray, belt, sorter, station=r.station, stations=(), reuse=False,
                          buses=((2, min(ys), max(ys)),), towers=(arm.tower,), width=right,
                          upgrades=r.upgrades, cargo_top=upper, splitter_boxes=r.splitter_boxes)
        counts.update(supply.counts)
        left, bottom = min(left, supply.left), min(bottom, supply.bottom)
        right, top = max(right, supply.right), max(top, supply.top)
    yield _Head((arm,), None, supply, dict(counts), left, bottom, right, top)


@dataclass(frozen=True)
class Candidate:
    request: _Request
    head: _Head
    sites: tuple[range, ...]  # units per arm; a balanced unit is a matched pair
    left: int
    estimate: layout.Estimate

    @property
    def arms(self) -> int:
        return len(self.head.arms)

    @property
    def count(self) -> int:
        return sum(map(len, self.sites)) * (2 if self.request.balanced else 1)

    @property
    def warpers_fitted(self) -> bool:
        return self.head.hub is not None

    @property
    def open_warpers(self) -> int:
        return sum(f.depot is None for f in self.head.hub.warps) if self.head.hub else 0

    def row(self) -> layout.Row:
        r, h, hub = self.request, self.head, self.head.hub
        bs, ports = [], []
        feed, product = r.items
        if hub:
            requested = [feed]
            bindings = {lane.port: item for a in h.arms for lane, item in zip(a.lanes, (feed, 0))}
            if hub.reuse_port is not None:
                requested.append(r.spray.item)
                bindings[hub.reuse_port] = r.spray.item
            settings = station_params(r.station, requested, [product], bindings, output_stack=r.upgrades.station_stack)
            unit = MACHINES[arrays._HUB[r.station]]
            bs.append(Building(unit.id, unit.model, 0, 0, params=settings))
        for a, sites in zip(h.arms, self.sites, strict=True):
            d = a.direction
            bs.append(Building(_POLE.id, _POLE.model, *a.tower))
            if hub and (r.spray or r.balanced):
                # Bridge the longer coater approach. Exchangers are grid
                # nodes and power the rest of the bank and its intake arms.
                bs.append(Building(_POLE.id, _POLE.model, a.x + d, a.y))
            loop = r.loop(sites) if r.balanced else None
            trunks = []
            for neck, item, offset in zip(a.lanes, r.items, r.lanes, strict=True):
                incoming = item == feed
                y = a.y + d * offset
                step = 1 if y > neck.y else -1
                lead = neck.lead + tuple((a.x, v, 0) for v in range(neck.y, y, step))
                length = loop.junction + 1 if loop else sites[-1] + 2
                run = range(a.x, a.x + d * length, d)
                tail = loop.tail(a.x, a.y, d, incoming) if loop else ()
                if not hub and not incoming and not tail:
                    run = run[::-1]
                box = (-2, y, 4) if r.station == 'box' else None
                lane = layout._Lane(0, neck.port, lead, run, y, 0, 0, 0, 1, box=box)
                indices, edge = layout._belt(bs, r.belt, r.sorter, lane, item, incoming,
                                             splitter_boxes=r.splitter_boxes, tail=tail)
                trunks.append(indices)
                if r.station == 'none':
                    role = 'input' if incoming else 'output'
                    ports.append(f'west {role} ({edge.x - self.left},{edge.y - h.bottom}): {ITEMS[item]} [{item}]')
                if item in r.coated:
                    bs.append(coater(d * 12 if hub else 3, neck.y, 90 if d == 1 else 270))
            if loop:
                joint = a.x + d * loop.junction
                loop.append_to(bs, r.belt, r.sorter, a.x, a.y, d, trunks[0][joint] + 2, trunks[1][joint] - 2)
            else:
                for u in sites:
                    x = a.x + d * u
                    charging.append_to(bs, r.belt, r.sorter, x, a.y, d, trunks[0][x], trunks[1][x],
                                       discharge=r.discharging)
        if not hub:
            return layout._finish_row(self.estimate, bs, ports, h.supply, self.left, h.bottom)
        exposed = arrays.finish(bs, hub.supply, hub.warps, hub.stock, self.left, h.bottom)
        e = self.estimate
        return layout.Row(e.width, e.height, e.capacity, e.counts.copy(), bs, exposed,
                          output_coaters=e.output_coaters)

    def compact_rows(self) -> Iterator[layout.Row]:
        yield _candidate(self.request, self.head, sum(map(len, self.sites)), True).row()


def _candidate(r: _Request, h: _Head, count: int, dense: bool) -> Candidate:
    pitch = charging.PITCH + int(not dense)
    first = charging.MARGIN + (1 if h.hub else 2)
    if not h.hub and r.items[1] in r.coated and not r.balanced:
        # The coater at (3,4) must clear the 11.7 m upper housing even
        # on compressed longitudinal grids. The inlet is farther away.
        first = 11
    arms = len(h.arms)
    # Balance the actual installed count, rather than rounding every line
    # up and charging for otherwise unused 54–108 MW machines.
    length, extra = divmod(count, arms)
    sites = tuple(range(first, first + pitch * (length + int(i < extra)), pitch) for i in range(arms))
    bill = Counter(h.counts)
    machines = count * (2 if r.balanced else 1)
    bill[EXCHANGER.id] += machines
    bill[r.sorter.id] += machines
    if h.hub and (r.spray or r.balanced):
        bill[2201] += arms
    bill[r.belt.id] += machines * charging.STUBS
    left, right = h.left, h.right
    per, line = r.limits
    cap = Fraction(0)
    for a, xs in zip(h.arms, sites, strict=True):
        bill[r.belt.id] += sum(abs(a.y + a.direction * offset - neck.y)
                               for offset, neck in zip(r.lanes, a.lanes))
        if r.balanced:
            loop = r.loop(xs)
            loop.bill(bill, r.belt)
            bill[r.belt.id] += 2 * (loop.junction + 1)
            extent = loop.dischargers[-1] + charging.MARGIN
        else:
            bill[r.belt.id] += 2 * (xs[-1] + 2)
            extent = xs[-1] + charging.MARGIN
        if a.direction == 1:
            right = max(right, a.x + extent)
        else:
            left = min(left, a.x - extent)
        cap += min(len(xs) * per, line)
    source = h.hub.supply if h.hub else h.supply
    if source:
        cap = min(cap, source.max_rate / r.stage.spray.per_cycle(r.stage.recipe))
    e = layout.Estimate(right - left, h.top - h.bottom, cap, dict(bill),
                        output_coaters=arms * int(r.items[1] in r.coated))
    return Candidate(r, h, sites, left, e)


def candidates(stage: Stage, belt: Machine, sorter: Machine, station: str, research: Research, *,
               warpers: str, multi: bool, limit: int | None, constrained: bool,
               balanced: bool = False, projected: bool = False) -> Iterator[Candidate]:
    def fits(bank):
        e = bank.estimate
        return e.width <= MAX_WIDTH and (limit is None or sum(e.counts.values()) <= limit)

    split = station == 'box' and sorter.id != 2014 and 87 in research.recipes
    for boxes in (False, True) if split else (False,):
        r = _Request(stage, belt, sorter, station, research.upgrades, warpers, boxes, balanced, projected)
        per, line = r.limits
        for h in _heads(r, multi, constrained):
            if h.top - h.bottom > MAX_HEIGHT:
                continue
            arms = len(h.arms)
            upper = arms * line
            source = h.hub.supply if h.hub else h.supply
            if source:
                upper = min(upper, source.max_rate / stage.spray.per_cycle(stage.recipe))
            for count in range(arms, arms * ceil(line / per) + 1):
                bank = _candidate(r, h, count, False)
                regular = fits(bank)
                if regular:
                    yield bank
                if constrained or not regular:
                    # A shorter bank may be the only one that fits even
                    # before the optional compaction pass.
                    bank = _candidate(r, h, count, True)
                    if not fits(bank):
                        break
                    yield bank
                if bank.estimate.capacity >= upper:
                    break
