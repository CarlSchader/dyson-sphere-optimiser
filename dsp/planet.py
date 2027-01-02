"""Standard terrestrial-planet grid. Quantities are small build cells unless noted.

Rows are signed (north positive). A tropic's grid line belongs to the band
nearer the equator. Pitches, not physical building footprints, are specified
here; see docs/latitude.md for references and the limits of the model.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction

RADIUS_METRES = 200
EQUATOR_CELLS = 1000
CELLS_PER_SEGMENT = 5
DEGREES_PER_ROW = Fraction(360, EQUATOR_CELLS)
CELL_METRES = math.tau * RADIUS_METRES / EQUATOR_CELLS


@dataclass(frozen=True)
class Band:
    index: int
    first_row: int  # inclusive unsigned centre rows, mirrored in the south
    last_row: int
    segments: int  # native longitudeSegmentCount, NOT small build cells

    @property
    def cells(self) -> int:
        """Number of small E/W cells around one complete parallel."""
        return CELLS_PER_SEGMENT * self.segments


# Per hemisphere, ring heights exclude the separate, common equator line.
# The inner side owns the tropic: e.g. row 80 is still equatorial; 81 isn't.
# Ordinary factories stop before the polar disk. Standalone solar panels
# use its native area separately, since longitudes coincide at the pole.
_RING_SIZES = ((80, 200), (50, 160), (25, 120), (25, 100), (15, 80), (15, 60),
               (10, 40), (10, 32), (5, 20), (5, 16), (5, 8))


def _bands() -> tuple[Band, ...]:
    edge = 0
    bands = []
    for i, (height, segments) in enumerate(_RING_SIZES):
        bands.append(Band(i, edge + 1 if i else 0, edge + height, segments))
        edge += height
    return tuple(bands)


BANDS = _bands()
MAX_ROW = BANDS[-1].last_row
MAX_LATITUDE = MAX_ROW * DEGREES_PER_ROW
_SEGMENTS = frozenset(b.segments for b in BANDS)
# Common whole-segment meridians in all four rings (the 40 variant ends one ring sooner).
SUPPORTED_SLICES = (2, 4, 5, 10, 20, 40)


def _row_number(row):
    if type(row) not in (int, float) and not isinstance(row, Fraction):
        raise ValueError('planet row must be a finite number')
    if not -MAX_ROW <= row <= MAX_ROW:
        raise ValueError(f'planet row must be within −{MAX_ROW}..{MAX_ROW}; polar disk not supported')
    return row


def band_at_row(row: int | float | Fraction) -> Band:
    """Native ring at a signed grid position; either sign of a tropic maps inwards."""
    absolute = abs(_row_number(row))
    return next(b for b in BANDS if absolute <= b.last_row)


def scale_x(row: int | float | Fraction, segments: int | None = None) -> float:
    """E/W distance in equatorial-cell units, with NO clamp on wider cells.

    Passing an explicit native segment count evaluates that ring's metric at a
    fractional position or at its one-sided boundary. The ideal sphere is
    rotationally symmetric: at a fixed row, absolute longitude doesn't matter.
    """
    if segments is None:
        segments = band_at_row(row).segments
    else:
        _row_number(row)
        if type(segments) is not int or segments not in _SEGMENTS:
            raise ValueError('unknown standard-planet longitude segment count')
    return (EQUATOR_CELLS / (CELLS_PER_SEGMENT * segments)) * math.cos(float(row) * math.tau / EQUATOR_CELLS)


def scale_range(first: int | float | Fraction, last: int | float | Fraction, segments: int) -> tuple[float, float]:
    """Narrowest and widest metric over a continuous N/S interval in one specified ring."""
    _row_number(first)
    _row_number(last)
    if first > last:
        raise ValueError('latitude interval must be ordered south to north')
    far = max(abs(first), abs(last))
    near = 0 if first <= 0 <= last else min(abs(first), abs(last))
    return scale_x(far, segments), scale_x(near, segments)


@dataclass(frozen=True)
class Latitude:
    requested: Fraction  # precise signed input, before snapping the native cursor
    row: int  # signed centre/cursor row, not a distance from a single band's midpoint
    band: Band

    @property
    def degrees(self) -> Fraction:
        return self.row * DEGREES_PER_ROW

    @property
    def requested_row(self) -> Fraction:
        return self.requested / DEGREES_PER_ROW

    @property
    def segments(self) -> int:
        return self.band.segments

    @property
    def cells(self) -> int:
        return self.band.cells

    @property
    def min_row(self) -> int:
        return -self.band.last_row if self.row <= 0 or self.band.index == 0 else self.band.first_row

    @property
    def max_row(self) -> int:
        return self.band.last_row if self.row >= 0 or self.band.index == 0 else -self.band.first_row


_ANGLE = re.compile(r'[+-]?(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)')


def latitude_angle(value: str | int | float | Fraction) -> Fraction:
    """Parse a finite signed angle; the placement mode sets its permitted range."""
    if type(value) is int or isinstance(value, Fraction):
        angle = Fraction(value)
    elif isinstance(value, (str, float)):
        text = str(value).strip()
        if len(text) > 80 or not _ANGLE.fullmatch(text):
            raise ValueError('latitude must be finite signed degrees, e.g. -45 or 28.8')
        try:
            angle = Fraction(text)
        except ZeroDivisionError:
            raise ValueError('latitude denominator cannot be zero') from None
    else:
        raise ValueError('latitude must be finite signed degrees')
    if max(angle.numerator.bit_length(), angle.denominator.bit_length()) > 256:
        raise ValueError('latitude must fit in a 256-bit fraction')
    return angle


def _nearest_row(angle: Fraction) -> int:
    grid = angle / DEGREES_PER_ROW
    return math.floor(abs(grid) + Fraction(1, 2)) * (-1 if grid < 0 else 1)


def latitude(value: str | int | float | Fraction) -> Latitude:
    """Resolve a requested angle to the nearest native row; half cells snap poleward."""
    angle = latitude_angle(value)
    if abs(angle) > MAX_LATITUDE:
        raise ValueError('latitude must be within −88.2°..88.2° on a standard planet; polar disk not supported')
    row = _nearest_row(angle)
    return Latitude(angle, row, band_at_row(row))


POLE_ROW = EQUATOR_CELLS // 4
POLAR_DISK = Band(len(BANDS), MAX_ROW + 1, POLE_ROW, 4)


def solar_row(value: str | int | float | Fraction) -> int:
    """Nearest signed panel row, including the polar disk and the pole itself."""
    angle = latitude_angle(value)
    if abs(angle) > 90:
        raise ValueError('solar latitude must be within −90°..90°')
    return _nearest_row(angle)


def solar_interval(south, north) -> tuple[int, int]:
    """Whole panel centre rows inside the specified inclusive interval."""
    lo, hi = latitude_angle(south), latitude_angle(north)
    if not -90 <= lo <= hi <= 90:
        raise ValueError('latitude band must be ordered south to north within −90°..90°')
    first, last = math.ceil(lo / DEGREES_PER_ROW), math.floor(hi / DEGREES_PER_ROW)
    if first > last:
        raise ValueError('latitude band contains no grid row')
    return first, last


def solar_band(row: int) -> Band:
    if type(row) is not int or abs(row) > POLE_ROW:
        raise ValueError('invalid solar panel row')
    return POLAR_DISK if abs(row) > MAX_ROW else band_at_row(row)


@dataclass(frozen=True)
class SliceBand:
    band: Band
    width: int  # pitch (cells between meridians); encoded seam-to-seam width is width + 1
    min_row: int  # signed and inclusive, always the LOCAL y=0 of this band
    max_row: int

    @property
    def index(self) -> int:
        return self.band.index

    @property
    def segments(self) -> int:
        return self.band.segments

    @property
    def cells(self) -> int:
        return self.band.cells

    @property
    def height(self) -> int:
        return self.max_row - self.min_row + 1

    @property
    def center_x(self) -> Fraction:
        """Middle meridian measured from the western edge; may be a half cell."""
        return Fraction(self.width, 2)


@dataclass(frozen=True)
class Pizza:
    slices: int  # number of identical wedges in ONE hemisphere
    hemisphere: str
    bands: tuple[SliceBand, ...]  # equator first, including in the south

    @property
    def angle(self) -> Fraction:
        return Fraction(360, self.slices)

    @property
    def max_latitude(self) -> Fraction:
        """Poleward extent in unsigned degrees; actual buildings need not occupy every row."""
        return self.bands[-1].band.last_row * DEGREES_PER_ROW


def pizza_spec(slices: int = 20, hemisphere: str = 'north') -> Pizza:
    """Sector with exactly repeatable meridians from the equator to its last full ring.

    The equator is shared, so neither hemisphere owns row zero. x=0 of each
    ring uses the SAME west meridian, not an independently rounded centreline.
    """
    if type(slices) is not int or slices not in SUPPORTED_SLICES:
        raise ValueError('slices per hemisphere must be one of: ' + ', '.join(map(str, SUPPORTED_SLICES)))
    if hemisphere not in ('north', 'south'):
        raise ValueError("hemisphere must be 'north' or 'south'")
    rings = []
    for band in BANDS[:4]:
        if band.segments % slices:
            break  # notably, 500/40 is 12.5 cells, not a legal repeat pitch
        lo, hi = max(1, band.first_row), band.last_row
        if hemisphere == 'south':
            lo, hi = -hi, -lo
        rings.append(SliceBand(band, band.cells // slices, lo, hi))
    return Pizza(slices, hemisphere, tuple(rings))


# High-latitude rings with height >= 10 rows so neither dishes nor stations
# cross a tropic: Bands 4..7 (65.16° through 82.80°).
POLAR_BANDS = BANDS[4:8]


@dataclass(frozen=True)
class PolarBand:
    band: Band
    min_row: int  # signed and inclusive, always the LOCAL y=0 of this band
    max_row: int

    @property
    def index(self) -> int:
        return self.band.index

    @property
    def segments(self) -> int:
        return self.band.segments

    @property
    def cells(self) -> int:
        return self.band.cells

    @property
    def height(self) -> int:
        return self.max_row - self.min_row + 1

    @property
    def width(self) -> int:
        """Full circumference in small build cells around this ring."""
        return self.band.cells


def solar_areas(south: int, north: int) -> tuple[PolarBand, ...]:
    """Native areas in wire order, clipping only the two outside edges."""
    if type(south) is not int or type(north) is not int or not -POLE_ROW <= south <= north <= POLE_ROW:
        raise ValueError('invalid solar latitude interval')
    rings = []
    lo = south
    while lo <= north:
        band = solar_band(lo)
        edge = -band.first_row if lo < 0 and band.index else band.last_row
        hi = min(north, edge)
        rings.append(PolarBand(band, lo, hi))
        lo = hi + 1
    return tuple(rings)


@dataclass(frozen=True)
class Polar:
    hemisphere: str
    bands: tuple[PolarBand, ...]  # equatorward-to-poleward contiguous rings

    @property
    def min_latitude(self) -> Fraction:
        """Equatorward edge in unsigned degrees (where the paste cursor sits)."""
        return self.bands[0].band.first_row * DEGREES_PER_ROW

    @property
    def max_latitude(self) -> Fraction:
        """Poleward edge in unsigned degrees."""
        return self.bands[-1].band.last_row * DEGREES_PER_ROW

    @property
    def cursor_row(self) -> int:
        """Signed planet row where the blueprint cursor sits."""
        root = self.bands[0]
        return root.min_row if self.hemisphere == 'north' else root.max_row

    @property
    def cursor_latitude(self) -> Fraction:
        """Signed degrees of the blueprint paste cursor row."""
        return self.cursor_row * DEGREES_PER_ROW


def polar_spec(hemisphere: str = 'north', start_band: int = 4) -> Polar:
    """Concentric polar rings from `start_band` (4..7) through Band 7."""
    if hemisphere not in ('north', 'south'):
        raise ValueError("hemisphere must be 'north' or 'south'")
    if type(start_band) is not int or not 4 <= start_band <= 7:
        raise ValueError('polar start_band must be 4, 5, 6 or 7')
    rings = []
    for band in BANDS[start_band:8]:
        lo, hi = band.first_row, band.last_row
        if hemisphere == 'south':
            lo, hi = -hi, -lo
        rings.append(PolarBand(band, lo, hi))
    return Polar(hemisphere, tuple(rings))
