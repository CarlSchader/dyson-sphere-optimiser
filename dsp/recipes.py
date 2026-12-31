"""Enumerate finite alternative recipe graphs, not a global placement optimizer."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterator, Mapping
from heapq import heappop, heappush
from itertools import count

from .catalog import MACHINES, PROCESSES, RECIPES, Recipe, Research
from .chain import RAW, _depth, _validate_graph_args, plan
from .feedback import external_inputs, feedback
from .proliferation import SPRAY_ITEMS


def _options(research: Research, pinned: frozenset[int]) -> dict[int, list[int]]:
    """Standard routes plus only those seeded loops explicitly opted into."""
    kinds = {MACHINES[i].kind for i in research.machines}
    options = defaultdict(list)
    for r in PROCESSES.values():
        if r.unlock_id not in research.recipes or r.kind not in kinds:
            continue
        if not r.inputs.keys().isdisjoint(r.outputs) and not (
            r.id in pinned and feedback(r) and 87 in research.recipes
        ):
            continue
        for i in r.outputs:
            options[i].append(r.id)
    return options


def _walk(product, depth, external, pinned, decisions, available):
    """Stop at the next undecided reachable choice; unreachable items never branch."""
    queue = deque([(product, 0)])
    seen = set()
    selected = {}
    for_hydrogen = pinned.get(1120, decisions.get(1120))
    while queue:
        item, level = queue.popleft()
        if item in seen or item in external or level == depth:
            continue
        seen.add(item)
        choices = list(available.get(item, ()))
        if for_hydrogen in choices:
            # Preserve the chain planner's preference for using both products
            # of an explicitly selected source. Explicit item pins still win.
            choices.remove(for_hydrogen)
            choices.insert(0, for_hydrogen)
        if level and item in RAW:
            choices.insert(0, None)  # mined silicon ore OR stone recipe 34
        if item in pinned or item in decisions:
            rid = pinned.get(item, decisions.get(item))
            if rid not in choices:
                return None, None
        elif not choices:
            return None, None
        elif len(choices) > 1:
            return None, (item, choices)
        else:
            rid = choices[0]
        if rid is not None:
            selected[item] = rid
            queue.extend((i, level + 1) for i in external_inputs(PROCESSES[rid]))
    return selected, None


def _policy(selected: dict[int, int], pinned: Mapping[int, int], available, product: int):
    """Drop implicit defaults for concise, deterministic overrides; keep user pins."""
    policy = dict(pinned)
    h2 = selected.get(1120)
    if h2 is not None and h2 != available[1120][0]:
        policy[1120] = h2
    paired: Recipe | None = RECIPES[policy[1120]] if 1120 in policy else None
    for i, rid in selected.items():
        default = None if i != product and i in RAW else available[i][0]
        if paired and i in paired.outputs:
            default = paired.id
        if rid != default:
            policy[i] = rid
    return policy


def alternatives(
    product: int,
    research: Research,
    *,
    inputs: str | int = "direct",
    imports: frozenset[int] = frozenset(),
    optional_imports: frozenset[int] = frozenset(),
    recipes: Mapping[int, int] | None = None,
    limit: int = 64,
) -> Iterator[dict[int, int]]:
    """Yield up to `limit` feasible recipe policies, with the baseline first if feasible.

    Fixes all user recipe overrides; other choices may change simultaneously.
    Branches lazily on *reachable* choices in increasing number of substitutions,
    instead of taking a Cartesian product over every alternative in the game.
    `optional_imports` are supplies which need not appear in every graph. The
    optimizer can request `limit + 1` to detect truncation. External spray is
    checked for actual use by plan(..., sprays=...), after choosing stage modes.
    """
    if type(limit) is not int or limit < 1:
        raise ValueError("Recipe graph limit must be a positive integer")
    imports, optional_imports, pinned = _validate_graph_args(
        product, research, imports, optional_imports, recipes,
    )
    depth = _depth(inputs)
    external = imports | optional_imports
    available = _options(research, frozenset(pinned.values()))
    # Spray for coaters does not appear in the ingredient graph. Still treat
    # it as an external input if the recipe also needs it as an ingredient.
    required = imports - SPRAY_ITEMS
    unit_args = dict(inputs=inputs, imports=required, optional_imports=external - required)
    pending = [(0, 0, {})]
    serial = count(1)
    yielded = set()
    while pending:
        changes, _, decisions = heappop(pending)
        selected, branch = _walk(product, depth, external, pinned, decisions, available)
        if branch:
            item, choices = branch
            for idx, choice in enumerate(choices):
                child = decisions | {item: choice}
                heappush(pending, (changes + (idx != 0), next(serial), child))
            continue
        if selected is None or pinned.keys() - selected.keys():
            continue
        policy = _policy(selected, pinned, available, product)
        key = tuple(sorted(policy.items()))
        if key in yielded:
            continue
        try:
            plan(product, 1, research, recipes=policy, **unit_args)
        except ValueError:
            # Rejected cycle, or user-required input not needed by this route.
            continue
        yielded.add(key)
        yield policy
        if len(yielded) >= limit:
            return
    if not yielded:
        # Produce the same actionable baseline diagnostic as ordinary planning.
        plan(product, 1, research, recipes=pinned, **unit_args)
        raise ValueError("No feasible recipe graph for these constraints")
