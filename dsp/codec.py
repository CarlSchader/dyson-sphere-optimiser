"""Write native single-band and multi-area DSP factory blueprints."""

import base64
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import gzip
import math
import struct
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import quote

from .planet import BANDS, POLE_ROW, Pizza, Polar, pizza_spec, polar_spec

if TYPE_CHECKING:
    from .solar import Solar


@dataclass(slots=True)
class Building:
    """One placement. Links are list indices; missing second pose fields copy the first."""

    item: int
    model: int
    x: float
    y: float
    z: float = 0
    yaw: float = 0
    x2: float | None = None
    y2: float | None = None
    z2: float | None = None
    yaw2: float | None = None
    recipe: int = 0
    filter_id: int = 0
    output: int = -1
    input: int = -1
    output_to_slot: int = 0
    input_from_slot: int = 0
    output_from_slot: int = 0
    input_to_slot: int = 0
    output_offset: int = 0
    input_offset: int = 0
    params: tuple[int, ...] = ()


# Legacy, fixed-width records preserve both sorter endpoints without pitch/tilt.
_RECORD = struct.Struct("<ib8f2h2i6b3h")
MAX_BUILDINGS = 1_048_576


def _extents(buildings: Sequence[Building]) -> tuple[float, float, float, float]:
    """Check references against this stamp, not the eventual combined list."""
    if not 1 <= len(buildings) <= MAX_BUILDINGS:
        raise ValueError(f"expected 1 to {MAX_BUILDINGS} buildings")
    left = right = buildings[0].x
    bottom = top = buildings[0].y
    for i, b in enumerate(buildings):
        if b.item <= 0 or min(b.model, b.recipe, b.filter_id) < 0:
            raise ValueError(f"building {i}: invalid item, model, recipe or filter ID")
        if not (-1 <= b.input < len(buildings) and -1 <= b.output < len(buildings)):
            raise ValueError(f"building {i}: link index outside blueprint")
        if not all(math.isfinite(n) for n in (
            b.x, b.y, b.z, b.yaw, b.x2, b.y2, b.z2, b.yaw2
        ) if n is not None):
            raise ValueError(f"building {i}: non-finite pose")
        x2 = b.x if b.x2 is None else b.x2
        y2 = b.y if b.y2 is None else b.y2
        left, right = min(left, b.x, x2), max(right, b.x, x2)
        bottom, top = min(bottom, b.y, y2), max(top, b.y, y2)

    return left, bottom, right, top


def bounds(buildings: Sequence[Building]) -> tuple[int, int, int, int]:
    """Validate the layout and return encoded origin x/y and selection width/height."""
    left, bottom, right, top = _extents(buildings)
    # Only translate by whole cells: rounding individual positions would move ports.
    x0, y0 = math.floor(left), math.floor(bottom)
    w, h = math.ceil(right) - x0 + 1, math.ceil(top) - y0 + 1
    if max(w, h) > 32767:
        raise ValueError("blueprint dimensions exceed the area record")
    return x0, y0, w, h


class _Area(NamedTuple):
    segments: int
    width: int
    height: int


_Stamp = tuple[int, int, int, Sequence[Building]]  # area, x offset, y offset, local records


def _payload(areas: Sequence[_Area], root: int, cursor: tuple[int, int],
             stamps: Iterable[_Stamp]) -> bytes:
    height = sum(a.height for a in areas)
    data = bytearray(struct.pack("<7iB", 1, *cursor, root, areas[root].width, height, root, len(areas)))
    # Native area indices increase south to north. Each child is anchored to
    # its equatorward parent along the same meridian, not centered within it.
    for i, area in enumerate(areas):
        if i < root:
            parent, dy = i + 1, -area.height
        elif i > root:
            parent, dy = i - 1, areas[i - 1].height
        else:
            parent, dy = -1, 0
        data.extend(struct.pack("<bb6h", i, parent, 0, area.segments, 0, dy, area.width, area.height))

    count_offset = len(data)
    data.extend(bytes(4))
    base = 0
    for area_index, dx, dy, buildings in stamps:
        if base + len(buildings) > MAX_BUILDINGS:
            raise ValueError(f"blueprint exceeds {MAX_BUILDINGS} buildings")
        # Keep the original single-area subtraction, including signed zero.
        x0, y0 = -dx, -dy
        for i, b in enumerate(buildings, base):
            data.extend(_RECORD.pack(
                i, area_index, b.x - x0, b.y - y0, b.z,
                (b.x if b.x2 is None else b.x2) - x0,
                (b.y if b.y2 is None else b.y2) - y0,
                b.z if b.z2 is None else b.z2,
                b.yaw, b.yaw if b.yaw2 is None else b.yaw2,
                b.item, b.model, -1 if b.output == -1 else base + b.output,
                -1 if b.input == -1 else base + b.input,
                b.output_to_slot, b.input_from_slot, b.output_from_slot, b.input_to_slot,
                b.output_offset, b.input_offset, b.recipe, b.filter_id, len(b.params),
            ))
            if b.params:
                data.extend(struct.pack(f"<{len(b.params)}i", *b.params))
        base += len(buildings)
    if not base:
        raise ValueError('blueprint needs at least one building')
    struct.pack_into('<i', data, count_offset, base)
    return bytes(data)


# DSP's published MD5F file checksum (Wesmania/dspbp, MIT); not for security.
# The standard RFC 1321 sine table is used except at these eight positions.
def _constants() -> tuple[int, ...]:
    table = [int(abs(math.sin(i)) * 2**32) for i in range(1, 65)]
    table[1], table[6], table[12], table[15] = 0xE8D7B756, 0xA8304623, 0x6B9F1122, 0x39B40821
    table[19], table[21], table[24], table[27] = 0xC9B6C7AA, 0x02443453, 0x21F1CDE6, 0x475A14ED
    return tuple(table)


_CONSTANTS = _constants()
_SHIFTS = (7, 12, 17, 22) * 4 + (5, 9, 14, 20) * 4 + (4, 11, 16, 23) * 4 + (6, 10, 15, 21) * 4
_MASK = 0xFFFFFFFF


def _checksum(data: bytes) -> str:
    padded = data + b"\x80" + bytes((55 - len(data)) % 64) + struct.pack("<Q", len(data) * 8)
    state = (0x67452301, 0xEFDCAB89, 0x98BADCFE, 0x10325746)
    for block in struct.iter_unpack("<16I", padded):
        a, b, c, d = state
        for i, shift in enumerate(_SHIFTS):
            if i < 16:
                mix, word = (b & c) | (~b & d), i
            elif i < 32:
                mix, word = (b & d) | (c & ~d), (5 * i + 1) % 16
            elif i < 48:
                mix, word = b ^ c ^ d, (3 * i + 5) % 16
            else:
                mix, word = c ^ (b | ~d), (7 * i) % 16
            value = (a + mix + _CONSTANTS[i] + block[word]) & _MASK
            rotated = (value << shift) | (value >> (32 - shift))
            a, b, c, d = d, (b + rotated) & _MASK, b, c
        state = tuple((x + y) & _MASK for x, y in zip(state, (a, b, c, d)))
    return struct.pack("<4I", *state).hex().upper()


def _encode(areas: Sequence[_Area], root: int, cursor: tuple[int, int], stamps: Iterable[_Stamp],
            title: str, icon: int, description: str) -> str:
    if not isinstance(title, str) or not isinstance(description, str):
        raise ValueError("blueprint title and description must be text")
    if type(icon) is not int or not 0 <= icon <= 0x7FFFFFFF:
        raise ValueError("blueprint icon must be a non-negative 32-bit ID")
    title = title.translate(str.maketrans("", "", "\n\r\t\u2028\u2029"))
    # One icon, fixed .NET ticks (2026-01-01), target catalog version.
    header = (f"BLUEPRINT:0,10,{icon},0,0,0,0,0,639028224000000000,0.10.35.29659,"
              f"{quote(title, safe='')},{quote(description, safe='')}")
    if len(header) >= 32768:
        raise ValueError("blueprint title or description too long")
    try:
        payload = _payload(areas, root, cursor, stamps)
    except (struct.error, OverflowError, TypeError) as exc:
        raise ValueError(f"invalid blueprint building data: {exc}") from exc
    body = base64.b64encode(gzip.compress(payload, compresslevel=6, mtime=0)).decode("ascii")
    # The opening quote participates in the checksum; the closing one does not.
    text = f'{header}"{body}'
    return f'{text}"{_checksum(text.encode("ascii"))}'


def encode(buildings: list[Building], title: str, icon: int, description: str = "", *,
           segments: int = 200) -> str:
    """Encode a centered, single-band layout using its native longitude segments."""
    if type(segments) is not int or not any(b.segments == segments for b in BANDS):
        raise ValueError('unknown standard-planet longitude segment count')
    try:
        x0, y0, w, h = bounds(buildings)
    except (TypeError, OverflowError) as exc:
        raise ValueError(f'invalid blueprint building data: {exc}') from exc
    return _encode([_Area(segments, w, h)], 0, (w // 2, h // 2),
                   [(0, -x0, -y0, buildings)], title, icon, description)


def _slice_stamps(spec: Pizza, placements: Iterable[_Stamp]) -> Iterable[_Stamp]:
    north = spec.hemisphere == 'north'
    for index, dx, dy, buildings in placements:
        if type(index) is not int or not 0 <= index < len(spec.bands):
            raise ValueError('invalid pizza band index')
        if type(dx) is not int or type(dy) is not int:
            raise ValueError('pizza offsets must be whole grid cells')
        if not isinstance(buildings, Sequence) or isinstance(buildings, (str, bytes)):
            raise ValueError('pizza stamp must be a sequence of buildings')
        if not buildings:
            continue
        band = spec.bands[index]
        left, bottom, right, top = _extents(buildings)
        if not (left + dx >= 0 and right + dx < band.width
                and bottom + dy >= 0 and top + dy <= band.height - 1):
            raise ValueError(f'building or endpoint outside pizza band {index}')
        wire_index = index if north else len(spec.bands) - 1 - index
        # Northern band 0 starts at planet row +1. Its wire area starts at
        # the empty shared equator, whereas the south band's origin is -80.
        yield wire_index, dx, dy + int(north and index == 0), buildings


def encode_slice(spec: Pizza, placements: Iterable[_Stamp], title: str, icon: int,
                 description: str = '') -> str:
    """Encode one pre-fitted sector with the cursor on its western equator corner.

    Each placement is (equator-first band index, x, y, buildings). Offsets
    are measured east and north from the band's southwest cell. Links are
    local to each stamp. Neither hemisphere reflects nor recenters its poses.
    """
    if not isinstance(spec, Pizza) or spec != pizza_spec(spec.slices, spec.hemisphere):
        raise ValueError('expected a standard pizza sector specification')
    # Include both bounding meridians and the equator in the selection, even
    # if some or all of a band's occupiable rows are empty.
    areas = [_Area(b.segments, b.width + 1, b.height + int(b.index == 0)) for b in spec.bands]
    root = 0
    if spec.hemisphere == 'south':
        areas.reverse()
        root = len(areas) - 1
    cursor = (0, areas[root].height - 1 if spec.hemisphere == 'south' else 0)
    return _encode(areas, root, cursor, _slice_stamps(spec, placements), title, icon, description)


def encode_solar(site: 'Solar') -> str:
    """Encode a connected field with explicit band ownership and one common meridian."""
    from .solar import PANEL
    from .solar_layout import validate

    validate(site.rings)
    if site.rings[0].row < site.south or site.rings[-1].row > site.north:
        raise ValueError('solar field extends outside the requested latitude interval')
    if site.limit is not None and site.panels > site.limit:
        raise ValueError('solar field exceeds the building or Mass Construction limit')
    bands = site.areas
    root = max(range(len(bands)), key=lambda i: bands[i].cells)
    areas = [_Area(b.segments, b.cells, b.height) for b in bands]
    cursor_row = site.cursor_row
    if len(areas) == 1 and not any(r.closed for r in site.rings):
        # A partial arc need not select empty land all the way around the planet.
        end = max(r.xs[-1] for r in site.rings)
        areas[0] = areas[0]._replace(width=min(bands[0].cells, math.ceil(end) + 1))
    # Offsets are relative to the target area's SW corner, NOT the SW
    # corner of the complete selection. South caps have a negative cursor Y.
    cursor = areas[root].width // 2, cursor_row - bands[root].min_row

    def stamps():
        i = 0
        for ring in site.rings:
            while i < len(bands) and ring.row > bands[i].max_row:
                i += 1
            if i >= len(bands) or ring.row < bands[i].min_row or ring.cells != bands[i].cells:
                raise ValueError('solar ring outside its native area')
            if ring.xs[-1] >= areas[i].width:
                raise ValueError('solar ring exceeds its native circumference')
            yield i, 0, ring.row - bands[i].min_row, [Building(PANEL.id, PANEL.model, x, 0) for x in ring.xs]

    label = f'{site.panels} Solar Panel{"s" if site.panels != 1 else ""}'
    if abs(cursor_row) == POLE_ROW:
        target = 'North Pole' if cursor_row > 0 else 'South Pole'
    else:
        target = f'row {cursor_row:+d}'
    return _encode(areas, root, cursor, stamps(), label, PANEL.id, f'Place cursor on {target}. Connect to grid.')


def _polar_stamps(spec: Polar, placements: Iterable[_Stamp]) -> Iterable[_Stamp]:
    north = spec.hemisphere == 'north'
    for index, dx, dy, buildings in placements:
        if type(index) is not int or not 0 <= index < len(spec.bands):
            raise ValueError('invalid polar band index')
        if type(dx) is not int or type(dy) is not int:
            raise ValueError('polar offsets must be whole grid cells')
        if not isinstance(buildings, Sequence) or isinstance(buildings, (str, bytes)):
            raise ValueError('polar stamp must be a sequence of buildings')
        if not buildings:
            continue
        band = spec.bands[index]
        left, bottom, right, top = _extents(buildings)
        if not (0 <= left + dx and right + dx <= band.cells - 1
                and 0 <= bottom + dy and top + dy <= band.height - 1):
            raise ValueError(f'building or endpoint outside polar band {band.index}')
        wire_index = index if north else len(spec.bands) - 1 - index
        yield wire_index, dx, dy, buildings


def encode_polar(spec: Polar, placements: Iterable[_Stamp], title: str, icon: int,
                 description: str = '') -> str:
    """Encode concentric polar rings anchored on the root band's equatorward edge.

    Each placement is (equatorward-first index into spec.bands, x, y, buildings).
    All building coordinates must stay within [0, cells - 1] x [0, height - 1],
    with no belt wrapping across the meridian seam.
    """
    if (not isinstance(spec, Polar) or not spec.bands
            or spec != polar_spec(spec.hemisphere, spec.bands[0].index)):
        raise ValueError('expected a standard polar ring specification')
    areas = [_Area(b.segments, b.cells, b.height) for b in spec.bands]
    root = 0
    if spec.hemisphere == 'south':
        areas.reverse()
        root = len(areas) - 1
    cursor = (0, areas[root].height - 1 if spec.hemisphere == 'south' else 0)
    return _encode(areas, root, cursor, _polar_stamps(spec, placements), title, icon, description)
