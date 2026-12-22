"""A stackable Universe Matrix bank, in its own east-facing grid frame.

All six ingredient tracks stay straight. The westbound white-matrix belt
visits the gaps *between* paired labs: two parallel legs cross the northern
tracks one layer up, descend, and receive from opposing sockets at distinct
ground pivots. No product crosses a lab footprint or joins a side-loaded T.
The caller owns logistics, coaters and belts; this module owns the seven
sorters per base, the lab towers and their connecting Tesla towers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import ClassVar

from . import layout
from .catalog import MACHINES, Machine
from .chain import Stage
from .codec import Building
from .wiring import Point

_POLE = MACHINES[2201]
# Nonnegative distances to each pair's first and second centre. The lab's
# two side faces are 2.3 m from its origin; at 7 cells between centres both
# one-span, perpendicular output sorters get their own belt node.
_LEFT, _RIGHT = 3, 10
_FRAME = layout._FRAMES['lab']
_FACE = _FRAME.north_m / layout._GRID  # all four faces are 2.3 m from the origin


@dataclass(frozen=True, slots=True)
class Bank:
    bases: int
    _period: int
    ys: ClassVar[tuple[int, ...]] = (3, 4, 5, -3, -4, -5, 7)

    @property
    def span(self) -> int:
        """X of the eastern handoff; the western one is at x=0."""
        pairs, odd = divmod(self.bases, 2)
        # A lone final lab collects at x=6 within its pair and can use an
        # east pole at x=7 instead of reserving a nonexistent second lab.
        return pairs * self._period + 7 * odd

    @property
    def towers(self) -> tuple[tuple[int, int], ...]:
        # An inter-pair tower powers the two adjoining stacks and both ends
        # of their sorters. Include both edge towers to meet the head poles.
        sites = tuple((x, 0) for x in range(0, self.span + 1, self._period))
        return sites + ((self.span, 0),) if self.bases % 2 else sites

    def _center(self, i: int) -> int:
        return i // 2 * self._period + (_RIGHT if i % 2 else _LEFT)

    @property
    def lengths(self) -> tuple[int, ...]:
        """Exact native belt counts, excluding both station-side approaches."""
        last = self._center(self.bases - 1)
        north = tuple(last + max(dx, 0) + 1 for dx in _FRAME.x_m)
        south = tuple(self.span - _LEFT - min(dx, 0) + 1 for dx in _FRAME.x_m)
        # Each complete inner U adds 16 vertical steps to a monotone west
        # run; its one west step is already included in the horizontal count.
        # The easternmost pair starts at ground y=1 rather than on the spine.
        full, odd = divmod(self.bases, 2)
        start = self._center(self.bases - 1) + (3 if odd else -3)
        vertical = 8 + 16 * full if odd else 10 + 16 * (full - 1)
        return (*north, *south, 1 + start + vertical)

    @property
    def paths(self) -> tuple[tuple[Point, ...], ...]:
        """Seven node paths IN CARGO ORDER. Indices for append_to match these."""
        return _paths(self)

    def append_to(self, buildings: list[Building], x: int, y: int, stage: Stage,
                  machine: Machine, sorter: Machine, lab_layers: tuple[int, ...],
                  belt_indices: Sequence[Sequence[int]]) -> None:
        if (stage.recipe.id != 75 or machine.kind != 'lab' or sorter.kind != 'sorter'
                or len(lab_layers) != self.bases
                or any(type(h) is not int or not 1 <= h <= 15 for h in lab_layers)
                or tuple(map(len, belt_indices)) != self.lengths):
            raise ValueError('expected Universe Matrix tower heights and seven matching cargo paths')
        buildings.extend(Building(_POLE.id, _POLE.model, x + u, y + v) for u, v in self.towers)
        # Only ground-level pivots on the *straight* y=0 section of each
        # U are deposit sites. Selection by XY alone would catch overpasses.
        outlets = {u: idx for (u, v, z), idx in zip(self.paths[-1], belt_indices[-1], strict=True)
                   if v == 0 and z == 0}
        product, = stage.recipe.outputs
        for i, height in enumerate(lab_layers):
            cx = self._center(i)
            mx = x + cx
            base = len(buildings)
            buildings.append(layout.facility(stage.recipe, machine, mx, y, 0, stage.spray))
            for level in range(1, height):
                buildings.append(replace(buildings[base], z=3 * level, input=len(buildings) - 1))
            for j, lane in enumerate(self.ys[:6]):
                north = lane > 0
                depth = abs(lane) - 3  # native sorter span is depth + 1
                dx = _FRAME.x_m[depth]
                pivot = cx + dx
                idx = belt_indices[j][pivot if north else self.span - pivot]
                sx = mx + dx / layout._GRID
                yaw = 180 if north else 0
                slot = (_FRAME.north if north else _FRAME.south)[depth]
                offset = round((dx / layout._GRID - dx) * (20 if north else -20))
                buildings.append(Building(
                    sorter.id, sorter.model, sx, y + lane, 0, yaw,
                    sx, y + (_FACE if north else -_FACE), 0, yaw,
                    input=idx, output=base, input_from_slot=-1, output_to_slot=slot,
                    input_to_slot=1, input_offset=offset, params=(depth + 1,),
                ))
            side = -1 if i % 2 else 1
            yaw = 90 if side == 1 else 270
            buildings.append(Building(
                sorter.id, sorter.model, mx + side * _FACE, y, 0, yaw,
                mx + side * 3, y, 0, yaw, input=base, output=outlets[cx + side * 3],
                input_from_slot=10 if side == 1 else 4, output_to_slot=-1, input_to_slot=1,
                filter_id=product, params=(1,),
            ))


def _height(y):
    # Ramp only in the gap between the lab's straight ground pickup and
    # the three northern tracks: all crossings (y=3..5) are a full level up.
    return 0 if y <= 1 else .5 if y == 2 else 1


@lru_cache(maxsize=32)
def _paths(bank: Bank) -> tuple[tuple[Point, ...], ...]:
    ns = bank.lengths
    inputs = [tuple((i if lane > 0 else bank.span - i, lane, 0) for i in range(n))
              for lane, n in zip(bank.ys[:6], ns[:6], strict=True)]
    result = []
    for left in reversed(range(0, bank.bases, 2)):
        exit_x = bank._center(left) + 3
        if left + 1 < bank.bases:
            enter_x = exit_x + 1
            if result:
                result.extend((u, 7, 1) for u in range(result[-1][0] - 1, enter_x - 1, -1))
            start_y = 6 if result else 1
            result.extend((enter_x, v, _height(v)) for v in range(start_y, -2, -1))
        result.extend((exit_x, v, _height(v)) for v in range(-1, 8))
    # After the last bend there is enough straight length to return to
    # ground before the station-side output coater and its leftward lead.
    result.extend((u, 7, 1 if u > 3 else .5 if u == 3 else 0)
                  for u in range(result[-1][0] - 1, -1, -1))
    return (*inputs, tuple(result))


def geometry(bases: int, *, dense: bool = False) -> Bank:
    """Build an envelope in O(1); only materialize conveyors on request.

    Normal pairs repeat every 14 cells. The compact pass retains the two
    adjacent cargo columns inside every pair, reducing only the pole gap
    *between* pairs by one cell. Lab order and transfer reaches do not change.
    """
    if type(bases) is not int or bases < 1 or type(dense) is not bool:
        raise ValueError('expected a positive ground-tower count and a boolean density option')
    return Bank(bases, 13 if dense else 14)
