"""Optional second pass over *selected* arrays and box rows, never their rates.

Use the actual codec selection, not the repeat pitch, as the tight rectangle.
The ground raster measures use of cells, not clearance for future placement.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import product
from math import ceil, floor
from typing import TYPE_CHECKING

from .catalog import AUX_MACHINES, MACHINES
from .codec import bounds
from .layout import Row
from .packing import MAX_HEIGHT, MAX_WIDTH
from .station_flow import summarize

if TYPE_CHECKING:
    from .allocation import Choice
    from .optimizer import Module, Result


@dataclass(frozen=True)
class Shape:
    width: int
    height: int
    occupied: int

    @property
    def area(self) -> int:
        return self.width * self.height

    @property
    def empty(self) -> int:
        return self.area - self.occupied

    @property
    def imbalance(self) -> int:
        return abs(self.width - self.height)


@dataclass(frozen=True)
class Compaction:
    """One comparison per distinct stamp, in Result.modules order."""

    before: Shape
    after: Shape
    tested: int
    reason: str
    preference: str

    @property
    def changed(self) -> bool:
        return self.before != self.after


# Inclusive integer cell centres inside the vanilla build colliders at yaw 0.
# Derived at equatorial pitch from DSP Workshop catalog 0.10.35.29659 (MIT;
# see docs/blueprint-format.md). Station bases are crosses, not filled 7x7s.
_SMALL = ((-1, 1, -1, 1),)
_HUB = ((-3, 3, -2, 2), (-2, 2, -3, 3))
_BOXES = {
    "assembler": _SMALL, "smelter": _SMALL, "box": _SMALL, "fractionator": _SMALL,
    # The flat splitter's cross reaches 1.19 m, less than one grid cell.
    "splitter": ((0, 0, 0, 0),), "piler": ((0, 0, -1, 1),), "exchanger": ((-3, 3, -3, 3),),
    "ils": _HUB, "pls": _HUB, "receiver": _HUB, "lab": ((-2, 2, -2, 2),),
    "coater": ((0, 0, -1, 1),), "refinery": ((-1, 1, -3, 2),),
    "chemical": ((-3, -1, -1, 1), (-2, 3, -1, 2)), "collider": ((-4, 3, -2, 2),),
}
_KINDS = {i: m.kind for i, m in (MACHINES | AUX_MACHINES).items()} | {2208: "receiver"}


@lru_cache(maxsize=64)
def _mask(kind, turns):
    cells = set()
    for l, r, b, t in _BOXES.get(kind, ((0, 0, 0, 0),)):
        cells.update(product(range(l, r + 1), range(b, t + 1)))
    for _ in range(turns):
        cells = {(y, -x) for x, y in cells}
    return cells


def measure(row: Row) -> Shape:
    """Count the union of ground cells inside the serialized drag selection."""
    left, bottom, width, height = bounds(row.buildings)
    occupied = set()
    for b in row.buildings:
        # Port nodes are slightly above the surface. Elevated belts, upper labs
        # and stacked distributors are not additional ground footprints.
        if b.z > 0.101:
            continue
        kind = _KINDS[b.item]
        if kind == "sorter" and b.x2 is not None and b.y2 is not None:
            dx, dy = b.x2 - b.x, b.y2 - b.y
            if b.z2 is not None and b.z2 > 0.101:
                continue
            steps = max(1, ceil(max(abs(dx), abs(dy)) * 16))
            for i in range(steps + 1):
                occupied.add((floor(b.x + dx * i / steps + 0.5), floor(b.y + dy * i / steps + 0.5)))
        else:
            x, y = floor(b.x + 0.5), floor(b.y + 0.5)
            for u, v in _mask(kind, round(b.yaw / 90) % 4):
                occupied.add((x + u, y + v))
    used = sum(left <= x < left + width and bottom <= y < bottom + height for x, y in occupied)
    return Shape(width, height, used)


def _roles(result: Result, module: Module):
    """Allow rerouted ports and new belts/poles, not changed services or modes."""
    flow = summarize(replace(result, product=module.icon, modules=(module,)))
    hubs = Counter((h.kind, h.warpers, tuple(sorted(h.storage)),
                    tuple(sorted((p.item, p.role, p.stack, p.capacity) for p in h.ports)))
                   for h in flow.hubs)
    machines = Counter((b.item, b.model, b.recipe, b.params, b.filter_id) for b in module.row.buildings
                       if b.item not in (module.belt.id, 2201, 2103, 2104))
    exposed = Counter(port.partition(" (")[0] for port in module.row.ports)
    # Counts alone cannot distinguish a moved layer from a preserved tower.
    # Compare the vertical sequence and relative parent links in arm order.
    stacks = ()
    if module.lab_layers:
        stacks = tuple((b.z, i - b.input if b.input >= 0 else None)
                       for i, b in enumerate(module.row.buildings) if b.item == module.machine.id)
    return hubs, machines, exposed, stacks


@dataclass(frozen=True)
class _Option:
    module: Module
    shape: Shape
    score: int


def _score(shape: Shape, before: Shape, extra: int, dense: bool) -> int:
    # Cap occupancy credit at the original: adding belts cannot buy points
    # by merely covering empty cells. Balance also penalizes routing growth
    # and expresses the axis difference in cells squared, like the area.
    unused = shape.area - min(shape.occupied, before.occupied)
    return unused if dense else unused + shape.imbalance ** 2 + max(0, extra)


def _box_rows(result: Result, module: Module):
    """Shorten closed rows without changing sockets, lanes, or depot roles."""
    from .layout import row

    stage = module.stage
    spray = stage.spray
    sideways = spray and spray.delivery == 'box' and not spray.self_spray and stage.spray_rate
    for approach in ('short', 'side') if sideways else ('short',):
        try:
            yield row(stage.recipe, module.machine, module.belt, module.sorter, 'box',
                      len(module.lab_layers) or module.count, spray=spray, upgrades=result.research.upgrades,
                      lab_layers=module.lab_layers or None, splitter_boxes=2020 in module.row.counts,
                      box_fit=approach)
        except ValueError:
            continue  # In particular, a sideways spray source needs power.


def _options(result: Result, module: Module, array, dense: bool):
    before = measure(module.row)
    options = [_Option(module, before, _score(before, before, 0, dense))]
    box_row = (result.station == 'box' and module.design == 'row' and module.stage.recipe.id != 0
               and not module.row.ports and len(module.stage.inputs) < 6)
    if array is None and not box_row:
        return options, 0, "not a parallel array"

    from .compact_arrays import COLLIDER_MAX_HEIGHT, candidates
    from .planet import latitude

    tall_allowed = module.machine.kind == "collider" and module.design == "array"
    max_height = COLLIDER_MAX_HEIGHT if tall_allowed else MAX_HEIGHT
    tested = 0
    roles = _roles(result, module)
    try:
        variants = (_box_rows(result, module) if box_row else
                    array.compact_rows() if hasattr(array, "compact_rows") else
                    candidates(array, warpers=array.warpers, upgrades=result.research.upgrades,
                               allow_tall=tall_allowed))
        for row in variants:
            tested += 1
            original = None
            center = result.latitude
            if tall_allowed and row.height > MAX_HEIGHT and center is None:
                # Beyond the normal equatorial strip, merely asking the user
                # to paste near the equator is not a clearance certificate.
                center = latitude(0)
            if center is not None or box_row:
                from .lat_layout import check_equatorial, fit_centered

                try:
                    if center is None:
                        check_equatorial(row)
                    else:
                        original, row = row, fit_centered(row, center)
                except ValueError:
                    continue  # Never replace a viable stamp with an invalid fold.
            if row.capacity < module.row.capacity or not (0 < row.width <= MAX_WIDTH and 0 < row.height <= max_height):
                continue
            if row.width * row.height > module.row.width * module.row.height:
                continue
            size = len(row.buildings)
            if result.research.limit is not None and size > result.research.limit:
                continue
            extra = size - len(module.row.buildings)
            if result.optimize == "buildings" and extra > 0:
                continue
            if (row.output_coaters != module.row.output_coaters
                    or Counter(b.item for b in row.buildings) != row.counts):
                continue
            try:
                after = measure(row)
                if (after.width > row.width or after.height > row.height or after.area >= before.area
                        or after.empty > before.empty or after.imbalance > before.imbalance):
                    continue
                score = _score(after, before, extra, dense)
                if score >= options[0].score:
                    continue
                # Only belts and Tesla towers may differ in quantity. Both draw
                # zero kW; preserving all other settings preserves working power.
                replacement = replace(module, row=row, original_row=original,
                                      fold_center=center if row.height > MAX_HEIGHT else None)
                if _roles(result, replacement) != roles:
                    continue
            except (ValueError, IndexError, KeyError):
                continue  # Invalid poses, links, or configuration cannot replace a valid stamp.
            options.append(_Option(replacement, after, score))
    except ValueError:
        pass  # Unsupported routes retain the original stamp.
    return options, tested, "no admissible improvement" if tested else "no supported fold"


def _choose(groups, budget):
    """Spend a shared building budget across the per-stamp alternatives."""
    if budget is None:
        return [min(group, key=lambda v: (v.score, len(v.module.row.buildings))) for group in groups]
    # One non-dominated point per observed spend; never expand repeated stamps.
    states = {0: (0, ())}
    for group in groups:
        cheapest = {}
        for spent, (score, plan) in states.items():
            for option in group:
                n = option.module.repeat
                size = spent + n * len(option.module.row.buildings)
                total = score + n * option.score
                if size <= budget and (size not in cheapest or total < cheapest[size][0]):
                    cheapest[size] = total, plan + (option,)
        states = {}
        best = None
        for size in sorted(cheapest):
            if best is None or cheapest[size][0] < best:
                states[size] = cheapest[size]
                best = cheapest[size][0]
    return min(states.values(), key=lambda pair: pair[0])[1]


def refine(result: Result, solution: Choice, budget: int | None, *, dense: bool = False) -> Result:
    """Refine selected stamps; production rates and order stay fixed."""
    arrays = {t.recipe_ids[-1]: t.array for t, _ in solution.runs if t.array is not None}
    trials = [_options(result, m, arrays.get(m.stage.recipe.id), dense) for m in result.modules]
    winners = _choose([options for options, _, _ in trials], budget)
    comparisons = []
    for winner, (options, tested, fallback) in zip(winners, trials, strict=True):
        if winner is not options[0]:
            reason = 'tightened' if result.station == 'box' else 'folded'
        else:
            reason = "building budget" if len(options) > 1 else fallback
        comparisons.append(Compaction(options[0].shape, winner.shape, tested, reason,
                                      "dense" if dense else "balanced"))
    return replace(result, modules=tuple(v.module for v in winners), compaction=tuple(comparisons))
