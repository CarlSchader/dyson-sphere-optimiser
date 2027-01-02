"""DSP photovoltaic capacity vs solar elevation, and seasonal/day sampling.

The Sun direction is shared by the whole farm. In particular, summing each
panel's individual minimum is not the minimum of a circumplanetary ring.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import acos, cos, pi, radians, sin, sqrt, tau
from typing import TYPE_CHECKING

from .planet import EQUATOR_CELLS

if TYPE_CHECKING:
    from .solar_layout import SolarRing

# PowerGeneratorComponent.EnergyCap_PV, vanilla 0.10.35.29659. Evaluate
# the curve BEFORE scaling by the planet's displayed luminosity. The game
# stores whole joules per 60 Hz tick; these estimates use double precision.
_HORIZON = 0.8572444915771484
_SLOPE = 2.5
_JOULES = 6000
_KW = 60 / 1000
HOURS = 144
SEASONS = 48


@dataclass(frozen=True)
class SolarPower:
    nameplate_kw: float  # full sun for every panel at the specified efficiency
    average_kw: float
    minimum_kw: float
    maximum_kw: float


def panel_kw(sun_dot: float, efficiency: float = 100) -> float:
    """Available kW given the dot product of local up and direction to the sun."""
    light = min(1., max(0., _HORIZON + _SLOPE * sun_dot))
    return int(_JOULES * efficiency / 100 * light) * _KW


def declinations(tilt: float) -> tuple[tuple[float, float], ...]:
    # Uniform orbital phase, NOT uniform declination. The second half of
    # the orbit repeats the same values in reverse, excluding the endpoints.
    amplitude = abs(sin(radians(tilt)))
    if amplitude < 1e-12:
        return ((0., 1.),)
    ds = [amplitude * cos(tau * j / SEASONS) for j in range(SEASONS // 2 + 1)]
    return tuple((d, sqrt(max(0., 1 - d * d))) for d in ds)


def _annual(values):
    if len(values) == 1:
        return values[0]
    return (values[0] + values[-1] + 2 * sum(values[1:-1])) / SEASONS


def _positive_mean(a, b):
    """Day mean of the positive portion of a + b cos(hour), b >= 0."""
    if a >= b:
        return a
    if a <= -b:
        return 0.
    edge = acos(-a / b)
    return (a * edge + b * sin(edge)) / pi


def day_means(row: int, seasons) -> tuple[float, float, float, float]:
    """Continuous curve for inexpensive search bounds, without tick rounding."""
    lat = tau * row / EQUATOR_CELLS
    s, c = sin(lat), max(0., cos(lat))
    values = []
    for sd, cd in seasons:
        a, b = _HORIZON + _SLOPE * s * sd, _SLOPE * c * cd
        values.append(_positive_mean(a, b) - _positive_mean(a - 1, b))
    return _annual(values), values[0], values[-1], values[len(values) // 2]


def _ring_profile(ring: SolarRing, seasons, full: float) -> list[int]:
    """Joules/tick at simultaneous sample times for all longitudes in one ring."""
    lat = tau * ring.row / EQUATOR_CELLS
    s, c = sin(lat), cos(lat)
    curves = [(_HORIZON + _SLOPE * s * sd, _SLOPE * c * cd) for sd, cd in seasons]
    angles = [tau * x / ring.cells for x in ring.xs]
    # Sort once per hour. Most panels are fully on or off; only the
    # twilight interval needs a per-panel multiply and truncation.
    out = [0] * (len(curves) * HOURS)
    peak = int(full)
    for hour in range(HOURS):
        phase = tau * hour / HOURS
        samples = sorted(cos(x + phase) for x in angles)
        for j, (a, b) in enumerate(curves):
            if b < 1e-12 or a - b >= 1 or a + b <= 0:
                value = ring.count * int(full * min(1., max(0., a)))
            else:
                lo = bisect_right(samples, -a / b)
                hi = bisect_left(samples, (1 - a) / b, lo)
                value = (ring.count - hi) * peak
                value += sum(int(full * (a + b * u)) for u in samples[lo:hi])
            out[j * HOURS + hour] = value
    return out


def generation(rings, seasons, efficiency: float, cache: dict) -> SolarPower:
    """Integrate over a rotating planet and sample the best and worst moments."""
    full = _JOULES * efficiency / 100
    totals = [0] * (len(seasons) * HOURS)
    for ring in rings:
        profile = cache.get(ring)
        if profile is None:
            profile = _ring_profile(ring, seasons, full)
            # An unrestricted --search-budget can create many distinct
            # partial rows. Bound memory independently of the search size.
            if len(cache) < 512:
                cache[ring] = profile
        totals = [a + b for a, b in zip(totals, profile, strict=True)]
    means = [sum(totals[i:i + HOURS]) / HOURS for i in range(0, len(totals), HOURS)]
    return SolarPower(sum(r.count for r in rings) * int(full) * _KW,
                      _annual(means) * _KW, min(totals) * _KW, max(totals) * _KW)
