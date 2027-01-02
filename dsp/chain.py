"""Exact per-minute material balance for a single product and its suppliers."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter
from itertools import product as combinations

from .catalog import ACCUMULATOR_MJ, ITEMS, MACHINES, PROCESSES, RECIPES, Recipe, Research
from .feedback import Feedback, coupled_cycles, external_inputs, feedback, net_outputs
from .proliferation import SPRAY_ITEMS, SPRAY_TARGETS, Spray, validate_spray


@dataclass(frozen=True)
class Stage:
    recipe: Recipe
    cycles: Fraction  # base input batches/min, not bonus batches
    spray: Spray | None = None

    @property
    def feedback(self) -> Feedback | None:
        return feedback(self.recipe)

    @property
    def inputs(self) -> dict[int, int]:
        """Steady ingredients crossing the module boundary per craft."""
        return external_inputs(self.recipe)

    @property
    def outputs(self) -> dict[int, Fraction]:
        """Exports per craft: after any yield bonus and the internal return split."""
        return net_outputs(self.recipe, self.spray.yield_factor if self.spray else Fraction(1))

    @property
    def gross_inputs(self) -> dict[int, int]:
        return self.recipe.inputs

    @property
    def gross_outputs(self) -> dict[int, Fraction]:
        factor = self.spray.yield_factor if self.spray else Fraction(1)
        return {i: n * factor for i, n in self.recipe.outputs.items()}

    @property
    def spray_rate(self) -> Fraction:
        """External proliferator items/min consumed by this stage, including self-spray."""
        return self.spray.per_cycle(self.recipe) * self.cycles if self.spray else Fraction(0)


@dataclass(frozen=True)
class Plan:
    stages: tuple[Stage, ...]  # suppliers before consumers
    imports: dict[int, Fraction]
    surplus: dict[int, Fraction]  # excess co-products, not the requested export
    recipe_ids: tuple[int, ...] = ()  # includes suppliers idled by co-products in this policy

    @property
    def charging_mw(self) -> Fraction:
        """Energy stored per second, independent of how many chargers share it."""
        return sum((s.cycles * ACCUMULATOR_MJ / 60
                    for s in self.stages if s.recipe.kind == 'exchanger' and 2207 in s.outputs), Fraction(0))

    @property
    def discharge_mw(self) -> Fraction:
        """Gross power available at full scheduled draw, before auxiliary loads."""
        return sum((s.cycles * ACCUMULATOR_MJ / 60
                    for s in self.stages if s.recipe.kind == 'exchanger' and 2206 in s.outputs), Fraction(0))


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
        r for r in PROCESSES.values() if item in r.outputs
    ]
    if not options:
        raise ValueError(f"No supported recipe for {ITEMS[item]}; supply it externally")
    unlocked = [r for r in options if r.unlock_id in research.recipes]
    if not unlocked:
        raise ValueError(f"Recipe for {ITEMS[item]} is locked by research")
    available = [r for r in unlocked if r.kind in kinds]
    if not available:
        raise ValueError(f"No unlocked {unlocked[0].kind} for {ITEMS[item]}")
    for recipe in available:
        if recipe.inputs.keys().isdisjoint(recipe.outputs):
            return recipe
        if override is not None and feedback(recipe):
            if 87 not in research.recipes:
                raise ValueError(f'{recipe.name} feedback requires Splitter research (recipe 87)')
            return recipe
    raise ValueError(f'Recipe {available[0].id} ({available[0].name}) needs an explicitly selected, '
                     'supported positive-net feedback cycle')


def _select(
    product: int, depth: int | None, imports: frozenset[int],
    overrides: Mapping[int, int], research: Research,
) -> tuple[dict[int, Recipe], set[int]]:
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
        queue.extend((i, level + 1) for i in external_inputs(recipe))

    for i in overrides.keys() - selected.keys():
        raise ValueError(f"Recipe override for {ITEMS[i]} is not used at this depth")
    return selected, seen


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
    physical = {}
    for recipe in unique.values():
        suppliers = [rid for i in external_inputs(recipe) for rid in producers[i]]
        physical[recipe.id] = suppliers
        # In reverse order, other suppliers of a shared output come first;
        # the designated recipe then covers only its remaining demand.
        primary = [selected[i].id for i in recipe.outputs if i in selected and selected[i] != recipe]
        graph.add(recipe.id, *suppliers, *primary)
    try:
        return tuple(graph.static_order())
    except CycleError as exc:
        if any(feedback(r) for r in unique.values()):
            # Coupled co-product *pricing* is allowed. Physical circulation
            # across multiple modules needs a different startup design.
            try:
                return tuple(TopologicalSorter(physical).static_order())
            except CycleError as physical_cycle:
                raise ValueError(f'Recipe dependency cycle across modules: {physical_cycle.args[1]}; '
                                 'change recipes or import an external feed') from None
        raise ValueError(f"Recipe dependency cycle: {exc.args[1]}; change recipes or imports") from None


def _depth(inputs: str | int) -> int | None:
    if inputs == "direct":
        return 1
    if inputs == "raw":
        return None
    if type(inputs) is int and inputs > 0:
        return inputs
    raise ValueError("inputs must be 'direct', 'raw', or a positive integer depth")


def _validate_graph_args(product, research, imports, optional_imports, recipes):
    if not isinstance(research, Research):
        raise ValueError("Expected a Research profile")
    if recipes is not None and not isinstance(recipes, Mapping):
        raise ValueError("recipes must map product IDs to recipe IDs")
    overrides = recipes or {}
    try:
        imports, optional_imports = frozenset(imports), frozenset(optional_imports)
    except TypeError:
        raise ValueError("imports must contain item IDs") from None
    for item in (product, *imports, *optional_imports, *overrides):
        if type(item) is not int or item not in ITEMS:
            raise ValueError(f"Unknown item ID: {item!r}")
    # One may cap the EXTERNAL spray stream on a proliferator factory. This
    # never replaces the requested output with an import: the root is made.
    if product in imports or (product in optional_imports and product not in SPRAY_ITEMS):
        raise ValueError("Cannot import the requested product")
    optional_imports -= {product}
    for item, rid in overrides.items():
        if type(rid) is not int or rid not in RECIPES or item not in RECIPES[rid].outputs:
            raise ValueError(f"Invalid recipe {rid!r} for {ITEMS[item]}")

    return imports, optional_imports, overrides


def _balance(product, rate, selected, order, policies):
    """Size material batches with known machine effects, excluding service consumables."""
    if any(feedback(PROCESSES[rid]) for rid in order):
        cycles, need = coupled_cycles(product, rate, selected, order, policies)
        return tuple(Stage(PROCESSES[r], cycles[r], policies.get(r)) for r in order if cycles[r]), need
    stages = []
    need = defaultdict(Fraction, {product: Fraction(rate)})
    for rid in reversed(order):
        recipe = PROCESSES[rid]
        spray = policies.get(rid)
        # Co-products share the same cycles. Take the largest shortfall, not
        # the sum, and credit every output, including incidental by-products.
        cycles = max(need[i] / n for i, n in recipe.outputs.items() if selected.get(i) == recipe)
        if cycles <= 0:
            continue
        if spray:
            cycles /= spray.yield_factor
        stage = Stage(recipe, cycles, spray)
        stages.append(stage)
        for i, n in recipe.inputs.items():
            need[i] += n * cycles
        for i, n in stage.outputs.items():
            need[i] -= n * cycles
    return tuple(reversed(stages)), need


def _effect(recipe, intent, inputs, sample):
    """Vanilla machines consume coated ingredients, not their own painted outputs."""
    # The returning branch is taken *before* any output coater. Its fresh
    # unpainted discharge prevents an inherited whole-machine effect.
    tier = 0 if feedback(recipe) else min(inputs[i] for i in recipe.inputs)
    native = 'extra' if recipe.productive else 'speed'
    if intent is None:
        return Spray(tier, native, sample.delivery, target='none') if tier else None
    if intent.target in ('inputs', 'both'):
        tier = max(tier, intent.tier)
    mode = (native if intent.mode == 'off' else intent.mode) if tier else 'off'
    return replace(intent, mode=mode, effect_tier=tier if tier and tier != intent.tier else None)


def _painted_plan(product, rate, selected, order, policies, research):
    """Resolve output coatings, including shared, surplus and idled co-product sources.

    Each input pool has a weakest tier among sources *actually in use*. Usually
    this is known from its sole supplier. Only genuinely ambiguous pools (in
    vanilla, co-products and possible external top-ups) need to be tried. Solve
    the ordinary backward balance, then verify the assumed weakest tiers with
    actual positive flows. This handles yield changes that idle another source
    without inferring a coating from an idle or merely possible producer.
    """
    sources = defaultdict(set)
    for rid in order:
        intent = policies.get(rid)
        paint = intent.tier if intent and intent.target in ('outputs', 'both') else 0
        if paint:
            # Requested paint must be available, even if co-products idle this
            # supplier. Check its *machine* mode later, only when it can apply.
            validate_spray(PROCESSES[rid], replace(intent, mode='off'), research)
        if PROCESSES[rid].kind == 'exchanger':
            # Charging retains marks instead of consuming them. Empty cells
            # have one possible producer (76), never a mixed co-product pool.
            inherited = max(sources[2206], default=0)
            applied = intent.tier if intent and intent.target in ('inputs', 'both') else 0
            paint = max(paint, inherited, applied)
        for item in PROCESSES[rid].outputs:
            sources[item].add(paint)
    items = sorted({item for rid in order for item in external_inputs(PROCESSES[rid])})
    certain = {}
    uncertain = {}
    for item in items:
        levels = sources[item]
        if item not in selected:
            levels.add(0)  # any material shortfall is supplied uncoated
        if len(levels) == 1:
            certain[item], = levels
        else:
            uncertain[item] = sorted(levels, reverse=True)
    sample = next(iter(policies.values()))
    failure = None
    for trial in combinations(*uncertain.values()):
        levels = certain | dict(zip(uncertain, trial))
        effects = {rid: _effect(PROCESSES[rid], policies.get(rid), levels, sample) for rid in order}
        stages, need = _balance(product, rate, selected, order, effects)
        stock = defaultdict(lambda: defaultdict(Fraction))
        for item, amount in need.items():
            if amount > 0:
                stock[item][0] += amount
        for stage in stages:
            for item, n in stage.outputs.items():
                tier = stage.spray.output_tier(stage.recipe) if stage.spray else 0
                stock[item][tier] += n * stage.cycles
        used = {i for stage in stages for i in stage.inputs}
        if any(min(stock[i]) != levels[i] for i in used):
            continue
        resolved = []
        try:
            for stage in stages:
                spray = stage.spray
                if spray:
                    # Stations pool matching item IDs. Allocate each coating tier
                    # proportionally to consumers; do not claim the same credit twice.
                    credited = []
                    for i in stage.inputs:
                        amount = sum(n for tier, n in stock[i].items() if tier >= spray.tier)
                        if amount:
                            credited.append((i, amount / sum(stock[i].values())))
                    spray = replace(spray, precoated=tuple(credited))
                    validate_spray(stage.recipe, spray, research)
                    stage = replace(stage, spray=spray)
                resolved.append(stage)
        except ValueError as exc:
            failure = exc
            continue
        return tuple(resolved), need
    if failure:
        raise failure
    raise ValueError('No consistent fully coated input balance; choose a different recipe or external source')


def plan(
    product: int,
    rate: Fraction,
    research: Research,
    *,
    inputs: str | int = "direct",
    imports: frozenset[int] = frozenset(),
    optional_imports: frozenset[int] = frozenset(),
    recipes: dict[int, int] | None = None,
    sprays: Mapping[int, Spray] | None = None,
    spray_target: str | None = None,
) -> Plan:
    """Expand one, N, or all production levels, netting all internal transfers.

    Once an item is in scope, its stage supplies *all* internal consumers.
    Explicit imports stop expansion everywhere. Optional imports do the same if
    used, without requiring each candidate graph to consume them (supply caps).
    Spray is delivered externally, even if the same item is also manufactured.
    spray_target sets the painted sides of every selected recipe. If omitted,
    each Spray's target applies (inputs by default for direct, low-level use).
    Already-coated outputs can give downstream machines their native effect.
    """
    if not (type(rate) is int or isinstance(rate, Fraction)) or rate <= 0:
        raise ValueError("Production rate must be a positive integer or Fraction")
    imports, optional_imports, overrides = _validate_graph_args(
        product, research, imports, optional_imports, recipes,
    )
    selected, seen = _select(product, _depth(inputs), imports | optional_imports, overrides, research)
    order = _order(selected)
    if sprays is not None and not isinstance(sprays, Mapping):
        raise ValueError("sprays must map recipe IDs to Spray policies")
    if spray_target is not None and spray_target not in (*SPRAY_TARGETS, 'auto'):
        raise ValueError('Unknown spray target')
    policies = {}
    for rid, spray in (sprays or {}).items():
        if type(rid) is not int or rid not in order:
            raise ValueError(f"Recipe {rid!r} is not in this production graph")
        if not isinstance(spray, Spray):
            raise ValueError('Expected a concrete Spray policy')
        target = 'inputs' if spray_target == 'auto' else spray_target or spray.target
        if target != 'none':
            policies[rid] = replace(spray, target=target, precoated=(), effect_tier=None)

    if any(s.target in ('outputs', 'both') or PROCESSES[rid].kind == 'exchanger'
           for rid, s in policies.items()):
        stages, need = _painted_plan(product, rate, selected, order, policies, research)
    else:
        for rid, spray in policies.items():
            if spray.mode == 'off':  # locally coating all inputs triggers the native mode
                spray = policies[rid] = replace(spray, mode='extra' if PROCESSES[rid].productive else 'speed')
            validate_spray(PROCESSES[rid], spray, research)
        stages, need = _balance(product, rate, selected, order, policies)

    spray_imports = defaultdict(Fraction)
    for stage in stages:
        if stage.spray and (cans := stage.spray_rate):
            spray_imports[stage.spray.item] += cans
    for i in imports - seen - spray_imports.keys():
        raise ValueError(f"{ITEMS[i]} is not an input at this depth")
    external = {i: amount for i, amount in need.items() if amount > 0}
    for i, amount in spray_imports.items():
        external[i] = external.get(i, 0) + amount
    return Plan(
        stages,
        external,
        {i: -amount for i, amount in need.items() if amount < 0},
        order,
    )
