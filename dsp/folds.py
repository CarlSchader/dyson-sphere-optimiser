"""Serpentine runs of an existing station arm, in its outbound local frame.

Each turn nests one right-angle hairpin per lane. The next pass is a
half-turn of the same machines and slots, so the inside bend connects the
inside lane, and none of the cargo changes belts. The host stamps each
path in its actual flow direction and provides indices in outward order.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from .array_lines import Line, _center, _PITCH, _POLE, _power
from .codec import Building

Cell = tuple[int, int]


@dataclass(frozen=True, slots=True)
class _Pass:
    x: int  # first cell of the straight portion, excluding bends
    y: int  # centreline
    direction: int
    span: int
    ends: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Fold:
    paths: tuple[tuple[Cell, ...], ...]
    runs: tuple[int, ...]
    towers: tuple[Cell, ...]
    counts: dict[int, int]  # excludes cargo belts and station-side services
    left: int
    right: int
    bottom: int
    top: int
    _line: Line
    _passes: tuple[_Pass, ...]

    def append_to(self, buildings: list[Building], x: int, y: int, direction: int,
                  belt_indices: tuple[tuple[int, ...], ...]) -> None:
        """Attach arms to the corresponding straight nodes, never to bends."""
        lookup = tuple(dict(zip(path, indices, strict=True))
                       for path, indices in zip(self.paths, belt_indices, strict=True))
        for u, v in self.towers:
            buildings.append(Building(_POLE.id, _POLE.model, x + direction * u, y + direction * v))
        for base_count, leg in zip(self.runs, self._passes):
            d = leg.direction
            indices = tuple({u: lane[leg.x + d * u, leg.y + d * dy] for u in range(end + 1)}
                            for lane, dy, end in zip(lookup, self._line.ys, leg.ends))
            self._line.append_bank(buildings, x + direction * leg.x, y + direction * leg.y,
                                   direction * d, indices, base_count)


def _parts(line: Line, runs: int) -> tuple[int, ...]:
    # Keep paired machines together. If the original length was odd, the
    # extra machine stays on its original (first) bank at the very end.
    banks = len(line.banks)
    pairs, tail = divmod(line.count, banks)
    if type(runs) is not int or not 1 <= runs <= max(1, pairs):
        raise ValueError("not enough machine banks for that many passes")
    each, extra = divmod(pairs, runs)
    return tuple(banks * (each + int(i < extra)) + (tail if i == runs - 1 else 0)
                 for i in range(runs))


def _ends(line: Line, size: int, pitch: int) -> tuple[int, ...]:
    """Cover the last contact on each lane, including its sub-cell offset."""
    ends = [0] * len(line.items)
    # A duplicated outer lane only visits one of the two banks. Do not
    # extend that lane through the final machine on the opposite bank.
    for i in range(max(0, size - len(line.banks)), size):
        x, _, sockets = _center(i, line.banks, pitch)
        for j, dx in enumerate(sockets):
            if dx is not None:
                ends[j] = x + max(dx, 0)
    return tuple(ends)


def _path(legs: tuple[_Pass, ...], i: int, ys: tuple[int, ...], sign: int) -> tuple[Cell, ...]:
    """A Manhattan route with consecutive, non-overlapping nested turns."""
    path = [(0, ys[i])]
    for j, leg in enumerate(legs):
        d = leg.direction
        if j + 1 == len(legs):
            end = leg.x + d * leg.ends[i]
        else:
            # Order the turning columns from inner to outer, reserving one
            # extra column if a two-bank power pole is next to the bend.
            rank = len(ys) - 1 - i if d == sign else i
            end = leg.x + d * (leg.span + rank + int(len(ys) < 4))
        px, py = path[-1]
        path.extend((u, py) for u in range(px + d, end + d, d))
        if j + 1 < len(legs):
            new_y = legs[j + 1].y - d * ys[i]
            path.extend((end, v) for v in range(py + sign, new_y + sign, sign))
    return tuple(path)


def fold(line: Line, runs: int, sign: int = 1) -> Fold:
    """Refold without changing the number, role, order or reach of any arm."""
    kind = line._machine.kind
    if kind not in ("assembler", "smelter") or sign not in (-1, 1):
        raise ValueError("unsupported line or fold direction")
    sizes = _parts(line, runs)
    lanes = len(line.items)
    pitch = _PITCH[kind]
    # Four lanes run through one bank. Adjacent strips meet belt to belt at
    # pitch seven, except smelters need a pole row between them. Opposing
    # banks require clearance for the outside machine footprints instead.
    spacing = (7 if pitch == 4 else 8) if lanes == 4 else 10
    last = [_center(n - 1, line.banks, pitch) for n in sizes]
    xs = [0]
    for j, (u, _, _) in enumerate(last):
        xs.append(xs[-1] + (1 if j % 2 == 0 else -1) * (u + 2))
    # The first conveyor must start at x=0, with any west hairpins also
    # entirely in the machine zone (never back across the coating strip).
    overhang = lanes - 1 + int(lanes < 4)
    shift = -min(0, xs[-1], *(u - overhang for u in xs[2:-1:2]))
    legs = []
    towers = []
    for i, (u, _, _) in enumerate(last):
        d = 1 if i % 2 == 0 else -1
        ends = _ends(line, sizes[i], pitch)
        leg = _Pass(xs[i] + shift, i * sign * spacing, d, u + 2, ends)
        legs.append(leg)
        # On smelters, put towers in the same inter-strip gap relative to
        # the fold direction throughout; reversing that row would collide.
        anchors = _power(u, 3 if pitch == 3 and lanes == 2 else lanes, pitch)
        for tx, ty in anchors:
            towers.append((leg.x + d * tx, leg.y + (sign if pitch == 3 else d) * ty))
    passes = tuple(legs)
    paths = tuple(_path(passes, i, line.ys, sign) for i in range(lanes))
    right = shift + max(xs[-1], *(u + overhang + 1 for u in xs[1:-1:2])) if runs > 1 else line.width
    south = 3 if lanes == 4 else 4
    if pitch == 4 and lanes < 4:
        south = 5
    bottom = -south if sign == 1 else south + 1 - spacing * runs
    counts = line.counts | {_POLE.id: len(towers)}
    return Fold(paths, sizes, tuple(towers), counts, 0, right, bottom, bottom + runs * spacing,
                line, passes)


def options(line: Line, *, sign: int = 1) -> Iterator[Fold]:
    """Enumerate balanced passes, bounded to the equatorial placement strip."""
    if line._machine.kind not in ("assembler", "smelter"):
        return
    maximum = max(1, line.count // len(line.banks))
    for runs in range(1, min(maximum, 12) + 1):
        result = fold(line, runs, sign)
        if result.top - result.bottom > 84:
            break
        yield result
