"""Two opposing smelter banks served by boxes, without a logistics station.

The centre belt carries only product. A single ingredient belt can run
around the far end and serve both rows. Independent feeds from the west
and east remain available when one extractor or belt would be limiting.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import product as combinations
from math import ceil

from . import layout
from .catalog import MACHINES, Machine, Recipe
from .codec import Building
from .delivery import Delivery, delivery
from .proliferation import Spray
from .upgrades import Upgrades
from .wiring import coater


@dataclass(frozen=True)
class _Bank:
    side: int  # +1 north, -1 south
    sites: range
    west: int  # number served from the west; the remainder from the east

    def feeds(self, end: int) -> Iterator[tuple[range, layout._Lane]]:
        west = self.sites[:self.west]
        yield west, _lane(4 * self.side, range(west[-1] + 1), self.side, -2)
        if self.west < len(self.sites):
            east = self.sites[self.west:]
            yield east, _lane(4 * self.side, range(end, east[0] - 1, -1), self.side, end + 2)


def _lane(y: int, run: range, side: int, depot_x: int) -> layout._Lane:
    # Use the central machine socket, with no longitudinal belt offset.
    box = (depot_x, y, 4 if depot_x < 0 else 10)
    return layout._Lane(0, -1, (), run, y, 1 if side == 1 else 7, 0, side / layout._GRID, 1, box=box)


@dataclass(frozen=True)
class _Strip:
    recipe: Recipe
    machine: Machine
    belt: Machine
    sorter: Machine
    spray: Spray | None
    upgrades: Upgrades
    splitters: bool
    # Bank lengths and how many machines draw from each western feed.
    lengths: tuple[int, int]
    west: tuple[int, int]
    capacity: Fraction
    shared_feed: bool = False

    def fit(self, *, short=False, east_box=False) -> Candidate:
        ingredient, = self.recipe.inputs
        product, = self.recipe.outputs
        spray = self.spray
        coat_in = bool(spray and spray.coats(self.recipe, ingredient, demand=True))
        coat_out = bool(spray and spray.coats(self.recipe, product, demand=False))
        # The wide approach reserves a gap beyond the five straight coater
        # cells. A dense refit can contact the last straight cell instead.
        lead = 5 if short else 7
        first = lead if coat_in or coat_out else 1
        # Offset the south row by one cell: no two unloading arms target
        # the same pivot of the shared belt, even in the shortest strip.
        banks = tuple(_Bank(side, range(first + offset, first + offset + 3 * n, 3), west)
                      for offset, (side, n, west) in enumerate(zip((1, -1), self.lengths, self.west)))
        last = max(bank.sites[-1] for bank in banks)
        east = self.lengths != self.west
        end = last + (lead if east and coat_in else 1)
        # Paired poles cover both ends of every one-grid arm. Leave the
        # transverse coater columns and their southern turn unobstructed.
        far = max(3, end - 3 if east else last)
        steps = ceil((far - 3) / 10) if far >= 6 else 0
        xs = [3 + (far - 3) * i // steps for i in range(steps + 1)] if steps else [3]
        towers = tuple((x, y) for x in xs for y in (-5, 5))
        left, bottom, right, top = -4, -6, max(end + (5 if east else 2), 5), 7
        source = None
        cap = self.capacity
        if coat_in or coat_out:
            # A through feed passes the coater only on its outbound leg.
            # The unused north approach can house the spray requester.
            inset = self.shared_feed and spray.delivery == 'box' and not spray.self_spray
            buses = [(2, -4, 0 if self.shared_feed else 4) if coat_in else (2, 0, 0)]
            if east and coat_in:
                ys = [4 * b.side for b in banks if b.west < len(b.sites)]
                buses.append((end - 2, min(ys), max(ys)))
            source = delivery(spray, self.belt, self.sorter, station='box', stations=(), reuse=False,
                              buses=tuple(buses), towers=towers, width=right, upgrades=self.upgrades,
                              cargo_top=4, splitter_boxes=self.splitters, east_box=east_box, inset_box=inset)
            cap = min(cap, source.max_rate / spray.per_cycle(self.recipe))
            left, bottom = min(left, source.left), min(bottom, source.bottom)
            right, top = max(right, source.right), max(top, source.top)
        # The return stops at the last machine, not at the eastern boxes.
        if self.shared_feed:
            # South lane through x=end+1, eight northward steps, then
            # return west only as far as the final pickup. One trunk.
            turn = end + 1
            inputs = turn + 1 + 8 + turn - banks[0].sites[0]
            feeds = 1
        else:
            lanes = [lane for bank in banks for _, lane in bank.feeds(end)]
            inputs, feeds = sum(len(lane.run) for lane in lanes), len(lanes)
        cargo = last + 2 + inputs
        boxes = feeds + 1
        count = sum(self.lengths)
        counts = Counter({self.machine.id: count, self.sorter.id: 2 * count, 2201: len(towers),
                          self.belt.id: cargo, 2101: boxes, 2107: boxes})
        if self.splitters:
            counts[2020] += boxes
            counts[self.belt.id] += 2 * boxes
        else:
            counts[self.sorter.id] += boxes
        if source:
            counts.update(source.counts)
            counts[2313] += feeds * int(coat_in) + int(coat_out)
        estimate = layout.Estimate(right - left, top - bottom, cap, dict(counts), output_coaters=int(coat_out))
        return Candidate(self, estimate, banks, end, towers, source, left, bottom)


@dataclass(frozen=True)
class Candidate:
    strip: _Strip
    estimate: layout.Estimate
    banks: tuple[_Bank, ...]
    end: int
    towers: tuple[tuple[int, int], ...]
    source: Delivery | None
    left: int
    bottom: int
    arms = 2

    @property
    def count(self):
        return sum(self.strip.lengths)

    def _inputs(self, bs):
        """Yield each straight pickup run, preserving its travel direction."""
        s = self.strip
        item, = s.recipe.inputs
        coat = s.spray and s.spray.coats(s.recipe, item, demand=True)
        if s.shared_feed:
            north, south = self.banks
            turn = self.end + 1
            lower = _lane(-4, range(turn + 1), -1, -2)
            upper = _lane(4, range(turn, north.sites[0] - 1, -1), 1, -2)
            tail = [(turn, y, 0) for y in range(-3, 5)]
            tail.extend((x, 4, 0) for x in upper.run[1:])
            indices = layout._belt(bs, s.belt, s.sorter, lower, item, True,
                                   splitter_boxes=s.splitters, tail=tail)[0]
            if coat:
                bs.append(coater(3, -4))
            yield south, south.sites, lower, indices
            yield north, north.sites, upper, {x: indices[turn] + 8 + turn - x for x in north.sites}
            return
        for bank in self.banks:
            for sites, lane in bank.feeds(self.end):
                inputs, _ = layout._belt(bs, s.belt, s.sorter, lane, item, True, splitter_boxes=s.splitters)
                if coat:
                    bs.append(coater(lane.run[3], lane.y, 90 if lane.run.step == 1 else 270))
                yield bank, sites, lane, inputs

    def row(self) -> layout.Row:
        s = self.strip
        product, = s.recipe.outputs
        last = max(b.sites[-1] for b in self.banks)
        bs = [Building(2201, MACHINES[2201].model, x, y) for x, y in self.towers]
        output = _lane(0, range(last + 1, -1, -1), 1, -2)
        returns, _ = layout._belt(bs, s.belt, s.sorter, output, product, False, splitter_boxes=s.splitters)
        if self.estimate.output_coaters:
            bs.append(coater(3, 0))
        ingredient, = s.recipe.inputs
        for bank, sites, lane, inputs in self._inputs(bs):
            side = bank.side
            y = side * 2
            unload = output._replace(slot=7 if side == 1 else 1, dy=-side / layout._GRID)
            for x in sites:
                idx = len(bs)
                bs.append(layout.facility(s.recipe, s.machine, x, y, 0, s.spray))
                bs.append(layout._arm(s.sorter, lane, idx, inputs, x, y, True, ingredient))
                bs.append(layout._arm(s.sorter, unload, idx, returns, x, y, False, product))
        return layout._finish_row(self.estimate, bs, [], self.source, self.left, self.bottom)

    def tight_variants(self) -> Iterator[Candidate]:
        if not self.source:
            return
        yield self.strip.fit(short=True)
        spray = self.strip.spray
        if not self.strip.shared_feed and spray.delivery == 'box' and not spray.self_spray:
            yield self.strip.fit(short=True, east_box=True)

    def compact_rows(self) -> Iterator[layout.Row]:
        for candidate in self.tight_variants():
            yield candidate.row()


def candidates(recipe: Recipe, machine: Machine, belt: Machine, sorter: Machine, *,
               spray: Spray | None, upgrades: Upgrades, splitter_boxes: bool,
               constrained: bool = False) -> Iterator[Candidate]:
    """Size each disjoint feed segment first, then cap the shared return."""
    if (machine.kind != 'smelter' or recipe.kind != machine.kind
            or len(recipe.inputs) != 1 or len(recipe.outputs) != 1):
        return
    mode = layout._transport_mode('box', sorter, splitter_boxes)
    ingredient, = recipe.inputs.values()
    product = next(iter(recipe.outputs.values())) * (spray.yield_factor if spray else 1)
    unit = min(60 * machine.speed * (spray.speed_factor if spray else 1) / recipe.seconds,
               60 * upgrades.sorter_rate(sorter, 1, mode, True) / ingredient,
               60 * upgrades.sorter_rate(sorter, 1, mode, False) / product)
    feed = 60 * upgrades.belt_rate(belt, sorter, mode, True) / ingredient
    output = 60 * upgrades.belt_rate(belt, sorter, mode, False) / product
    for count in range(2, 2 * layout.MAX_COUNT + 1):
        lengths = (count + 1) // 2, count // 2
        # Compare independent banks with a single continuous cargo path.
        # Charge the extractor, incoming belt and coater only once, and
        # stop growing this alternative once its single trunk saturates.
        if count == 2 or (count - 1) * unit < min(feed, output):
            shared = _Strip(recipe, machine, belt, sorter, spray, upgrades, splitter_boxes,
                            lengths, lengths, min(count * unit, feed, output), shared_feed=True).fit()
            yield shared
            if constrained:
                yield from shared.tight_variants()
        # Split a lane only if its single feed can actually bind. Balanced
        # segments maximize the sum of independently capped machine rates.
        options = [(n, (n + 1) // 2) if n > 1 and n * unit > feed else (n,) for n in lengths]
        best = 0
        for west in combinations(*options):
            local = sum(min(w * unit, feed) + min((n - w) * unit, feed)
                        for n, w in zip(lengths, west))
            cap = min(local, output)
            if cap <= best:
                continue
            best = cap
            strip = _Strip(recipe, machine, belt, sorter, spray, upgrades, splitter_boxes, lengths, west, cap)
            candidate = strip.fit()
            yield candidate
            # Price the low-profile alternative at selection time as well.
            # Splitting a full bank into more stamps just to move its spray
            # requester should not beat an equally compact independent feed.
            if candidate.source and spray.delivery == 'box' and not spray.self_spray:
                try:
                    yield strip.fit(east_box=True)
                except ValueError:
                    pass  # no powered site for the side inlet
            if constrained:
                # Under hard caps a shorter approach may be the only feasible
                # stamp, even before the optional compaction pass.
                yield from candidate.tight_variants()
        if best >= min(output, 4 * feed):
            break
