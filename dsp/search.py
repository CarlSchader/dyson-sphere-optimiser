"""Deterministic, bounded exploration of production graphs and stage modes."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import chain, product

from .catalog import ITEMS, RECIPES, Research
from .chain import Plan, plan
from .proliferation import Spray, validate_spray

SEARCH_METHODS = ("joint", "rows")
DEFAULT_SEARCH = SEARCH_METHODS[0]
SPRAY_MODES = ("auto", "extra", "speed")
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

    @classmethod
    def resolve(cls, tier, mode, delivery, recipes, self_spray, station) -> SprayPolicy:
        if type(tier) is not int or tier not in (0, 1, 2, 3):
            raise ValueError("proliferator tier must be 0 (off), 1, 2 or 3")
        if mode not in SPRAY_MODES or delivery not in DELIVERIES:
            raise ValueError("invalid spray mode or delivery")
        if type(self_spray) is not bool:
            raise ValueError("self_spray must be a boolean")
        if type(recipes) is int:
            recipes = (recipes,)
        if not isinstance(recipes, Iterable):
            raise ValueError("spray_recipes must contain recipe IDs")
        scope = set()
        for rid in recipes:
            if type(rid) is not int or rid not in RECIPES:
                raise ValueError(f"unknown spray recipe ID: {rid!r}")
            scope.add(rid)
        if not tier and (scope or self_spray or mode != "auto" or delivery != "auto"):
            raise ValueError("spray options require a proliferator tier")
        if delivery == "auto":
            delivery = station if station != "none" else "belt"
        return cls(tier, mode, delivery, frozenset(scope), self_spray)

    def choices(self, ids: tuple[int, ...], research: Research,
                info: SearchInfo) -> Iterator[dict[int, Spray]]:
        if not self.tier:
            yield {}
            return
        missing = self.recipes.difference(ids)
        if missing:
            raise ValueError(f"spray recipe {min(missing)} is not in this production graph")
        scope = [i for i in reversed(ids) if not self.recipes or i in self.recipes]
        speed = Spray(self.tier, "speed", self.delivery, self.self_spray)
        extra = Spray(self.tier, "extra", self.delivery, self.self_spray)
        # Even automatic mode cannot silently ignore unavailable research or hardware.
        validate_spray(RECIPES[scope[0]], speed, research)
        if self.mode != "auto":
            if self.mode == "extra":
                for rid in scope:
                    if not RECIPES[rid].productive:
                        raise ValueError(f"recipe {rid} allows speedup only, not extra products; "
                                         "use --spray-recipe to narrow the scope or choose auto")
            yield dict.fromkeys(scope, extra if self.mode == "extra" else speed)
            return

        # Seed large searches with baseline/extremes and mixed policies: extra
        # downstream can shrink the entire factory, speed upstream saves machines.
        domains = [(None, extra, speed) if RECIPES[i].productive else (None, speed) for i in scope]
        outputs = {item for i in ids for item in RECIPES[i].outputs}
        seeds = [(None,) * len(scope), tuple(d[1] for d in domains), (speed,) * len(scope)]
        for upstream in (speed, None):
            seeds.append(tuple(d[1] if outputs.intersection(RECIPES[i].inputs) else upstream
                               for i, d in zip(scope, domains)))

        def neighbors():
            # Scoring resumes this generator with the latest best policy. Each
            # accepted improvement seeds the next one-coordinate mutation.
            for j, domain in enumerate(domains):
                for mode in domain:
                    yield tuple(mode if k == j else info.selected_modes.get(rid)
                                for k, rid in enumerate(scope))

        # Always finish with the full product, skipping evaluated states. Small
        # searches remain exhaustive regardless of which seeds performed best.
        seen = set()
        for modes in chain(seeds, neighbors(), product(*domains)):
            if modes not in seen:
                seen.add(modes)
                yield {i: s for i, s in zip(scope, modes) if s is not None}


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
                possible = {item for rid in seed.recipe_ids for item in RECIPES[rid].inputs}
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
                        imports=imports, optional_imports=frozenset(supplies))
        except ValueError as exc:
            info.reject(exc)
            continue
        yield unit
