"""Physical clearance certificate for a generated single-band layout.

Cardinal build boxes in local metres, from the DSP Workshop prefab facts
listed in docs/blueprint-format.md. These checks are for this generator's
connected rows, not an arbitrary external blueprint validator.
"""

from functools import lru_cache
from math import ceil, floor, hypot

from .catalog import AUX_MACHINES, MACHINES
from .planet import CELL_METRES, scale_range

_KINDS = {i: m.kind for i, m in (MACHINES | AUX_MACHINES).items()} | {2208: "receiver", 2311: "ejector"}
_HUB = ((0, 0, 4, 2.75), (0, 0, 2.75, 4))
# East/north centre offset and half dimensions. A station and splitter
# occupy crosses, and the chemical plant leaves two rear pole notches.
# The Ray Receiver's dish cross overhangs z=4.5..5.5 m above a narrower
# ground core so belts can pass under the dish at dy=±3.
_BOXES = {
    "ils": _HUB, "pls": _HUB,
    "receiver": ((0, 0, 4.7, 2.7), (0, 0, 2.7, 4.7)),
    "receiver_ground": ((0, 0, 2.925, 2.35),),
    # The Exchanger's upper housing starts 5.605 m above the ground.
    "exchanger": ((0, 0, 5.85, 5.85),), "exchanger_ground": ((0, 0, 3.9, 3.9),),
    "ejector": ((0, 0, 2.725, 2.725),),
    "fractionator": ((0, 0, 2.25, 2.25),),
    "piler": ((0, 0, .5, 1.45),),
    "splitter": ((0, 0, .625, 1.19), (0, 0, 1.19, .625)),
    "parallel_splitter": ((0, 0, .825, 1.19),),
    "smelter": ((0, 0, 1.45, 1.45),), "assembler": ((0, 0, 1.91, 1.91),),
    "lab": ((0, 0, 2.8, 2.8),), "refinery": ((.008, -.3, 1.754, 3.6),),
    "collider": ((-.7, -.056, 5.15, 2.96), (-.4, 0, 4.8, 2.78)),
    "chemical": ((-2.5, -.02, 1.5, 1.52), (.65, .6, 3.5, 2.2), (3.4, .58, .9, 1.25)),
    "box": ((0, 0, 1.55, 1.65),), "coater": ((0, .15, .35, 1.75),),
    "power": ((0, 0, .3, .3),), "belt": ((0, 0, .23, .23),),
}


@lru_cache(maxsize=96)
def _boxes(kind, turns):
    rects = _BOXES[kind]
    for _ in range(turns):
        rects = tuple((y, -x, h, w) for x, y, w, h in rects)
    return tuple(((x - w) / CELL_METRES, (y - h) / CELL_METRES,
                  (x + w) / CELL_METRES, (y + h) / CELL_METRES) for x, y, w, h in rects)


def _body(b, scale, *, margin=False, ground=False):
    kind = _KINDS[b.item]
    if margin and kind in ("sorter", "belt"):
        # Include both wire endpoints, including fractional contacts just
        # beyond the last integer site. A stamp cannot straddle a tropic.
        if kind == "sorter":
            yield min(b.x, b.x2) - .5, min(b.y, b.y2) - .5, max(b.x, b.x2) + .5, max(b.y, b.y2) + .5
        else:
            yield b.x - .5, b.y - .5, b.x + .5, b.y + .5
    elif kind == "sorter":
        r = .26 / CELL_METRES
        yield (min(b.x, b.x2) - r / scale, min(b.y, b.y2) - r,
               max(b.x, b.x2) + r / scale, max(b.y, b.y2) + r)
    elif kind == "power" and margin:
        r = 1.76 / CELL_METRES
        yield b.x - r / scale, b.y - r, b.x + r / scale, b.y + r
    elif kind != "distributor" and not (kind == "lab" and b.z > 0):
        box_kind = kind + '_ground' if ground and kind in ('receiver', 'exchanger') else kind
        if kind == 'splitter' and b.model == 39:
            box_kind = 'parallel_splitter'
        for l, s, r, n in _boxes(box_kind, round(b.yaw / 90) % 4):
            yield b.x + l / scale, b.y + s, b.x + r / scale, b.y + n


def _envelope(bs, scale):
    west, south, east, north = float("inf"), float("inf"), -float("inf"), -float("inf")
    for b in bs:
        for l, s, r, n in _body(b, scale, margin=True):
            west, south = min(west, l), min(south, s)
            east, north = max(east, r), max(north, n)
    return floor(west + .5), floor(south + .5), ceil(east + .5), ceil(north + .5)


def footprint(row):
    """Half-open cell envelope at equatorial scale. Station radii are separate."""
    return _envelope(row.buildings, 1)


class _Map:
    """Spatial hash of occupied rectangles, for ruling out obstructions."""
    def __init__(self):
        self.cells = {}

    @staticmethod
    def buckets(l, s, r, n):
        for x in range(floor(l / 4), floor(r / 4) + 1):
            for y in range(floor(s / 4), floor(n / 4) + 1):
                yield x, y

    def blocked(self, rect, ignore=()):
        l, s, r, n = rect
        for bucket in self.buckets(*rect):
            for old, (x, y, u, v) in self.cells.get(bucket, ()):
                if old not in ignore and l <= u and x <= r and s <= v and y <= n:
                    return True
        return False

    def mark(self, rect, owner):
        for bucket in self.buckets(*rect):
            self.cells.setdefault(bucket, []).append((owner, rect))


def _collisions(bs, mouths, narrow):
    solids = _Map()
    has_overhang = any(b.item in (2208, 2209) for b in bs)
    ground = _Map() if has_overhang else solids
    for i, b in enumerate(bs):
        kind = _KINDS[b.item]
        if kind in ("belt", "sorter", "power"):
            continue
        # A Mk.I depot on a splitter occupies the same stack. Keep its
        # wider outline, but share the base's own port-mouth exemptions.
        owner = (b.input if b.item == 2101 and b.z == 2 and b.input >= 0
                 and bs[b.input].item == 2020 and (b.x, b.y) == (bs[b.input].x, bs[b.input].y) else i)
        for rect in _body(b, narrow):
            if solids.blocked(rect, (owner,)):
                raise ValueError("facility footprints overlap at this latitude")
            solids.mark(rect, owner)
            if has_overhang and kind not in ('receiver', 'exchanger'):
                ground.mark(rect, owner)
        if kind in ('receiver', 'exchanger'):
            for rect in _body(b, narrow, ground=True):
                ground.mark(rect, i)
    # Belt add-ons and sorter arms intentionally bridge cargo belts. Block
    # those cells for power without rejecting those legal intersections.
    occupied = _Map()
    coats = tuple(i for i, b in enumerate(bs) if b.item == 2313)
    for i, b in enumerate(bs):
        kind = _KINDS[b.item]
        if kind not in ("belt", "sorter"):
            continue
        if kind == "sorter":
            ignore = (b.input, b.output, mouths.get(b.input), mouths.get(b.output))
        else:
            ignore = (*coats, mouths.get(i))
        for rect in _body(b, narrow):
            if ground.blocked(rect, ignore):
                raise ValueError("belt or arm meets a facility at this latitude")
            occupied.mark(rect, i)
    return solids, occupied


def _pole_valid(x, y, narrow, maps):
    r = .31 / CELL_METRES
    box = x - r / narrow, y - r, x + r / narrow, y + r
    return not any(m.blocked(box) for m in maps)


def _network(points, span, scale, exchangers=()):
    # Component labels, including separately powered rows of a packed plan.
    groups = list(range(len(points)))
    for i, (x, y) in enumerate(points):
        for j, (u, v) in enumerate(points[:i]):
            # An exchanger links over 15.5 m rather than a Tesla tower's 22.5 m.
            reach = 12.25 if (x, y) in exchangers or (u, v) in exchangers else span
            if groups[i] != groups[j] and hypot((x - u) * scale, y - v) <= reach:
                old, new = groups[i], groups[j]
                groups = [new if g == old else g for g in groups]
    return groups


def _power(bs, narrow, wide, maps, area):
    poles = [b for b in bs if b.item == 2201]
    fixed = [(b.x, b.y) for b in bs if b.item in (2208, 2209)]
    exchangers = {(b.x, b.y) for b in bs if b.item == 2209}
    if not poles and not fixed:
        raise ValueError("no power towers in layout")
    targets = []
    for b in bs:
        if _KINDS[b.item] in ("belt", "power", "receiver", "exchanger", "box", "splitter"):
            continue
        if b.x2 is None:
            targets.append(((b.x, b.y),))
        else:
            targets.append(((b.x, b.y), (b.x2, b.y2)))

    def covers(site, ends):
        x, y = site
        radius = 5.5 if site in exchangers else 8.30  # 7 m / 10.5 m, with margin
        return all(((x - u) * wide) ** 2 + (y - v) ** 2 <= radius ** 2 for u, v in ends)

    def clear(site, others):
        x, y = site
        return (_pole_valid(x, y, narrow, maps) and
                all(hypot((x - u) * narrow, y - v) * CELL_METRES >= 3.52 for u, v in others))

    original = [(b.x, b.y) for b in poles]
    sites = []
    for i, site in enumerate(original):
        if not clear(site, sites + fixed):
            # Compression can close a two-cell gap next to a machine. Keep
            # the same pole count and stay inside the original stamp.
            x, y = site
            moves = [(x + dx, y + dy) for dx in range(-4, 5) for dy in range(-4, 5)
                     if area[0] <= x + dx < area[2] and area[1] <= y + dy < area[3]]
            options = [p for p in moves if clear(p, sites + original[i + 1:] + fixed)]
            if not options:
                raise ValueError("no clear power site at this latitude")
            nearby = [t for t in targets if covers(site, t)]
            site = min(options, key=lambda p: (sum(not covers(p, t) for t in nearby),
                                              hypot(x - p[0], y - p[1])))
        sites.append(site)
    # Long arrays can have hundreds of poles. Only nearby ones can power
    # the whole sorter transfer, not merely the building on one end.
    nodes = sites + fixed
    nearby = {}
    for x, y in nodes:
        i, j = floor(x / 9), floor(y / 9)
        for a in range(i - 1, i + 2):
            for b in range(j - 1, j + 2):
                nearby.setdefault((a, b), []).append((x, y))
    for ends in targets:
        x, y = ends[0]
        candidates = nearby.get((floor(x / 9), floor(y / 9)), ())
        if not any(covers(site, ends) for site in candidates):
            raise ValueError("power coverage falls short at this latitude")
    if wide > 1 or sites != original:
        before = _network(original + fixed, 17.89, 1, exchangers)
        after = _network(nodes, 17.8, wide, exchangers)
        if len(set(zip(before, after))) > len(set(before)):
            raise ValueError("power towers cannot link at this latitude")
    for pole, point in zip(poles, sites):
        pole.x, pole.y = point
    return sites != original


def check(bs, mouths, band, origin_y):
    """Validate complete occupied bounds, obstructions and electric coverage."""
    area = _envelope(bs, 1)
    _, south, _, north = area
    if origin_y + south < band.min_row or origin_y + north - 1 > band.max_row:
        raise ValueError("stamp crosses a latitude band boundary")
    lo, hi = scale_range(origin_y + south, origin_y + north - 1, band.segments)
    if lo < .845 or hi > 1.14:
        raise ValueError("longitude spacing is outside the supported latitude range")
    narrow, wide = min(1., lo), max(1., hi)
    maps = _collisions(bs, mouths, narrow)
    moved = _power(bs, narrow, wide, maps, area)
    if any(b.item == 2311 for b in bs):
        from .sail import check_clearance

        check_clearance([(bs, origin_y, band.cells)])
    result = _envelope(bs, narrow) if moved or narrow != 1 else area
    if origin_y + result[1] < band.min_row or origin_y + result[3] - 1 > band.max_row:
        raise ValueError("power sites cross a latitude band boundary")
    return result
