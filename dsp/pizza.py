"""Pack independent station stamps in one repeatable north or south wedge.

Band-local rectangles are real, clearance-inclusive occupied bounds. Module
pitches include unused repeat margins and are only preliminary search hints.
The final stations are checked in spherical coordinates, including neighbours
across the meridian and across bands. See docs/pizza.md for the search limits.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cached_property, lru_cache
from math import sqrt

from . import lat_layout, pizza_allocation
from .allocation import Choice, Family, Tile
from .chain import Plan, Stage
from .lat_layout import CellBounds, Hub
from .layout import Row
from .planet import Pizza, SliceBand, scale_x


@dataclass(frozen=True, slots=True)
class Placement:
    band: int
    x: int  # translation relative to the band's west meridian
    y: int  # translation relative to the band's southern row
    tile: Tile
    bounds: CellBounds  # half-open clearance envelope in this band
    _hubs: tuple[Hub, ...] = field(repr=False)  # actual signed planetary rows
    _spot: _Spot = field(repr=False)

    @property
    def row(self) -> Row:
        """Latitude-adjusted record set shared by stamps at the same origin."""
        return self._spot.row


@dataclass(frozen=True)
class _Spot:
    """A legal latitude for a stamp, before choosing its horizontal shift."""
    band: SliceBand
    original: Row
    turns: int
    y: int
    bounds: CellBounds
    hubs: tuple[Hub, ...]

    @cached_property
    def row(self) -> Row:
        # Keep just one pristine stamp per tile, not thousands of clones
        # of its buildings at all the latitudes tried by the solver. Repeat
        # the deterministic fit only for the actual winning placements.
        row = lat_layout.rotate(self.original, self.turns) if self.turns else self.original
        adjusted, (l, b, r, t) = lat_layout.fit_bounds(row, self.band, self.band.min_row + self.y)
        if (l, b + self.y, r, t + self.y) != self.bounds:
            raise ValueError("pizza placement changed during reconstruction")
        return adjusted


@dataclass
class _Menu:
    """Lazy so a request for a single small stamp needn't fit every rotation."""
    tile: Tile
    pending: Iterator[_Spot]
    seen: list[_Spot] = field(default_factory=list)
    filled: tuple[Placement, ...] = ()
    full: bool = False

    def __iter__(self):
        yield from self.seen
        for spot in self.pending:
            self.seen.append(spot)
            yield spot


@dataclass
class Cache:
    """Per-generate cache. Tile identity includes the resolved spray service."""
    menus: OrderedDict[tuple[Pizza, int], _Menu] = field(default_factory=OrderedDict)
    # Small summaries of shortlisted families, not another cache of fitted rows.
    allocations: dict[tuple, tuple[Family, list[tuple[Tile, int]]]] = field(default_factory=dict)


# One empty meridian column and one empty row on either side of each
# tropic. In addition, keep station centres at least twelve rows from the
# equator so opposite hemisphere choices can be made independently.
_EQUATOR = 12
_HUBS = (2103, 2104)


@lru_cache(maxsize=64)
def _anchors(band: SliceBand, kind: int) -> tuple[int, ...]:
    """Sample station shelves and the least-distorted row in each ring."""
    north = band.min_row > 0
    first, last = sorted((abs(band.min_row), abs(band.max_row)))
    stride = 24 if kind == 2104 else 12
    initial = max(_EQUATOR, first + stride // 2 - 1)
    anchors = list(range(initial, last - 3, stride))
    if band.index:
        anchors.append(min(range(first, last + 1), key=lambda y: abs(scale_x(y, band.segments) - 1)))
    return tuple(y if north else -y for y in anchors)


def _shift(hub: Hub, dx: int) -> Hub:
    item, x, y, seg = hub
    return item, x + dx, y, seg


def _spots(sector: Pizza, stamp: Row) -> Iterator[_Spot]:
    """Generate placements starting at the equatorial band, never across it."""
    if stamp.ports:
        return
    hubs = [b for b in stamp.buildings if b.item in _HUBS]
    if not hubs:
        return
    # A half-turn in the south gives the same poleward orientation as in
    # the north. Quarter-turns also let long lines use the 80-row axis.
    turns = (0, 2, 1, 3) if sector.hemisphere == "north" else (2, 0, 3, 1)
    box = lat_layout.footprint(stamp)
    span = box[2] - box[0], box[3] - box[1]
    shapes = {0: (stamp, box, hubs[0])}
    for band in sector.bands:
        for turn in turns:
            # Rotate large records only if this orientation could fit. The
            # metric projection can move a socket even on a fixed grid.
            w, h = span[::-1] if turn % 2 else span
            if w > band.width + 1 or h > band.height - 2:
                continue
            if turn not in shapes:
                row = lat_layout.rotate(stamp, turn)
                shapes[turn] = row, lat_layout.footprint(row), next(
                    b for b in row.buildings if b.item in _HUBS)
            row, (_, bottom, _, top), anchor = shapes[turn]
            lo = band.min_row + 1 - bottom
            hi = band.max_row - top
            if lo > hi:
                continue
            tried = set()
            for latitude in _anchors(band, anchor.item):
                origin = max(lo, min(hi, latitude - round(anchor.y)))
                if origin in tried:
                    continue
                tried.add(origin)
                primary = (anchor.item, anchor.x, origin + anchor.y, band.segments)
                if (abs(primary[2]) < _EQUATOR
                        or not lat_layout.hubs_clear(primary, _shift(primary, band.width))):
                    continue
                try:
                    fitted, box = lat_layout.fit_bounds(row, band, origin)
                except ValueError:
                    continue
                l, b, r, t = box
                y = origin - band.min_row
                if r - l >= band.width or b + y < 1 or t + y >= band.height:
                    continue
                centres = tuple((p.item, p.x, p.y + origin, band.segments)
                                for p in fitted.buildings if p.item in _HUBS)
                if (any(abs(h[2]) < _EQUATOR for h in centres)
                        or any(not lat_layout.hubs_clear(a, _shift(q, band.width))
                               for a in centres for q in centres)):
                    continue
                yield _Spot(band, stamp, turn, y, (l, b + y, r, t + y), centres)


def _gap(spot: _Spot, placed: list[Placement]) -> int | None:
    """Leftmost legal horizontal position among unoccupied intervals.

    At each trial compare hub chords in this copy and both adjacent copies,
    including stations in other native rings with a different cell width.
    """
    band = spot.band
    left, bottom, right, top = spot.bounds
    # A set bit at x means the occupied rectangle can start at column x.
    free = (1 << (band.width - (right - left) + 1)) - 2
    nearby = []
    for other in placed:
        l, b, r, t = other.bounds
        if other.band == band.index and bottom < t and b < top:
            blocked = max(0, l - (right - left) + 1)
            free &= ~((1 << r) - (1 << blocked))
            if not free:
                return None
        for a in spot.hubs:
            for q in other._hubs:
                if abs(a[2] - q[2]) < 24:
                    nearby.append((a, q))
    while free:
        bit = free & -free
        dx = bit.bit_length() - 1 - left
        if all(lat_layout.hubs_clear(_shift(a, dx + offset), q)
               for a, q in nearby for offset in (0, -band.width, band.width)):
            return dx
        free ^= bit
    return None


def _place(menu: _Menu, count: int, placed: list[Placement]) -> int:
    """Greedily fill free segments on successive station shelves."""
    for spot in menu:
        while (dx := _gap(spot, placed)) is not None:
            l, b, r, t = spot.bounds
            placed.append(Placement(spot.band.index, dx, spot.y, menu.tile,
                                    (l + dx, b, r + dx, t), tuple(_shift(h, dx) for h in spot.hubs), spot))
            count -= 1
            if count == 0:
                return 0
    return count


class Placer:
    """Physical feasibility oracle for the bounded recipe/throughput solver."""

    def __init__(self, sector: Pizza, unit: Plan, materialize: Callable[[Tile, Stage], Row],
                 *, cache: Cache | None = None):
        self.sector = sector
        self._stages = {s.recipe.id: s for s in unit.stages}
        self._materialize = materialize
        self._cache = Cache() if cache is None else cache
        self.allocations = self._cache.allocations
        # All station centres clear the PLS exclusion distance. Nonoverlapping
        # spherical caps of half that angular separation bound the number of
        # hubs on both hemispheres, independent of any budget's bit length.
        self.max_stamps = int(1 / (sector.slices * (1 - sqrt(1 - (15 / 400) ** 2))))

    def max_repeats(self, tile: Tile) -> int:
        """Coarse size screen only; full feasibility always uses actual poses."""
        if not tile.stations or tile.delivery == "belt":
            return 0
        # Be generous about unused margins on either axis, especially for
        # tiny modules with a nominal 27-cell ILS repeat pitch.
        w, h = max(7, tile.width - 27), max(7, tile.height - 27)
        volume = 0
        for band in self.sector.bands:
            x, y = band.width - 1, band.height - 2
            if (w <= x and h <= y) or (h <= x and w <= y):
                volume += x * y // (w * h)
        return min(volume, self.max_stamps // tile.stations)

    def eligible(self, tile: Tile) -> bool:
        return self.max_repeats(tile) > 0

    def _menu(self, tile: Tile) -> _Menu:
        cache = self._cache.menus
        key = self.sector, id(tile)
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
        try:
            row = self._materialize(tile, self._stages[tile.recipe_ids[-1]])
            variants = _spots(self.sector, row)
        except ValueError:
            variants = iter(())
        menu = cache[key] = _Menu(tile, variants)
        if len(cache) > 512:
            cache.popitem(last=False)
        return menu

    def fill(self, tile: Tile, limit: int) -> tuple[Placement, ...]:
        """One physically repeatable prefix for a single homogeneous group."""
        limit = min(limit, self.max_repeats(tile))
        if limit <= 0:
            return ()
        menu = self._menu(tile)
        if not menu.full and len(menu.filled) < limit:
            placed = []
            menu.full = bool(_place(menu, limit, placed))
            menu.filled = tuple(placed)
        return menu.filled[:limit]

    def extend(self, placements: tuple[Placement, ...], tile: Tile, limit: int) -> tuple[Placement, ...]:
        """Residual fill: retain the original slots and return only added ones."""
        limit = min(limit, self.max_stamps - len(placements), self.max_repeats(tile))
        if limit <= 0:
            return ()
        placed = list(placements)
        _place(self._menu(tile), limit, placed)
        return tuple(placed[len(placements):])

    def pack(self, runs: tuple[tuple[Tile, int], ...]) -> tuple[Placement, ...] | None:
        if not runs or any(n < 1 for _, n in runs) or sum(n for _, n in runs) > self.max_stamps:
            return None
        if len(runs) == 1:
            tile, n = runs[0]
            stamps = self.fill(tile, n)
            return stamps if len(stamps) == n else None
        ordered = sorted(runs, key=lambda run: -run[0].footprint)
        for trial in (ordered, reversed(ordered)):
            placed = []
            if all(not _place(self._menu(t), n, placed) for t, n in trial):
                return tuple(placed)
        return None


def solve(unit: Plan, groups: list[tuple[tuple[int, ...], Fraction, Family]],
          materialize: Callable[[Tile, Stage], Row], sector: Pizza, requested: Fraction | None,
          cap: Fraction | None, budget: int | None, max_stations: int | None,
          objective: str, *, cache: Cache | None = None) -> tuple[Fraction, Choice, tuple[Placement, ...]]:
    """Choose a balanced, fully placed per-slice plan or fail, never truncate."""
    placer = Placer(sector, unit, materialize, cache=cache)
    return pizza_allocation.solve(unit, groups, placer, requested, cap, budget, max_stations, objective)
