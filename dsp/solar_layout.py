"""Bounded search over electrically connected latitude rings on a radius-200 planet.

An upright square panel projects into a longitude sector and a latitude
interval. Disjoint sectors within a row and disjoint intervals between rows
are sufficient for clearance of the whole box, including across the seam,
across tropics, and at the pole. No flat-map distance approximation.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import chain
from math import asin, atan2, ceil, cos, floor, hypot, pi, sin, tau
from struct import Struct

from .planet import EQUATOR_CELLS, POLE_ROW, RADIUS_METRES, solar_band
from .solar_power import day_means, declinations, generation

_ANGLE = tau / EQUATOR_CELLS
# Model 55: local build-collider half-extents (1.75, 2, 1.75) m,
# at 1.4 m above grade. Use its closest radius and pad each side by 2 cm.
_INNER = RADIUS_METRES + 1.4 - 2
_HALF = 1.75 + .02
_NODE = RADIUS_METRES + .2
_LINK = 6.75
_FLOAT = Struct('<f')


@dataclass(frozen=True)
class SolarRing:
    row: int                 # signed N/S grid row on the planet
    xs: tuple[float, ...]    # native small-cell longitudes, including x=0 exactly once

    @property
    def count(self):
        return len(self.xs)

    @property
    def cells(self):
        return solar_band(self.row).cells

    @property
    def closed(self):
        """Both ends of this belt of panels link across the longitude seam."""
        if self.count < 2 or self.xs[-1] < self.cells / 2:
            return False
        return 2 * _NODE * cos(self.row * _ANGLE) * sin(pi * self.xs[-1] / self.cells) <= _LINK


@dataclass(frozen=True)
class _Lane:
    row: int
    cells: int
    low: float               # latitude envelope in radians
    high: float
    pitch: float             # minimum E/W centre spacing in local grid cells
    reach: float             # maximum spacing to the next electrical node
    capacity: int
    means: tuple[float, ...]  # annual, both solstices and equinox

    def step(self, count, spread):
        if count == 1:
            return 0.
        if spread or count == self.capacity:
            return min(self.reach, self.cells / count)
        return self.pitch

    def ring(self, count, dense, spread):
        step = self.step(count, spread)
        # Validate and simulate the same coordinates that land on the wire.
        xs = tuple(_FLOAT.unpack(_FLOAT.pack(i * step))[0] if dense else round(i * step)
                   for i in range(count))
        return SolarRing(self.row, xs)


def _envelope(row):
    """Project the near bottom corners onto the sphere about its centre."""
    lat = _ANGLE * abs(row)
    s, c = sin(lat), cos(lat)
    inward = _INNER * c - _HALF * s
    # A tangent line at the innermost edge determines the widest azimuth.
    width = tau if inward <= 0 else 2 * atan2(_HALF, inward)
    # Equatorward latitude is smallest at an outside corner. The other
    # extreme is at the midpoint of the poleward edge. Clip at the pole.
    high = min(pi / 2, lat + atan2(_HALF, _INNER))
    low = atan2(_INNER * s - _HALF * c, hypot(_INNER * c + _HALF * s, _HALF))
    if low < 0:
        low = lat - atan2(_HALF, _INNER)
    return (low, high, width) if row >= 0 else (-high, -low, width)


def _lane(row, dense, seasons):
    cells = solar_band(row).cells
    low, high, width = _envelope(row)
    # A full turn has cells positions, not cells+1. Leave a small float32
    # allowance even when the last point comes back around to longitude 0.
    pitch = width * cells / tau + .0002
    radius = _NODE * cos(row * _ANGLE)
    reach = cells / pi * asin(min(1., (_LINK - .01) / (2 * radius)))
    if not dense:
        pitch, reach = ceil(pitch), floor(reach)
    capacity = max(1, floor(cells / pitch)) if reach >= pitch else 1
    return _Lane(row, cells, low, high, pitch, reach, capacity, day_means(row, seasons))


def validate(rings: tuple[SolarRing, ...]) -> None:
    """Linear independent check of physical envelopes and a spanning power path."""
    if not rings:
        raise ValueError('solar field has no panels')
    previous = None
    for ring in rings:
        cells = ring.cells
        if not ring.xs or ring.xs[0] != 0 or not 0 <= ring.xs[-1] < cells:
            raise ValueError('invalid solar longitude or missing common meridian')
        low, high, width = _envelope(ring.row)
        if previous is not None:
            if low <= previous[1]:
                raise ValueError('overlapping solar rings')
            # All rings share the zero meridian. No additional towers are
            # needed to connect this pair even if their grid pitches differ.
            if 2 * _NODE * sin((ring.row - previous[0]) * _ANGLE / 2) > _LINK:
                raise ValueError('solar rings are electrically disconnected')
        previous = ring.row, high
        if ring.count == 1:
            continue
        radius = _NODE * cos(ring.row * _ANGLE)
        for i, x in enumerate(ring.xs):
            gap = ((ring.xs[i + 1] if i + 1 < ring.count else cells) - x) * tau / cells
            if not gap > width:
                raise ValueError('solar panels overlap on a ring or at its seam')
            if i + 1 < ring.count and 2 * radius * sin(gap / 2) > _LINK:
                raise ValueError('solar panel exceeds electrical connection distance')


def _chains(lanes, weight):
    """Best connected continuation from each possible first row in both directions.

    Edges require non-overlap and a power link. Six N/S steps already
    exceed 6.75 m. Integer rows and positive weights make this a small DAG.
    """
    for order in (lanes, lanes[::-1]):
        best = []
        for i, lane in enumerate(order):
            options = [best[j] for j in range(max(0, i - 5), i)
                       if order[j].high < lane.low or lane.high < order[j].low]
            score, tail = max(options, key=lambda x: x[0], default=(0., ()))
            path = (lane, *tail)
            best.append((score + weight(lane), path))
            yield path
            # Filling the very same span from the other end lets a small
            # budget stop at its closest row, particularly by the pole.
            if len(path) > 1:
                yield path[::-1]


def _fill(path, limit):
    row_counts = []
    for lane in path:
        take = min(lane.capacity, limit)
        row_counts.append((lane, take))
        limit -= take
        if not limit:
            break
    if row_counts[0][0].row > row_counts[-1][0].row:
        row_counts.reverse()
    return tuple(row_counts)


def _allocations(path, cap, objective):
    filled = _fill(path, cap)
    yield filled
    if objective != 'continuous' or len(filled) < 2:
        return
    # A nearly empty last row may go entirely dark every night. Redistribute
    # the same number of panels in proportion to the available sites, so
    # several thinner, complete rings can compete with the full ones.
    total = sum(n for _, n in filled)
    available = sum(r.capacity for r, _ in filled)
    if total == available:
        return
    counts, remainders = zip(*(divmod(r.capacity * total, available) for r, _ in filled))
    extra = total - sum(counts)
    top_up = set(sorted(range(len(filled)), key=remainders.__getitem__, reverse=True)[:extra])
    balanced = tuple((r, n + int(i in top_up)) for i, ((r, _), n) in enumerate(zip(filled, counts)))
    if all(n for _, n in balanced):
        yield balanced


def _area(plan, spread):
    """Spherical strip or partial arc enclosing the actual occupied sectors."""
    lo, hi = plan[0][0].low, plan[-1][0].high
    # Full rows reserve their complete parallel. A partial belt reserves
    # just its longitude span, plus both end panels' half widths.
    width = max(1. if n == lane.capacity else
                min(1., ((n - 1) * lane.step(n, spread) + lane.pitch) / lane.cells)
                for lane, n in plan)
    return RADIUS_METRES ** 2 * tau * width * (sin(hi) - sin(lo))


def _plans(lanes, cap, objective, exact, polar):
    # A count-optimal backbone protects feasibility for a requested count.
    # Include energy-weighted alternatives for sites spanning many latitudes.
    weights = [lambda r: r.capacity]
    if objective != 'footprint':
        weights.append(lambda r: r.capacity * r.means[0])
    seen = set()
    for weight in weights:
        paths = _chains(lanes, weight)
        if objective == 'density':
            # A single compact ring may outperform a large cap per square metre.
            paths = chain(paths, ((lane,) for lane in lanes))
        options = (plan for path in paths for plan in _allocations(path, cap, objective))
        for plan in options:
            key = tuple((r.row, n) for r, n in plan)
            if key in seen:
                continue
            seen.add(key)
            count = sum(n for _, n in plan)
            if exact and count != exact:
                continue
            area = _area(plan, objective in ('power', 'continuous'))
            means = [sum(n * r.means[j] for r, n in plan) for j in range(4)]
            avg = means[0]
            if objective == 'footprint':
                # A polar footprint starts at the pole, not an arbitrary
                # short arc at its equatorward rim. Fill outward under caps.
                extent = POLE_ROW - max(abs(plan[0][0].row), abs(plan[-1][0].row)) if polar else 0
                score = -extent, count, -area, avg
            elif objective == 'density':
                score = avg / area, avg, count
            elif objective == 'continuous':
                # Worst daily mean bounds the worst instantaneous output.
                # Shortlisted layouts get full simultaneous profiles below.
                score = min(means[1:]), avg, count, -area
            else:
                score = avg, count, -area
            yield score, plan, area


def solve(south, north, polar, dense, objective, panels, limit, efficiency, tilt, search_budget):
    seasons = declinations(tilt)
    lanes = [_lane(row, dense, seasons) for row in range(south, north + 1)]
    cap = panels or limit or sum(r.capacity for r in lanes)
    plans = sorted(_plans(lanes, cap, objective, panels, polar), key=lambda p: p[0], reverse=True)
    if not plans:
        raise ValueError(f'cannot fit {panels} connected Solar Panels in the selected latitude range')
    # Coarse scoring is sufficient for count, land and mean-output goals.
    # Optimize the floor over actual simultaneous samples, not independent
    # panel minima. Cache each distinct row profile within this request only.
    shortlist = plans[:search_budget] if objective == 'continuous' else plans[:1]
    cache = {}
    winner = None
    for _, plan, area in shortlist:
        rings = tuple(r.ring(n, dense, objective in ('power', 'continuous')) for r, n in plan)
        validate(rings)
        power = generation(rings, seasons, efficiency, cache)
        score = power.minimum_kw, power.average_kw, -area
        if winner is None or score > winner[0]:
            winner = score, rings, power, area
    return winner[1], winner[2], winner[3], len(plans), len(shortlist)
