"""Standalone photovoltaic installations, not the Solar Panel crafting recipe."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite

from . import planet
from .catalog import Machine, Research
from .optimizer import DEFAULT_RESEARCH, Rate, resolve_research
from .search import DEFAULT_SEARCH_BUDGET
from .solar_layout import SolarRing, solve
from .solar_power import HOURS, SEASONS, SolarPower

PANEL = Machine(2205, 55, 'solar', Fraction(1), 0)  # generator, not a factory load
OBJECTIVES = ('footprint', 'power', 'continuous', 'density')


@dataclass(frozen=True)
class Solar:
    """One connected, single-paste solar field on a standard terrestrial planet."""

    research: Research
    optimize: str
    dense: bool
    polar: bool
    south: int  # requested signed row interval, inclusive
    north: int
    rings: tuple[SolarRing, ...]
    power: SolarPower
    area_m2: float
    efficiency: float  # displayed solar energy ratio in percent
    axial_tilt: float  # degrees
    day_length: float | None  # seconds in a solar day
    limit: int | None
    candidates: int
    profiles: int

    @property
    def panels(self) -> int:
        return sum(r.count for r in self.rings)

    @property
    def buildings(self) -> int:
        return self.panels

    @property
    def counts(self) -> Counter[int]:
        return Counter({PANEL.id: self.panels})

    @property
    def density_kw_m2(self) -> float:
        return self.power.average_kw / self.area_m2

    @property
    def daily_energy_mj(self) -> float | None:
        if self.day_length is not None:
            return self.power.average_kw * self.day_length / 1000
        return None

    @property
    def cursor_row(self) -> int:
        lo, hi = self.rings[0].row, self.rings[-1].row
        if self.polar:
            return -planet.POLE_ROW if self.north <= 0 else planet.POLE_ROW
        if lo == -planet.POLE_ROW and hi < 0:
            return lo
        if hi == planet.POLE_ROW and lo > 0:
            return hi
        # Single-area pastes use the default SW anchor regardless of the
        # saved cursor offset. Multi-area snapping uses the target area.
        if len(planet.solar_areas(lo, hi)) == 1:
            return lo
        return max(lo, min(0, hi))

    @property
    def areas(self) -> tuple[planet.PolarBand, ...]:
        lo, hi = self.rings[0].row, self.rings[-1].row
        # Include the pole anchor even for an annular high-output winner.
        # A second area at the 8→4 tropic gives DSP an unambiguous snap
        # point when the whole array fits inside the last five rows.
        if self.cursor_row == planet.POLE_ROW:
            lo, hi = min(lo, planet.MAX_ROW), planet.POLE_ROW
        elif self.cursor_row == -planet.POLE_ROW:
            lo, hi = -planet.POLE_ROW, max(hi, -planet.MAX_ROW)
        return planet.solar_areas(lo, hi)

    @property
    def blueprint(self) -> str:
        return self.combined_blueprint()

    def combined_blueprint(self) -> str:
        from .codec import encode_solar

        return encode_solar(self)


def _number(value, name, *, percent=False):
    if isinstance(value, str):
        value = value.strip()
        if percent:
            value = value.removesuffix('%')
        if len(value) > 80:
            raise ValueError(f'invalid {name}')
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f'invalid {name}') from None
    if isinstance(value, bool) or not isfinite(num):
        raise ValueError(f'invalid {name}')
    return num


def _region(polar, hemisphere, polar_edge, latitude, latitude_band):
    if sum((polar, latitude is not None, latitude_band is not None)) > 1:
        raise ValueError('choose only one of --polar, --latitude or --latitude-band')
    if polar:
        if hemisphere not in (None, 'north', 'south'):
            raise ValueError('hemisphere must be north or south')
        edge = planet.POLAR_BANDS[0].first_row
        if polar_edge is not None:
            angle = planet.latitude_angle(polar_edge)
            if not 0 <= angle <= 90:
                raise ValueError('--polar-edge must be a latitude from 0 to 90; choose the side with --hemisphere')
            edge = planet.solar_interval(angle, 90)[0]
        return (-planet.POLE_ROW, -edge) if hemisphere == 'south' else (edge, planet.POLE_ROW)
    if hemisphere is not None or polar_edge is not None:
        raise ValueError('--hemisphere and --polar-edge require --polar with --solar')
    if latitude_band is not None:
        if not isinstance(latitude_band, (tuple, list)) or len(latitude_band) != 2:
            raise ValueError('latitude_band requires a south and a north latitude')
        return planet.solar_interval(*latitude_band)
    row = planet.solar_row(0 if latitude is None else latitude)
    return row, row


def generate_solar(panels: int | None = None, *, polar: bool = False, hemisphere: str | None = None,
                   polar_edge: Rate | None = None, latitude: Rate | None = None,
                   latitude_band: tuple[Rate, Rate] | None = None, optimize: str = 'footprint', dense: bool = False,
                   budget: int | None = None, research: str | Research = DEFAULT_RESEARCH,
                   mass_construction: int | None = None, solar_efficiency: Rate = 100,
                   axial_tilt: Rate = 0, day_length: Rate | None = None,
                   search_budget: int = DEFAULT_SEARCH_BUDGET) -> Solar:
    """Plan a polar cap, a signed latitude band, or one ring (equator by default).

    `panels` is an exact count; `budget` and Mass Construction are ceilings.
    Solar efficiency is the planet's percentage, axial tilt is in degrees,
    and optional solar day length in seconds is used for the energy report.
    """
    if type(polar) is not bool or type(dense) is not bool:
        raise ValueError('polar and dense must be booleans')
    if optimize == 'throughput':
        optimize = 'power'
    if optimize not in OBJECTIVES:
        raise ValueError('solar objective must be footprint, power, continuous or density')
    for name, value in (('panels', panels), ('budget', budget)):
        if value is not None and (type(value) is not int or value < 1 or value.bit_length() > 256):
            raise ValueError(f'{name} must be a positive integer of at most 256 bits')
    if type(search_budget) is not int or search_budget < 1:
        raise ValueError('search budget must be a positive integer')
    tech = resolve_research(research, mass_construction=mass_construction)
    if tech.limit == 0:
        raise ValueError('Blueprints are locked: research Mass Construction I')
    if 67 not in tech.recipes:
        raise ValueError('Solar Panel is locked: research Solar Collection (1501)')
    limit = min((n for n in (budget, tech.limit) if n is not None), default=None)
    if panels and limit and panels > limit:
        raise ValueError(f'{panels} panels exceed the building budget or Mass Construction limit of {limit}')
    south, north = _region(polar, hemisphere, polar_edge, latitude, latitude_band)
    ratio = _number(solar_efficiency, 'solar efficiency', percent=True)
    tilt = _number(axial_tilt, 'axial tilt')
    seconds = _number(day_length, 'day length') if day_length is not None else None
    if not 0 < ratio <= 10000:
        raise ValueError('solar efficiency must be a positive percentage up to 10000')
    if abs(tilt) > 180:
        raise ValueError('axial tilt must be between -180 and 180 degrees')
    if seconds is not None and not 0 < seconds <= 1e12:
        raise ValueError('day length must be a positive number of seconds up to 1e12')
    rings, power, area, candidates, profiles = solve(south, north, polar, dense, optimize, panels, limit,
                                                     ratio, tilt, search_budget)
    return Solar(tech, optimize, dense, polar, south, north, rings, power, area, ratio, tilt, seconds,
                 limit, candidates, profiles)


def _latitude(row):
    return f'{float(row * planet.DEGREES_PER_ROW):g}°'


def report(site: Solar) -> str:
    """Describe potential generation, never a promise of dispatched energy."""
    power = site.power
    rings = site.rings
    cap = f' (limit {site.limit})' if site.limit is not None else ''
    target = site.cursor_row
    if abs(target) == planet.POLE_ROW:
        pole = 'North' if target > 0 else 'South'
        paste = f'Click directly on the {pole} Pole.'
    else:
        anchor = 'southwest anchor' if len(site.areas) == 1 else 'cursor'
        paste = f'Place the {anchor} at {_latitude(target)} (row {target:+d}) on a major meridian, east–west.'
    scope = _latitude(rings[0].row)
    if len(rings) > 1:
        scope += ' to ' + _latitude(rings[-1].row)
    closed = sum(r.closed for r in rings)
    lines = [
        f'Solar farm: {site.panels} Solar Panel{"s" if site.panels != 1 else ""}{cap} | {site.optimize} | '
        f'{"dense" if site.dense else "grid"} | {scope}',
        f'One connected network. Latitude rows: {len(rings)}; complete rings: {closed}; '
        f'native areas: {len(site.areas)}.',
        f'Solar efficiency: {site.efficiency:g}%; axial tilt: {site.axial_tilt:g}°; '
        f'full-sun capacity: {power.nameplate_kw / 1000:.3f} MW.',
        f'Estimated generation: {power.average_kw / 1000:.4f} MW average, '
        f'{power.minimum_kw / 1000:.4f} MW minimum, {power.maximum_kw / 1000:.4f} MW peak.',
        f'Surface envelope: {site.area_m2:,.1f} m²; mean density: {site.density_kw_m2:.2f} kW/m².',
    ]
    if site.daily_energy_mj is not None:
        lines.append(f'Average energy per {site.day_length:g} s solar day: {site.daily_energy_mj:,.2f} MJ.')
    if power.minimum_kw == 0:
        lines.append('The whole field can go dark. Provide storage or another power source.')
    lines.append(f'Bounded ring search: {site.candidates} layouts screened, {site.profiles} profiled. '
                 f'Estimates sample {HOURS} times per solar day and {SEASONS} orbital phases on a rotating planet; '
                 'not a guaranteed power floor.')
    if len(rings) <= 32:
        lines.append('Panels by signed grid row: ' + ', '.join(f'{r.row:+d}: {r.count}' for r in rings) + '.')
    lines.append(f'Paste once on clear, level land. {paste}')
    lines.append('Connect the field to your grid with a Tesla Tower. Panels link to one another but do not '
                 'supply nearby consumers directly.')
    return '\n'.join(lines)
