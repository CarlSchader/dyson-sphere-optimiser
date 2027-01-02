"""One stage's concrete vanilla spray policy. All rates are steady-state."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction

from .catalog import ITEMS, Recipe, Research
from .feedback import feedback

SPRAY_ITEMS = frozenset({1141, 1142, 1143})
SPRAY_TARGETS = ('inputs', 'outputs', 'both', 'none')
_BASE = (12, 24, 60)          # charges in one ordinary canister
_SPRAYED = (13, 28, 75)       # charges in a canister sprayed at its own tier
_EXTRA = (Fraction(9, 8), Fraction(6, 5), Fraction(5, 4))
_SPEED = (Fraction(5, 4), Fraction(3, 2), Fraction(2))
_POWER = (Fraction(13, 10), Fraction(17, 10), Fraction(5, 2))
_ZERO = Fraction(0)


@dataclass(frozen=True)
class Spray:
    tier: int
    mode: str  # machine effect: 'off', 'extra' or 'speed'; independent of which belts get painted
    delivery: str
    self_spray: bool = False
    target: str = field(default='inputs', kw_only=True)
    # Already at this tier (or better) per input, as a share of the incoming material.
    precoated: tuple[tuple[int, Fraction], ...] = field(default=(), kw_only=True)
    # Normally identical to the paint tier. Low-level mixed-tier plans can inherit another effect.
    effect_tier: int | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if type(self.tier) is not int or self.tier not in (1, 2, 3):
            raise ValueError("Proliferator tier must be 1, 2 or 3")
        if self.mode not in ('off', 'extra', 'speed'):
            raise ValueError("Concrete spray mode must be 'off', 'extra' or 'speed'")
        if self.target not in SPRAY_TARGETS:
            raise ValueError("Spray target must be 'inputs', 'outputs', 'both' or 'none'")
        if self.effect_tier is not None and (type(self.effect_tier) is not int or self.effect_tier not in (1, 2, 3)):
            raise ValueError('effect_tier must be 1, 2 or 3')
        if not isinstance(self.precoated, tuple):
            raise ValueError('precoated must be a tuple of (item ID, coated fraction) pairs')
        if self.precoated:
            credits = {}
            for pair in self.precoated:
                if not isinstance(pair, tuple) or len(pair) != 2:
                    raise ValueError('precoated entries must be (item ID, coated fraction) pairs')
                item, share = pair
                if (type(item) is not int or item not in ITEMS or item in credits
                        or not (type(share) is int or isinstance(share, Fraction)) or not 0 <= share <= 1):
                    raise ValueError('precoated requires unique known IDs and fractions between zero and one')
                credits[item] = Fraction(share)
            object.__setattr__(self, 'precoated', tuple(sorted((i, n) for i, n in credits.items() if n)))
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
        """Net charges for cargo per externally supplied (unsprayed) canister."""
        return self.gross_uses - int(self.self_spray)

    @property
    def yield_factor(self) -> Fraction:
        return _EXTRA[(self.effect_tier or self.tier) - 1] if self.mode == "extra" else Fraction(1)

    @property
    def speed_factor(self) -> Fraction:
        return _SPEED[(self.effect_tier or self.tier) - 1] if self.mode == "speed" else Fraction(1)

    @property
    def power_factor(self) -> Fraction:
        return _POWER[(self.effect_tier or self.tier) - 1] if self.mode != 'off' else Fraction(1)

    def _credit(self, item: int) -> Fraction:
        for i, n in self.precoated:
            if i == item:
                return n
        return _ZERO

    def _retained(self, recipe: Recipe) -> int:
        # Exchanging energy changes the cell's state, not its spray marks.
        if recipe.kind == 'exchanger' and self.mode == 'speed':
            return self.effect_tier or self.tier
        return 0

    def output_tier(self, recipe: Recipe) -> int:
        """Effective exported coating, including any carried through the machine."""
        applied = self.tier if self.target in ('outputs', 'both') else 0
        return max(applied, self._retained(recipe))

    def coats(self, recipe: Recipe, item: int, *, demand: bool | None = None) -> bool:
        """A local coater on the input or output lane (either if direction omitted).

        A recycle ingredient and net product can have the same item ID. Paint
        the return as an ingredient and the overflow as an output, independently.
        """
        if demand is not False and item in recipe.inputs and self.target in ('inputs', 'both'):
            loop = feedback(recipe)
            if (loop and loop.item == item) or self._credit(item) < 1:
                return True
        return (demand is not True and item in recipe.outputs and self.target in ('outputs', 'both')
                and self._retained(recipe) < self.tier)

    def needs_supply(self, recipe: Recipe) -> bool:
        """Inherited machine effects do not need a local spray feed or a self-coater."""
        if self.target in ('outputs', 'both') and recipe.outputs and self._retained(recipe) < self.tier:
            return True
        return self.target in ('inputs', 'both') and any(self.coats(recipe, i, demand=True) for i in recipe.inputs)

    def per_cycle(self, recipe: Recipe) -> Fraction:
        """External cans per actual craft, including coating every bonus output."""
        charges = Fraction(0)
        loop = feedback(recipe)
        if self.target in ('inputs', 'both'):
            charges += sum(n if loop and i == loop.item else n * (1 - self._credit(i))
                           for i, n in recipe.inputs.items())
        if self.target in ('outputs', 'both') and self._retained(recipe) < self.tier:
            charges += sum(recipe.outputs.values()) * self.yield_factor - (loop.returned if loop else 0)
        return charges / self.uses


def validate_spray(recipe: Recipe, spray: Spray, research: Research | None = None) -> None:
    """Reject an ineligible recipe/mode, locked proliferator or delivery hardware."""
    if not isinstance(spray, Spray):
        raise ValueError("Expected a concrete Spray policy")
    if spray.mode == "extra" and not recipe.productive:
        label = 'Energy exchange' if recipe.kind == 'exchanger' else f'Recipe {recipe.id} ({recipe.name})'
        raise ValueError(f'{label} allows speedup only, not extra products')
    if research is None or not spray.needs_supply(recipe):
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
