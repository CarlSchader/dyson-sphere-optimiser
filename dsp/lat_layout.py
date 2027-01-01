"""Adapt a native row to a single latitude band, without changing its graph.

Buildings are kept on their original grid points. Machine sockets and the
first two nodes of a station/splitter port are instead rigid fittings whose
*metre* offsets must survive the new angular grid. Each placement starts
from a pristine equatorial row, never an already adapted copy.
"""

from __future__ import annotations

from dataclasses import fields, replace
from math import asin, atan2, ceil, cos, degrees, floor, hypot, pi, sin, sqrt, tau
from operator import attrgetter

from ._lat_clearance import check, footprint as footprint
from .codec import Building
from .layout import Estimate, Row
from .planet import Latitude, SliceBand, scale_x

CellBounds = tuple[int, int, int, int]
Hub = tuple[int, float, float, int]  # item, longitude cell from west, signed row, segments
_ANGLE = tau / 1000
_PORTS = (2103, 2104, 2020, 2040, 2208, 2209, 2314)
_BELTS = (2001, 2002, 2003)
_SORTERS = (2011, 2012, 2013, 2014)
# Placement probes may visit one source for many candidate origins. Do not
# mutate it or copy the immutable 2,048-word parameter buffers per station.
_VALUES = attrgetter(*(f.name for f in fields(Building)))


def hubs_clear(a: Hub, b: Hub) -> bool:
    """True when centre chords clear the 29 m ILS / 15 m PLS exclusion.

    Angular differences allow comparisons across tropics, between adjacent
    sectors and around the longitude wrap, including mirrored hemispheres.
    """
    item, x, y, segments = a
    other, u, v, seg = b
    distance = 29.05 if 2104 in (item, other) else 15.05
    if abs(y - v) >= 24:
        return True
    dl = pi * (x / (5 * segments) - u / (5 * seg))
    chord_sq = sin((y - v) * _ANGLE / 2) ** 2 + cos(y * _ANGLE) * cos(v * _ANGLE) * sin(dl) ** 2
    return chord_sq * 400 ** 2 >= distance ** 2


def rotate(row: Row, turns: int = 1) -> Row:
    """Rotate a closed stamp clockwise, preserving local socket and belt IDs."""
    if type(turns) is not int or (turns % 4 and row.ports):
        raise ValueError("rotation requires whole quarter turns and no exposed connections")
    turns %= 4

    def point(x, y):
        return ((x, y), (y, row.width - 1 - x), (row.width - 1 - x, row.height - 1 - y),
                (row.height - 1 - y, x))[turns]

    result = []
    for b in row.buildings:
        copy = Building(*_VALUES(b))
        copy.x, copy.y = point(b.x, b.y)
        copy.yaw = (b.yaw + 90 * turns) % 360
        if b.x2 is not None:
            copy.x2, copy.y2 = point(b.x2, b.y2)
        if b.yaw2 is not None:
            copy.yaw2 = (b.yaw2 + 90 * turns) % 360
        result.append(copy)
    w, h = (row.height, row.width) if turns % 2 else (row.width, row.height)
    return replace(row, width=w, height=h, buildings=result)


def _attached(base, x, y, origin_y, segments):
    """Transport an equatorial pose around its owner's local east axis."""
    angle = (origin_y + base.y) * _ANGLE
    lon, lat = (x - base.x) * _ANGLE, (y - base.y) * _ANGLE
    east, north, up = sin(lon) * cos(lat), sin(lat), cos(lon) * cos(lat)
    phi = asin(north * cos(angle) + up * sin(angle))
    lam = atan2(east, up * cos(angle) - north * sin(angle))
    return base.x + lam * (5 * segments) / tau, base.y + (phi - angle) / _ANGLE


def _ports(original, bs, origin_y, segments):
    """Locate fitted belt mouths from actual port links, not proximity."""
    previous = {b.output: i for i, b in enumerate(bs) if b.item in _BELTS and b.output >= 0}
    mouths = {}
    for i, b in enumerate(original):
        if b.item not in _BELTS:
            continue
        if b.input >= 0 and bs[b.input].item in _PORTS:
            owner, second = b.input, b.output
        elif b.output >= 0 and bs[b.output].item in _PORTS:
            owner, second = b.output, previous.get(i, -1)
        else:
            continue
        if bs[owner].item == 2208:
            # A Ray Receiver has a one-node fractional mouth; the adjoining
            # grid belt stays on its cell and inherits only the port exemption.
            p = original[i]
            bs[i].x, bs[i].y = _attached(original[owner], p.x, p.y, origin_y, segments)
            mouths[i] = owner
            if second >= 0 and bs[second].item in _BELTS:
                mouths[second] = owner
            continue
        if second < 0 or bs[second].item not in _BELTS:
            raise ValueError("port needs a complete two-node belt mouth")
        for j in (i, second):
            p = original[j]
            bs[j].x, bs[j].y = _attached(original[owner], p.x, p.y, origin_y, segments)
            mouths[j] = owner
    return mouths


def _arm(b: Building, bs: list[Building], origin_y, segments):
    """Snap machine ends to rigid sockets and preserve the signed belt phase."""
    if b.input < 0 or b.output < 0 or b.x2 is None or b.y2 is None:
        raise ValueError("sorter not connected at both ends")
    source, target = bs[b.input], bs[b.output]
    direct = source.item not in _BELTS and target.item not in _BELTS
    if source.item not in _BELTS:
        b.x, b.y = _attached(source, b.x, b.y, origin_y, segments)
    elif b.input_offset:
        b.x = source.x + (b.x - source.x) / scale_x(origin_y + source.y, segments)
    if target.item not in _BELTS:
        b.x2, b.y2 = _attached(target, b.x2, b.y2, origin_y, segments)
    elif b.output_offset:
        b.x2 = target.x + (b.x2 - target.x) / scale_x(origin_y + target.y, segments)

    scale = scale_x(origin_y + (b.y + b.y2) / 2, segments)
    dx, dy = (b.x2 - b.x) * scale, b.y2 - b.y
    # Native reach is based on spherical chord length (in equatorial cells),
    # with a 0.3-cell allowance for a sorter joining two machine sockets.
    delta = (b.x2 - b.x) * pi / (5 * segments)
    c = cos(_ANGLE * (origin_y + b.y)) * cos(_ANGLE * (origin_y + b.y2))
    span = 2 * sqrt(sin(dy * _ANGLE / 2) ** 2 + c * sin(delta) ** 2) / _ANGLE
    reach = max(1, int(span + (0.2 if direct else 0.5)))
    # Preserve the priced arm speed. Also check the native raw grid limits.
    if direct:
        low, high = 1.451, 3.799
    elif source.item in _BELTS and target.item in _BELTS:
        low, high = .8, 3.2
    else:
        low, high = .88, 3.499
    if not b.params or reach != b.params[0] or not low <= hypot(b.x2 - b.x, dy) <= high:
        raise ValueError("sorter reach changes at this latitude")
    yaw = degrees(atan2(dx, dy)) % 360
    if abs((yaw - b.yaw + 180) % 360 - 180) > 20:
        raise ValueError("sorter would be too skewed at this latitude")
    b.yaw = b.yaw2 = yaw


def _pitch(row, hubs, width, height):
    """Clear adjacent E/W copies. A different Y requires its own projection."""
    w, h = max(row.width, width), max(row.height, height)
    for i, a in enumerate(hubs):
        if any(not hubs_clear(a, b) for b in hubs[:i]):
            raise ValueError("insufficient station clearance at this latitude")
        for b in hubs:
            while not hubs_clear(a, (b[0], b[1] + w, b[2], b[3])):
                w += 1
                if w > b[3] * 5 // 2:
                    raise ValueError("station spacing exceeds this longitude band")
    return w, h


def fit_bounds(row: Row, band: Latitude | SliceBand, origin_y: int) -> tuple[Row, CellBounds]:
    """Fit at the signed row of local y=0; return a copy and half-open bounds."""
    if type(origin_y) is not int:
        raise ValueError("latitude origin must be an integer grid row")
    seg = band.segments
    if not row.buildings:
        raise ValueError("cannot place an empty stamp")
    bs = [Building(*_VALUES(b)) for b in row.buildings]
    mouths = _ports(row.buildings, bs, origin_y, seg)
    hubs = []
    for b in bs:
        if b.item in _SORTERS:
            # A Deuterium collector lifts from the second rigid mouth node,
            # which moves with its Fractionator, notably in rotated slices.
            if b.input in mouths and bs[mouths[b.input]].item == 2314:
                b.x, b.y = bs[b.input].x, bs[b.input].y
            _arm(b, bs, origin_y, seg)
        elif b.item in (2103, 2104):
            hubs.append((b.item, b.x, origin_y + b.y, seg))
    area = check(bs, mouths, band, origin_y)
    l, bottom, right, top = area
    if right - l > band.cells // 2:
        raise ValueError("layout is wider than half this longitude band")
    w, h = _pitch(row, hubs, right - l, top - bottom)
    return replace(row, width=w, height=h, buildings=bs), area


def fit(row: Row, band: Latitude | SliceBand, origin_y: int) -> Row:
    return fit_bounds(row, band, origin_y)[0]


def may_fit_centered(estimate: Estimate, latitude: Latitude) -> bool:
    """Necessary centre clearance only; never confuse repeat pitch with size."""
    # The encoded cursor can be closer to a band edge than the station
    # centre: its wire extent is not the full ground footprint. A three-cell
    # hull on both sides of one record forces at least *one* occupied cell
    # beyond the selection midpoint in both directions, not necessarily three.
    radius = int(bool(estimate.counts.keys() & {2103, 2104, 2208, 2209}))
    return latitude.min_row + radius <= latitude.row <= latitude.max_row - radius


def _extent(bs):
    # Same outward rounding as codec.bounds, without serializing and fully
    # validating each proposal again.
    ys = [b.y for b in bs]
    ys.extend(b.y2 for b in bs if b.y2 is not None)
    if not ys:
        raise ValueError("cannot place an empty stamp")
    return floor(min(ys)), ceil(max(ys))


def check_equatorial(row: Row) -> None:
    """Validate a compact equatorial stamp without silently moving its poles."""
    from .planet import latitude

    fitted = fit_centered(row, latitude(0))
    if any(b.item == 2201 and (b.x, b.y) != (p.x, p.y)
           for b, p in zip(row.buildings, fitted.buildings, strict=True)):
        raise ValueError('equatorial placement requires moving a power tower')


def fit_centered(row: Row, latitude: Latitude) -> Row:
    """Place the actual encoded cursor, not the padded tile centre, on the target."""
    south, north = _extent(row.buildings)
    for _ in range(3):
        origin = latitude.row - (south + north + 1) // 2
        # Reject too-tall proposals before copying their thousands of belts.
        # Allow one boundary cell for rounding projected fractional fittings.
        if origin + south + 1 < latitude.min_row or origin + north - 1 > latitude.max_row:
            raise ValueError("stamp crosses a latitude band boundary")
        corrected = fit(row, latitude, origin)
        south, north = _extent(corrected.buildings)
        if origin + (south + north + 1) // 2 == latitude.row:
            return corrected
    raise ValueError("the projected cursor is unstable at this latitude")
