"""One stage's concrete vanilla spray policy. All rates are steady-state."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .catalog import ITEMS, Recipe, Research

SPRAY_ITEMS = frozenset({1141, 1142, 1143})
_BASE = (12, 24, 60)          # charges in one ordinary canister
_SPRAYED = (13, 28, 75)       # charges in a canister sprayed at its own tier
_EXTRA = (Fraction(9, 8), Fraction(6, 5), Fraction(5, 4))
_SPEED = (Fraction(5, 4), Fraction(3, 2), Fraction(2))
_POWER = (Fraction(13, 10), Fraction(17, 10), Fraction(5, 2))


@dataclass(frozen=True)
class Spray:
    tier: int
    mode: str  # 'extra' or 'speed'; auto is an optimizer policy, not a machine mode
    delivery: str
    self_spray: bool = False

    def __post_init__(self) -> None:
        if type(self.tier) is not int or self.tier not in (1, 2, 3):
            raise ValueError("Proliferator tier must be 1, 2 or 3")
        if self.mode not in ("extra", "speed"):
            raise ValueError("Concrete spray mode must be 'extra' or 'speed'")
        if self.delivery not in ("ils", "pls", "box", "belt"):
            raise ValueError("Spray delivery must be 'ils', 'pls', 'box' or 'belt'")
        if type(self.self_spray) is not bool:
            raise ValueError("self_spray must be a boolean")

    @property
    def item(self) -> int:
        return 1140 + self.tier

    @property
    def base_uses(self) -> int:
        return _BASE[self.tier - 1]

    @property
    def gross_uses(self) -> int:
        return _SPRAYED[self.tier - 1] if self.self_spray else self.base_uses

    @property
    def uses(self) -> int:
        """Net charges for ingredients per externally supplied (unsprayed) unit."""
        return self.gross_uses - int(self.self_spray)

    @property
    def yield_factor(self) -> Fraction:
        return _EXTRA[self.tier - 1] if self.mode == "extra" else Fraction(1)

    @property
    def speed_factor(self) -> Fraction:
        return _SPEED[self.tier - 1] if self.mode == "speed" else Fraction(1)

    @property
    def power_factor(self) -> Fraction:
        return _POWER[self.tier - 1]

    def per_cycle(self, recipe: Recipe) -> Fraction:
        """External proliferator *items* per cycle, not individual sprays."""
        return Fraction(sum(recipe.inputs.values()), self.uses)


def validate_spray(recipe: Recipe, spray: Spray, research: Research | None = None) -> None:
    """Reject an ineligible recipe/mode, locked proliferator or delivery hardware."""
    if not isinstance(spray, Spray):
        raise ValueError("Expected a concrete Spray policy")
    if spray.mode == "extra" and not recipe.productive:
        raise ValueError(f"Recipe {recipe.id} ({recipe.name}) allows speedup only, not extra products")
    if research is None:
        return
    if 105 + spray.tier not in research.recipes:
        raise ValueError(f"{ITEMS[spray.item]} is locked by research")
    if 109 not in research.recipes:
        raise ValueError("Spray Coater is locked by research")
    if spray.delivery == "box" and not {86, 122} <= research.recipes:
        raise ValueError("Box spray delivery requires Depot Mk.I and Logistics Distributor research")
    if spray.delivery in ("ils", "pls"):
        station = 2104 if spray.delivery == "ils" else 2103
        if station not in research.machines:
            raise ValueError(f"Spray delivery requires unlocked {ITEMS[station]}")
