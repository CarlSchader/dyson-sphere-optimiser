"""Write a single equatorial DSP factory blueprint. See docs/blueprint-format.md."""

import base64
from dataclasses import dataclass
import gzip
import math
import struct
from urllib.parse import quote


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


def bounds(buildings: list[Building]) -> tuple[int, int, int, int]:
    """Validate the layout and return encoded origin x/y and selection width/height."""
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

    # Only translate by whole cells: rounding individual positions would move ports.
    x0, y0 = math.floor(left), math.floor(bottom)
    w, h = math.ceil(right) - x0 + 1, math.ceil(top) - y0 + 1
    if max(w, h) > 32767:
        raise ValueError("blueprint dimensions exceed the area record")
    return x0, y0, w, h


def _payload(buildings: list[Building]) -> bytes:
    x0, y0, w, h = bounds(buildings)
    data = bytearray(struct.pack("<7iB", 1, w // 2, h // 2, 0, w, h, 0, 1))
    data.extend(struct.pack("<bb6h", 0, -1, 0, 200, 0, 0, w, h))
    data.extend(struct.pack("<i", len(buildings)))
    for i, b in enumerate(buildings):
        data.extend(_RECORD.pack(
            i, 0, b.x - x0, b.y - y0, b.z,
            (b.x if b.x2 is None else b.x2) - x0,
            (b.y if b.y2 is None else b.y2) - y0,
            b.z if b.z2 is None else b.z2,
            b.yaw, b.yaw if b.yaw2 is None else b.yaw2,
            b.item, b.model, b.output, b.input, b.output_to_slot, b.input_from_slot,
            b.output_from_slot, b.input_to_slot, b.output_offset, b.input_offset,
            b.recipe, b.filter_id, len(b.params),
        ))
        if b.params:
            data.extend(struct.pack(f"<{len(b.params)}i", *b.params))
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


def encode(buildings: list[Building], title: str, icon: int, description: str = "") -> str:
    """Return a reproducible, clipboard-ready string without changing the layout."""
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
        payload = _payload(buildings)
    except (struct.error, OverflowError, TypeError) as exc:
        raise ValueError(f"invalid blueprint building data: {exc}") from exc
    body = base64.b64encode(gzip.compress(payload, compresslevel=6, mtime=0)).decode("ascii")
    # The opening quote participates in the checksum; the closing one does not.
    text = f'{header}"{body}'
    return f'{text}"{_checksum(text.encode("ascii"))}'
