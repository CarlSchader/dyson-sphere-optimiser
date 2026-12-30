"""Research-limited physical stack heights and directional transport bounds.

Inputs from an ordinary exposed belt are unstacked. Stations can create stacks
only on belts they feed; machines need a pile sorter to stack their outputs.
See docs/research.md for the measurement assumptions on pile-sorter throughput.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # catalog imports Upgrades when constructing the research presets
    from .catalog import Machine
    from .proliferation import Spray


# Pile Sorter Upgrade levels 0..6. Load is the number of cargo picked per
# cycle; unload is maximum stack height on the output belt, not items/second.
_LOAD = (2, 2, 3, 3, 4, 4, 4)
_UNLOAD = (1, 2, 2, 3, 3, 4, 4)
# Conservative single-arm machine -> belt rates, items/min, spans 1,2,3.
# L0 retains the established 800/min divided by span; L1-L5 use published
# saturated measurements rounded down; for the uncertain L4 span-2/3 pair
# use the lower value. At L6 pickup and drop are simultaneous at any span.
_PILE_OUT = (
    (800, 400, Fraction(800, 3)), (1028, 553, 378), (1080, 675, 490),
    (1350, 770, 540), (1309, 545, 545), (1600, 960, 685), (7200, 7200, 7200),
)
STATION_KINDS = frozenset({'ils', 'pls'})

# Published native technology IDs. Removed Mk.III stacking techs 3301–3306
# must not be mapped to pile-sorter upgrades in modern vanilla saves.
UPGRADE_IDS = {
    **{3310 + n: ('pile_sorter', n) for n in range(1, 7)},
    **{3700 + n: ('vertical_construction', n) for n in range(1, 7)},
    **{3800 + n: ('station_stacking', n) for n in range(1, 4)},
}


def validate_research_speed(level: int) -> int:
    if type(level) is not int or level < 0 or level.bit_length() > 256:
        raise ValueError("research_speed must be a non-negative integer within 256 bits")
    return level


def _check_arm(sorter: Machine, reach: int) -> None:
    if sorter.kind != 'sorter' or type(reach) is not int or not 1 <= reach <= 3:
        raise ValueError('Sorter reach must be 1, 2 or 3 and equipment must be a sorter')


@dataclass(frozen=True)
class Upgrades:
    pile_sorter: int = 0
    station_stacking: int = 0
    vertical_construction: int = 0
    research_speed: int | None = None  # None retains the preset's matrix-based estimate.

    def __post_init__(self) -> None:
        if self.research_speed is not None:
            validate_research_speed(self.research_speed)
        for name, last in (('pile_sorter', 6), ('station_stacking', 3), ('vertical_construction', 6)):
            level = getattr(self, name)
            if type(level) is not int or not 0 <= level <= last:
                raise ValueError(f'{name} level must be an integer from 0 to {last}')

    @property
    def pile_load(self) -> int:
        return _LOAD[self.pile_sorter]

    @property
    def pile_unload(self) -> int:
        return _UNLOAD[self.pile_sorter]

    @property
    def station_stack(self) -> int:
        return self.station_stacking + 1

    @property
    def lab_cap(self) -> int:
        return 3 + 2 * self.vertical_construction

    def lane_stack(self, sorter: Machine, station: str, demand: bool) -> int:
        """Height sustainable at the source of this lane; demand means ingredient."""
        if demand and station != 'box':
            return self.station_stack if station in STATION_KINDS else 1
        # A box extractor piles cargo just like a machine unloading arm.
        return self.pile_unload if sorter.id == 2014 else 1

    def belt_rate(self, belt: Machine, sorter: Machine, station: str, demand: bool) -> Fraction:
        """Items/s on a cargo lane including its single depot arm, if any."""
        rate = belt.speed * self.lane_stack(sorter, station, demand)
        if station == 'box':
            # An ingredient is unloaded from its depot. A product is picked
            # up from the belt into its depot. One such arm serves the row.
            rate = min(rate, self.sorter_rate(sorter, 1, station, not demand))
        return rate

    def sorter_rate(self, sorter: Machine, reach: int, station: str, demand: bool) -> Fraction:
        """Items/s for belt -> machine (demand) or machine -> belt (output)."""
        _check_arm(sorter, reach)
        if sorter.id != 2014:
            # A basic arm picks a whole existing belt cargo, but just one item
            # from a machine. No current upgrade multiplies ordinary arm trips.
            return sorter.speed * self.lane_stack(sorter, station, demand) / reach
        if not demand:
            return Fraction(_PILE_OUT[self.pile_sorter][reach - 1], 60)
        if self.pile_sorter == 6:
            return Fraction(120)  # at least one saturated four-high Mk.III belt
        # Pickup from a moving belt isn't the measured factory-offload table.
        # Model conservative cargo trips; account for the incoming *real* pile.
        return sorter.speed * self.lane_stack(sorter, station, True) / reach

    def direct_rate(self, sorter: Machine, reach: int) -> Fraction:
        """Slot -> slot. No external belt or station can boost this hidden link."""
        _check_arm(sorter, reach)
        if sorter.id == 2014 and self.pile_sorter == 6:
            return Fraction(120)
        return sorter.speed / reach

    def spray_stack(self, sorter: Machine, delivery: str) -> int:
        """Canister stack height on the auxiliary feed to a self-coater."""
        if delivery in STATION_KINDS:
            return self.station_stack
        if delivery == 'box':
            return self.pile_unload if sorter.id == 2014 else 1
        return 1  # exposed proliferator belt

    def return_rate(self, sorter: Machine, reach: int, stack: int) -> Fraction:
        """Conservative sorter capacity for the self-spray belt-to-belt return."""
        _check_arm(sorter, reach)
        if type(stack) is not int or not 1 <= stack <= 4:
            raise ValueError('Cargo stack height must be 1 through 4')
        if sorter.id != 2014:
            return sorter.speed * stack / reach
        pickup = self.direct_rate(sorter, reach) * stack
        return min(pickup, self.sorter_rate(sorter, reach, 'none', False))

    def spray_power_extra(self, counts: Mapping[int, int], station: str, spray: Spray | None,
                          *, sorter: Machine | None = None, output_coaters: int = 0,
                          output_sorter: Machine | None = None) -> int:
        """Peak kW above the 90 kW per coater already counted in the bill.

        Count physical output coaters, including parallel belts, not product
        types. Ingredient stacks come from stations; output stacks are created
        by the unloading arms. Only a self-coater sees the canister stack.
        Mixed-tier layouts supply both the box extractor and output sorter.
        """
        n = counts.get(2313, 0)
        if not spray or not n:  # inherited coating without local hardware
            return 0
        cargo_coaters = n - int(spray.self_spray)
        if type(output_coaters) is not int or not 0 <= output_coaters <= cargo_coaters:
            raise ValueError('output coater count conflicts with installed equipment')
        ingredient_height = self.station_stack if station in STATION_KINDS else 1
        if station == 'box' and sorter is not None:
            ingredient_height = self.lane_stack(sorter, station, True)
        extra = (cargo_coaters - output_coaters) * (ingredient_height - 1)
        # Without an explicit tier, infer a homogeneous layout from the bill.
        unload = output_sorter or sorter
        if unload is not None:
            height = self.lane_stack(unload, station, False)
        else:
            height = self.pile_unload if counts.get(2014) else 1
        extra += output_coaters * (height - 1)
        if spray.self_spray:
            if sorter is not None:
                feed_height = self.spray_stack(sorter, spray.delivery)
            elif spray.delivery in STATION_KINDS:
                feed_height = self.station_stack
            else:
                feed_height = self.pile_unload if spray.delivery == 'box' and counts.get(2014) else 1
            extra += feed_height - 1
        return 90 * extra
