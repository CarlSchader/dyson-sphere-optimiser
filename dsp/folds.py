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
_FOLDABLE = ("assembler", "smelter", "chemical", "refinery", "collider", "lab")


def _fold_pitch(line: Line) -> int:
    # Chemical rear notches and the rotated refinery's narrow end both
    # leave room for a pole even at a seven-cell pitch.
    kind = line._machine.kind
    return 7 if kind in ("chemical", "refinery") else _PITCH[kind]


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
    _pitch: int

    def append_to(self, buildings: list[Building], x: int, y: int, direction: int,
                  belt_indices: tuple[tuple[int, ...], ...]) -> None:
        """Attach arms to the corresponding straight nodes, never to bends."""
        lookup = tuple(dict(zip(path, indices, strict=True))
                       for path, indices in zip(self.paths, belt_indices, strict=True))
        for u, v in self.towers:
            buildings.append(Building(_POLE.id, _POLE.model, x + direction * u, y + direction * v))
        first_base = 0
        for base_count, leg in zip(self.runs, self._passes, strict=True):
            d = leg.direction
            indices = tuple({u: lane[leg.x + d * u, leg.y + d * dy] for u in range(end + 1)}
                            for lane, dy, end in zip(lookup, self._line.ys, leg.ends))
            self._line.append_bank(buildings, x + direction * leg.x, y + direction * leg.y,
                                   direction * d, indices, base_count, pitch=self._pitch, first_base=first_base)
            first_base += base_count


def _parts(line: Line, runs: int) -> tuple[int, ...]:
    # Keep paired machines together. If the original length was odd, the
    # extra machine stays on its original (first) bank at the very end.
    banks = len(line.banks)
    pairs, tail = divmod(line.bases, banks)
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


def _chemical_rows(line, sizes, xs, ys, sign, pitch):
    """Pair banks back-to-back, sharing a row of poles at the rear notches."""
    offset = line.banks[0][0]
    towers = []
    low, high = 0, 0
    for i, size in enumerate(sizes):
        d = 1 if i % 2 == 0 else -1
        y = ys[i]
        # The front goes one cell past the belt centre; the rear extends
        # two cells beyond the plant centre. Rotate both for westbound runs.
        front, rear = y - d, y + d * (offset + 2)
        low = min(low, front, rear)
        high = max(high, front, rear)
        if i == 0 or d == sign:
            # Local (-3, +2) is in the rear cut-out. A pole covers a
            # neighbouring pair and the aligned machines across the gap.
            # The next pass is no longer than this one. Its farthest belt
            # pickup is at most four cells sideways and seven cells away.
            if sign == -1 and len(sizes) % 2 == 0 and i in (0, len(sizes) - 1):
                # Both exterior edges have rear-facing plants. Their pole
                # rows meet one cell apart when the strip repeats. Alternate
                # their notches instead of padding the north/south pitch.
                steps = round((xs[i] - xs[0] - 2) / pitch)
                phase = 0 if i == 0 else 1 - steps % 2
                columns = range(phase, size + 1, 2)
            else:
                columns = [*range(0, size - 1, 2), size - 1]
            for j in columns:
                u, _, _ = _center(j, line.banks, pitch)
                towers.append((xs[i] + d * (u - 3), rear))
    return towers, low, high + 1


def _refinery_rows(line, sizes, passes, pitch):
    """One pole in every other east-end gap of the local refinery bank."""
    towers = []
    low, high = 0, 0
    for leg, size in zip(passes, sizes):
        d = leg.direction
        center = leg.y + d * line.banks[0][0]
        low, high = min(low, leg.y - 1, center - 1), max(high, leg.y + 1, center + 1)
        for j in range(0, size, 2):
            x, _, _ = _center(j, line.banks, pitch)
            towers.append((leg.x + d * (x + 3), center))
    return towers, low, high + 1


def _collider_rows(line, sizes, passes, pitch):
    """Power wide particle colliders from gaps between adjacent passes.

    Three- and two-lane banks put poles in the rear service row. Opposite
    banks share that row but offset their poles towards their own asymmetric
    sockets. Four-lane banks instead need poles on both outer edges.
    """
    towers = []
    low, high = 0, 0
    for leg, size in zip(passes, sizes):
        d = leg.direction
        if len(line.items) == 4:
            offsets = ((-2, -5), (2, 5))
        else:
            offsets = ((-2 * d, d * (line.banks[0][0] + 3)),)
        for j in range(size):
            u, _, _ = _center(j, line.banks, pitch)
            for dx, dy in offsets:
                towers.append((leg.x + d * u + dx, leg.y + dy))
        low = min(low, leg.y - d, leg.y + offsets[0][1])
        high = max(high, leg.y - d, leg.y + offsets[-1][1])
    return towers, low, high + 1


def _lab_rows(line, sizes, passes, pitch):
    """Compare in-row poles at six-cell spacing with shared rear poles at five."""
    towers = []
    low, high = 0, 0
    for leg, size in zip(passes, sizes, strict=True):
        d = leg.direction
        center = leg.y + d * line.banks[0][0]
        front = leg.y - d
        if pitch == 5:
            # No pole fits horizontally between these towers. Back-to-back
            # banks align at the same x, sharing one pole three cells behind
            # the labs (eight to the farthest, centered sorter contact).
            rear = center + d * 3
            for j in range(size):
                u, _, _ = _center(j, line.banks, pitch)
                towers.append((leg.x + d * u, rear))
        else:
            # Each pole in a gap powers the two adjoining bases. Put a
            # single leftover base's pole on the inside, away from its bend.
            rear = center + d * 2
            for j in range(0, size, 2):
                gap = j + int(j + 1 < size)
                towers.append((leg.x + d * gap * pitch, center))
        low, high = min(low, front, rear), max(high, front, rear)
    if pitch == 5 and len(passes) % 2 == 0 and passes[-1].y < 0:
        # Both outside edges carry poles. Keep opposing copies three cells apart.
        low -= 1
        high += 1
    return tuple(dict.fromkeys(towers)), low, high + 1


def fold(line: Line, runs: int, sign: int = 1, *, close_labs: bool = False) -> Fold:
    """Refold without changing the number, role, order or reach of any arm."""
    kind = line._machine.kind
    if kind not in _FOLDABLE or sign not in (-1, 1):
        raise ValueError("unsupported line or fold direction")
    sizes = _parts(line, runs)
    lanes = len(line.items)
    pitch = 5 if kind == "lab" and close_labs else _fold_pitch(line)
    # Four lanes run through one bank. Adjacent strips meet belt to belt at
    # pitch seven, except smelters need a pole row between them. Opposing
    # banks require clearance for the outside machine footprints instead.
    spacing = (7 if pitch == 4 else 8) if lanes == 4 else 10
    last = [_center(n - 1, line.banks, pitch) for n in sizes]
    xs, ys = [0], [0]
    for j, (u, v, _) in enumerate(last):
        d = 1 if j % 2 == 0 else -1
        xs.append(xs[-1] + d * (u + (pitch + 1) // 2))
        if kind == "collider" and lanes == 4:
            spacing = 10
        elif kind in ("chemical", "refinery", "collider", "lab"):
            # One-sided banks alternate between touching at their backs
            # and touching at their belts. A lab's rear gap depends on poles.
            rear = {"chemical": 5, "refinery": 3, "collider": 6, "lab": 6 if close_labs else 5}[kind]
            spacing = 2 * v + rear if d == sign else 3
        ys.append(ys[-1] + sign * spacing)
    # The first conveyor must start at x=0, with any west hairpins also
    # entirely in the machine zone (never back across the coating strip).
    overhang = lanes - 1 + int(lanes < 4)
    shift = -min(0, xs[-1], *(u - overhang for u in xs[2:-1:2]))
    xs = [u + shift for u in xs]
    passes = tuple(_Pass(xs[i], ys[i], 1 if i % 2 == 0 else -1, abs(xs[i + 1] - xs[i]),
                         _ends(line, size, pitch)) for i, size in enumerate(sizes))
    paths = tuple(_path(passes, i, line.ys, sign) for i in range(lanes))
    right = max([xs[-1], *(u + overhang + 1 for u in xs[1:-1:2])])
    if kind == "chemical":
        towers, bottom, top = _chemical_rows(line, sizes, xs, ys, sign, pitch)
    elif kind == "refinery":
        towers, bottom, top = _refinery_rows(line, sizes, passes, pitch)
    elif kind == "collider":
        towers, bottom, top = _collider_rows(line, sizes, passes, pitch)
    elif kind == "lab":
        towers, bottom, top = _lab_rows(line, sizes, passes, pitch)
    else:
        towers = []
        for leg, (u, _, _) in zip(passes, last):
            # On smelters, put towers in the same inter-strip gap relative to
            # the fold direction throughout; reversing that row would collide.
            anchors = _power(u, 3 if pitch == 3 and lanes == 2 else lanes, pitch)
            for tx, ty in anchors:
                towers.append((leg.x + leg.direction * tx,
                               leg.y + (sign if pitch == 3 else leg.direction) * ty))
        south = 3 if lanes == 4 else (5 if pitch == 4 else 4)
        bottom = -south if sign == 1 else south + 1 - spacing * runs
        top = bottom + runs * spacing
    counts = line.counts | {_POLE.id: len(towers)}
    return Fold(paths, sizes, tuple(towers), counts, 0, right, bottom, top, line, passes, pitch)


def options(line: Line, *, sign: int = 1) -> Iterator[Fold]:
    """Enumerate balanced passes, bounded to the equatorial placement strip."""
    if line._machine.kind not in _FOLDABLE:
        return
    maximum = max(1, line.bases // len(line.banks))
    for close in ((False, True) if line.lab_layers else (False,)):
        for runs in range(1, min(maximum, 12) + 1):
            result = fold(line, runs, sign, close_labs=close)
            if result.top - result.bottom > 84:
                break
            yield result
