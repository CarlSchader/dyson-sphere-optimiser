"""Exact per-minute material balance for a single product and its suppliers."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter

from .catalog import ITEMS, MACHINES, RECIPES, Recipe, Research


@dataclass(frozen=True)
class Stage:
    recipe: Recipe
    cycles: Fraction


@dataclass(frozen=True)
class Plan:
    stages: tuple[Stage, ...]  # suppliers before consumers
    imports: dict[int, Fraction]
    surplus: dict[int, Fraction]  # excess co-products, not the requested export


# Positive list: a missing, unsupported or locked recipe is NOT a raw resource.
# Silicon ore is normally mined; choosing recipe 34 explicitly smelts it from stone.
RAW = frozenset({
    1000, 1001, 1002, 1003, 1004, 1005, 1006, 1007,
    1011, 1012, 1013, 1014, 1015, 1016, 1030, 1031,
    1208,  # critical photons from ray receivers
    5201, 5202, 5203, 5204, 5205, 5206,  # Dark Fog drops
})


def _choose(item: int, override: int | None, research: Research, kinds: set[str]) -> Recipe:
    # Native recipe order puts standard recipes before rare-resource alternatives.
    options = [RECIPES[override]] if override is not None else [
        r for r in RECIPES.values() if item in r.outputs
    ]
    if not options:
        raise ValueError(f"No supported recipe for {ITEMS[item]}; supply it externally")
    unlocked = [r for r in options if r.id in research.recipes]
    if not unlocked:
        raise ValueError(f"Recipe for {ITEMS[item]} is locked by research")
    available = [r for r in unlocked if r.kind in kinds]
    if not available:
        raise ValueError(f"No unlocked {unlocked[0].kind} for {ITEMS[item]}")
    for recipe in available:
        if recipe.inputs.keys().isdisjoint(recipe.outputs):
            return recipe
    # X-ray cracking and reformed refinement need a seeded recirculation loop.
    # In particular, never count gross hydrogen or refined oil as net output.
    raise ValueError(f"Recipe {available[0].id} ({available[0].name}) requires a feedback cycle")


def _select(
    product: int, depth: int | None, imports: frozenset[int],
    overrides: Mapping[int, int], research: Research,
) -> dict[int, Recipe]:
    """Choose one primary supplier per item at its shortest distance from the target."""
    kinds = {MACHINES[i].kind for i in research.machines}
    # Hydrogen is the common secondary output of all split recipes. Choosing a
    # specific source for it should also use that source for its paired product
    # (e.g. fire ice for graphene), unless explicitly overridden.
    paired = {}
    if 1120 in overrides:
        hydrogen_source = RECIPES[overrides[1120]]
        paired = dict.fromkeys(hydrogen_source.outputs, hydrogen_source.id)
    selected = {}
    seen = set()
    queue = deque([(product, 0)])
    while queue:
        item, level = queue.popleft()
        if item in seen:
            continue
        seen.add(item)
        if item in imports or level == depth:
            continue
        if item != product and item in RAW and item not in overrides:
            continue
        recipe = _choose(item, overrides.get(item, paired.get(item)), research, kinds)
        selected[item] = recipe
        queue.extend((i, level + 1) for i in recipe.inputs)

    for i in overrides.keys() - selected.keys():
        raise ValueError(f"Recipe override for {ITEMS[i]} is not used at this depth")
    for i in imports - seen:
        raise ValueError(f"{ITEMS[i]} is not an input at this depth")
    return selected


def _order(selected: dict[int, Recipe]) -> tuple[int, ...]:
    """Order by physical dependencies, with co-product credits before new production.

    We calculate demand backwards. For example, spend hydrogen from antimatter
    production before sizing a refinery to meet the remaining hydrogen shortfall.
    """
    producers = defaultdict(list)
    unique = {r.id: r for r in selected.values()}
    for recipe in unique.values():
        for item in recipe.outputs:
            producers[item].append(recipe.id)

    graph = TopologicalSorter()
    for recipe in unique.values():
        suppliers = [rid for i in recipe.inputs for rid in producers[i]]
        # In reverse order, other suppliers of a shared output come first;
        # the designated recipe then covers only its remaining demand.
        primary = [selected[i].id for i in recipe.outputs if i in selected and selected[i] != recipe]
        graph.add(recipe.id, *suppliers, *primary)
    try:
        return tuple(graph.static_order())
    except CycleError as exc:
        raise ValueError(f"Recipe dependency cycle: {exc.args[1]}; change recipes or imports") from None


def plan(
    product: int,
    rate: Fraction,
    research: Research,
    *,
    inputs: str | int = "direct",
    imports: frozenset[int] = frozenset(),
    recipes: dict[int, int] | None = None,
) -> Plan:
    """Expand one, N, or all production levels, netting all internal transfers.

    A depth is a limit on which items are manufactured, not on individual paths:
    once an item is in scope, its supplier serves *all* internal demand. Explicit
    imports stop expansion at an item regardless of its position in the graph.
    """
    if inputs == "direct":
        depth = 1
    elif inputs == "raw":
        depth = None
    elif type(inputs) is int and inputs > 0:
        depth = inputs
    else:
        raise ValueError("inputs must be 'direct', 'raw', or a positive integer depth")
    if not (type(rate) is int or isinstance(rate, Fraction)) or rate <= 0:
        raise ValueError("Production rate must be a positive integer or Fraction")
    if not isinstance(research, Research):
        raise ValueError("Expected a Research profile")
    if recipes is not None and not isinstance(recipes, Mapping):
        raise ValueError("recipes must map product IDs to recipe IDs")
    overrides = recipes or {}
    try:
        imports = frozenset(imports)
    except TypeError:
        raise ValueError("imports must contain item IDs") from None
    for item in (product, *imports, *overrides):
        if type(item) is not int or item not in ITEMS:
            raise ValueError(f"Unknown item ID: {item!r}")
    if product in imports:
        raise ValueError("Cannot import the requested product")
    for item, rid in overrides.items():
        if type(rid) is not int or rid not in RECIPES or item not in RECIPES[rid].outputs:
            raise ValueError(f"Invalid recipe {rid!r} for {ITEMS[item]}")

    selected = _select(product, depth, imports, overrides, research)
    stages = []
    need = defaultdict(Fraction, {product: Fraction(rate)})
    for rid in reversed(_order(selected)):
        recipe = RECIPES[rid]
        # Co-products share the same cycles. Take the largest shortfall, not
        # the sum, and credit every output, including incidental by-products.
        cycles = max(need[i] / n for i, n in recipe.outputs.items() if selected.get(i) == recipe)
        if cycles <= 0:
            continue
        stages.append(Stage(recipe, cycles))
        for i, n in recipe.inputs.items():
            need[i] += n * cycles
        for i, n in recipe.outputs.items():
            need[i] -= n * cycles

    return Plan(
        tuple(reversed(stages)),
        {i: amount for i, amount in need.items() if amount > 0},
        {i: -amount for i, amount in need.items() if amount < 0},
    )
