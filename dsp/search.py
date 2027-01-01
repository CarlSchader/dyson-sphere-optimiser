"""Deterministic, bounded exploration of production graphs and stage modes."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import chain, product

from .catalog import ITEMS, PROCESSES, Research
from .chain import Plan, plan
from .feedback import external_inputs, feedback
from .proliferation import SPRAY_TARGETS, Spray, validate_spray

SEARCH_METHODS = ("joint", "rows")
DEFAULT_SEARCH = SEARCH_METHODS[0]
DEFAULT_SPRAY_MODE = "prefer-extra"
SPRAY_MODES = (DEFAULT_SPRAY_MODE, "auto", "extra", "speed")
TARGETS = (*SPRAY_TARGETS, "auto")
DELIVERIES = ("auto", "ils", "pls", "box", "belt")
DEFAULT_SEARCH_BUDGET = 64


@dataclass
class SearchInfo:
    """Counts are for this request only. Exhausting policies isn't a geometry proof."""

    method: str
    budget: int
    evaluated: int = 0
    feasible: int = 0
    graphs: int = 0
    truncated: bool = False
    rows: int = 0
    spatial: int = 0
    shared: int = 0
    arrays: int = 0
    refineries: int = 0
    routed: int = 0
    first_failure: str = ""
    unobserved_caps: tuple[int, ...] = ()
    selected_modes: dict[int, Spray] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        if self.method not in SEARCH_METHODS:
            raise ValueError("search must be 'rows' or 'joint'")
        if type(self.budget) is not int or self.budget < 1:
            raise ValueError("search budget must be a positive integer")

    def reject(self, exception: ValueError) -> None:
        if not self.first_failure:
            self.first_failure = str(exception)


@dataclass(frozen=True)
class SprayPolicy:
    tier: int
    mode: str
    delivery: str
    recipes: frozenset[int]
    self_spray: bool
    target: str = "both"

    @property
    def physical_target(self) -> str:
        # Legacy target=auto lets the optimizer skip individual input coatings.
        return "inputs" if self.target == "auto" else self.target

    @classmethod
    def resolve(cls, tier, mode, delivery, recipes, self_spray, station, target="both") -> SprayPolicy:
        if type(tier) is not int or tier not in (0, 1, 2, 3):
            raise ValueError("proliferator tier must be 0 (off), 1, 2 or 3")
        if mode not in SPRAY_MODES or delivery not in DELIVERIES:
            raise ValueError("invalid spray mode or delivery")
        if target not in TARGETS:
            raise ValueError(f"invalid spray target: {target!r}")
        if type(self_spray) is not bool:
            raise ValueError("self_spray must be a boolean")
        if type(recipes) is int:
            recipes = (recipes,)
        if not isinstance(recipes, Iterable):
            raise ValueError("spray_recipes must contain recipe IDs")
        scope = set()
        for rid in recipes:
            if type(rid) is not int or rid not in PROCESSES:
                raise ValueError(f"unknown spray recipe ID: {rid!r}")
            scope.add(rid)
        if not tier and (scope or self_spray or mode not in (DEFAULT_SPRAY_MODE, "auto")
                         or delivery != "auto" or target not in ("both", "none")):
            raise ValueError("spray options require a proliferator tier")
        if delivery == "auto":
            delivery = station if station != "none" else "belt"
        if not tier or target == "none":
            return cls(0, "auto", delivery, frozenset(), False, "none")
        return cls(tier, mode, delivery, frozenset(scope), self_spray, target)

    def choices(self, ids: tuple[int, ...], research: Research,
                info: SearchInfo) -> Iterator[dict[int, Spray]]:
        if not self.tier:
            yield {}
            return
        missing = self.recipes.difference(ids)
        if missing:
            raise ValueError(f"spray recipe {min(missing)} is not in this production graph")
        scope = [i for i in reversed(ids) if not self.recipes or i in self.recipes]
        modes = {m: Spray(self.tier, m, self.delivery, self.self_spray, target=self.physical_target)
                 for m in ("extra", "speed", "off")}
        # Even automatic mode cannot silently ignore locked research or hardware.
        validate_spray(PROCESSES[scope[0]], modes["speed"], research)
        painted = {item for i in scope for item in PROCESSES[i].outputs}
        domains = []
        for rid in scope:
            recipe = PROCESSES[rid]
            if self.target == "outputs" and (feedback(recipe) or not recipe.inputs.keys() <= painted):
                # A priority return branches before any export coater and comes
                # back unpainted. Like any uncoated ingredient, that rules out
                # a whole-machine bonus, so don't spend evaluations
                # comparing ineffective modes. Pooled co-products are resolved
                # separately in plan(), where the exact source amounts are known.
                domains.append(("off",))
            elif self.mode in ("extra", "speed"):
                domains.append((self.mode,))
            else:
                eligible = ("extra", "speed") if recipe.productive else ("speed",)
                if self.mode == "prefer-extra":
                    eligible = eligible[:1]
                domains.append((None, *eligible) if self.target == "auto" else eligible)

        # Seed large searches with extremes and mixed policies. Only an
        # optional target has an unpainted baseline, never a required target.
        outputs = {item for i in ids for item in PROCESSES[i].outputs}
        baseline = tuple(d[0] for d in domains)
        preferred = tuple("extra" if "extra" in d else d[-1] for d in domains)
        fastest = tuple(d[-1] for d in domains)
        seeds = [baseline, preferred, fastest]
        for upstream in (fastest, baseline):
            seeds.append(tuple(p if outputs.intersection(external_inputs(PROCESSES[i])) else u
                               for i, p, u in zip(scope, preferred, upstream)))

        def neighbors():
            # Carry only the incumbent's effect, never its source credits or
            # equipment. These are recalculated for each material balance.
            for j, domain in enumerate(domains):
                for mode in domain:
                    trial = []
                    for k, rid in enumerate(scope):
                        previous = info.selected_modes.get(rid)
                        value = previous.mode if previous else None
                        trial.append(value if value in domains[k] else baseline[k])
                    trial[j] = mode
                    yield tuple(trial)

        # Always finish with the full product, skipping evaluated states. Small
        # searches remain exhaustive regardless of which seeds performed best.
        seen = set()
        for assignment in chain(seeds, neighbors(), product(*domains)):
            if assignment not in seen:
                seen.add(assignment)
                yield {i: modes[m] for i, m in zip(scope, assignment) if m is not None}


def _interleave(streams):
    """Introduce one graph per round so neither graph nor mode search starves."""
    streams = iter(streams)
    active = []
    while True:
        stream = next(streams, None)
        if stream is not None:
            active.append(stream)
        if not active:
            return
        remaining = []
        for stream in active:
            option = next(stream, None)
            if option is not None:
                yield option
                remaining.append(stream)
        active = remaining


def unit_plans(
    target: int, research: Research, inputs: str | int, imports: frozenset[int],
    supplies: Mapping[int, Fraction], recipes: dict[int, int], policy: SprayPolicy, info: SearchInfo,
) -> Iterator[Plan]:
    """Yield complete material balances for one final item/min, supplier first."""
    # A spray import may not exist until a concrete policy has been applied.
    spray = {1140 + policy.tier} if policy.tier else set()
    discovery = dict(inputs=inputs, imports=imports - spray,
                     optional_imports=frozenset(supplies) | (imports & spray))
    if info.method == "joint":
        from .recipes import alternatives

        graphs = alternatives(target, research, recipes=recipes, limit=info.budget + 1, **discovery)
    else:
        graphs = (recipes,)

    def branches(index, graph):
        if not policy.tier:
            yield index, graph, {}
            return
        try:
            seed = plan(target, Fraction(1), research, recipes=graph, **discovery)
            if info.method == "rows":
                possible = {item for rid in seed.recipe_ids for item in external_inputs(PROCESSES[rid])}
                unknown = supplies.keys() - possible - spray
                if unknown:
                    raise ValueError(f"{ITEMS[min(unknown)]} is not an external input at this depth")
            for modes in policy.choices(seed.recipe_ids, research, info):
                yield index, graph, modes
        except ValueError as exc:
            info.reject(exc)
            yield index, graph, None

    streams = (branches(i, g) for i, g in enumerate(graphs, 1))
    for index, graph, modes in _interleave(streams):
        if info.evaluated >= info.budget:
            info.truncated = True
            return
        info.graphs = max(index, info.graphs)
        info.evaluated += 1
        if modes is None:
            continue
        try:
            unit = plan(target, Fraction(1), research, inputs=inputs, recipes=graph, sprays=modes,
                        spray_target=policy.physical_target, imports=imports, optional_imports=frozenset(supplies))
        except ValueError as exc:
            info.reject(exc)
            continue
        yield unit
