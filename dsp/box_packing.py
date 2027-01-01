"""Nest whole, closed bot-fed modules without changing their internal links.

Unlike a station, a depot has no exclusion zone. Its free corners can
accommodate part of the next row. Rasterize *clearance*, not just building
centres: stack footprints, both sorter ends, elevated belts and pole spacing
must all survive a move. Each trial translates/rotates a complete module.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from math import ceil, floor, sqrt

from . import lat_layout, planet
from ._lat_clearance import _body
from .codec import Building, bounds
from .layout import Row
from .packing import MAX_HEIGHT, MAX_WIDTH, _copy


@dataclass(frozen=True)
class _Piece:
    row: Row
    left: int
    bottom: int
    width: int
    height: int
    cells: tuple[tuple[int, int], ...]
    wire: tuple[int, int, int, int]  # half-open selection, relative to the clearance origin


def _piece(row: Row, narrow: float) -> _Piece:
    cells = set()
    for b in row.buildings:
        for l, s, r, n in _body(b, narrow, margin=True):
            cells.update(product(range(floor(l + .5), ceil(r + .5)),
                                 range(floor(s + .5), ceil(n + .5))))
    left, bottom = map(min, zip(*cells))
    right, top = map(max, zip(*cells))
    x, y, w, h = bounds(row.buildings)
    x, y = x - left, y - bottom
    return _Piece(row, left, bottom, right - left + 1, top - bottom + 1,
                  tuple((u - left, v - bottom) for u, v in cells), (x, y, x + w, y + h))


def _bitmap(piece, width, height):
    """One bit per cell, row-major. Origins exclude wraparound at the edges."""
    shifts = tuple(y * width + x for x, y in piece.cells)
    mask = sum(1 << k for k in shifts)
    column = ((1 << (width * (height - piece.height + 1))) - 1) // ((1 << width) - 1)
    origins = column * ((1 << (width - piece.width + 1)) - 1)
    return piece, shifts, mask, origins


def _trial(menu, order, width, rule):
    used = 0
    placements = [None] * len(order)
    left, bottom, right, top = MAX_WIDTH, MAX_HEIGHT, 0, 0
    for index in order:
        best = None
        variants = menu[index]
        if rule == 'aligned' or (rule == 'anchor' and not used):
            variants = variants[:1]  # try the original orientation before favoring short sides
        for piece, shifts, mask, origins in variants:
            # A cell at offset k forbids every origin whose k-th neighbor
            # is occupied. Test every possible translation in parallel.
            blocked = 0
            for k in shifts:
                blocked |= used >> k
            free = origins & ~blocked
            if not free:
                continue
            shift = (free & -free).bit_length() - 1
            y, x = divmod(shift, width)
            key = (y if rule == 'bottom' else y + piece.height, x, piece.height)
            if best is None or key < best:
                best = key
                choice = piece, x, y, mask << shift
        if best is None:
            return None
        piece, x, y, bits = choice
        used |= bits
        placements[index] = piece.row, x - piece.left, y - piece.bottom
        l, s, r, n = piece.wire
        left, bottom = min(left, x + l), min(bottom, y + s)
        right, top = max(right, x + r), max(top, y + n)
    return right - left, top - bottom, placements


def _widths(size, minimum, maximum):
    # Small chains can try every strip width around a square. Bound the
    # number of large bitmaps for long rows and high repetition counts.
    target = min(maximum, max(minimum, ceil(sqrt(size))))
    low = max(minimum, target * 2 // 3)
    high = min(maximum, 2 * target)
    # Each cell shift operates on up to a strip's worth of bits. Budget
    # roughly 240 million bit positions per sweep of one ordering and rule.
    samples = min(48, max(2, 240_000_000 // (size * high * MAX_HEIGHT)))
    step = max(1, ceil((high - low) / samples))
    return sorted({*range(low, high + 1, step), target, minimum, maximum})


def nest(groups, baseline: list[Building] | None, preference: str,
         latitude: planet.Latitude | None) -> list[Building] | None:
    """Compare interlocking layouts with the original, already priced shelves."""
    center = latitude or planet.latitude(0)
    width = min(MAX_WIDTH, center.cells // 2)
    height = min(MAX_HEIGHT, 2 * min(center.row - center.min_row, center.max_row - center.row) + 1)
    # Cover the whole allowed strip. The actual fitted cursor and all
    # native socket positions are checked again on the winning placement.
    far = min(center.band.last_row, abs(center.row) + height // 2 + 2)
    narrow = min(1., planet.scale_x(far, center.segments))
    shapes = []
    copies = []
    size = minimum = 0
    for row, repeat, _ in groups:
        variants = tuple(_piece(lat_layout.rotate(row, turn) if turn else row, narrow) for turn in range(4))
        variants = tuple(p for p in variants if p.height <= height and p.width <= width)
        if not variants:
            return baseline
        size += repeat * min(len(p.cells) for p in variants)
        if size > width * height:
            return baseline  # do not expand arbitrarily large repeat counts
        minimum = max(minimum, min(p.width for p in variants))
        copies.extend([len(shapes)] * repeat)
        shapes.append(variants)
    minimum = max(minimum, ceil(size / height))
    largest = tuple(sorted(range(len(copies)), key=lambda i: -len(shapes[copies[i]][0].cells)))
    orders = [largest]
    rules = ['top', 'bottom']
    if size < 5000:
        orders = list(dict.fromkeys((largest, tuple(range(len(copies))), largest[::-1])))
        rules.append('anchor')
    if latitude is not None:
        rules.append('aligned')  # rotating a long sorter can change its reach

    def score(w, h):
        gap = abs(w - h)
        return w * h + (gap ** 2 if preference == 'balanced' else 0), w * h, gap

    original = None
    if baseline is not None:
        _, _, w, h = bounds(baseline)
        original = score(w, h)
    trials = {}
    for span in _widths(size, minimum, width):
        choices = [[_bitmap(p, span, height) for p in variants if p.width <= span] for variants in shapes]
        menu = [choices[i] for i in copies]
        for order in orders:
            for rule in rules:
                trial = _trial(menu, order, span, rule)
                if trial is None:
                    continue
                w, h, poses = trial
                key = score(w, h)
                if original is None or (key < original and w * h <= original[1]):
                    trials.setdefault((w, h), poses)

    # Materialize in supplier and copy order. A compact arrangement may
    # fail the actual latitude projection, so keep distinct runners-up.
    for w, h in sorted(trials, key=lambda dims: score(*dims))[:12]:
        buildings = []
        for row, dx, dy in trials[w, h]:
            base = len(buildings)
            buildings.extend(_copy(b, dx, dy, base) for b in row.buildings)
        try:
            raw = Row(w, h, 0, {}, buildings, ())
            if latitude is None:
                lat_layout.check_equatorial(raw)
            else:
                lat_layout.fit_centered(raw, center)
        except ValueError:
            continue
        return buildings
    return baseline
