"""Seeded positive-return refinery recipes and exact co-product sizing.

A priority splitter sends as much of the overlapping product as the refinery
needs back to its input. Other materials cross the boundary of the module.
Startup stock and the internal belt inventory are never steady-state imports.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from .catalog import Recipe


@dataclass(frozen=True)
class Feedback:
    item: int  # the overlapping cargo ID
    returned: int  # required back at the machine input each craft
    gross: int  # discharged onto the belt before the priority split

    @property
    def net(self) -> int:
        return self.gross - self.returned

    @property
    def seed(self) -> int:
        """Minimum to start one craft in one machine; does not fill the belt buffer."""
        return self.returned


def feedback(recipe: Recipe) -> Feedback | None:
    """Recognize the single, positive-net recycled commodity of a refinery."""
    if recipe.kind == 'refinery':
        shared = recipe.inputs.keys() & recipe.outputs.keys()
        if len(shared) == 1:
            i, = shared
            if recipe.outputs[i] > recipe.inputs[i] > 0:
                return Feedback(i, recipe.inputs[i], recipe.outputs[i])
    return None


def external_inputs(recipe: Recipe) -> dict[int, int]:
    loop = feedback(recipe)
    if loop is None:
        return recipe.inputs
    return {i: n for i, n in recipe.inputs.items() if i != loop.item}


def net_outputs(recipe: Recipe, factor=Fraction(1)) -> dict[int, Fraction]:
    """All exportable units per craft, after reserving the fixed return quantity."""
    result = {i: n * factor for i, n in recipe.outputs.items()}
    if loop := feedback(recipe):
        result[loop.item] -= loop.returned
    return result


def _components(edges):
    """Strong components, dependencies first (Tarjan), in deterministic order."""
    stack, active, index, low, result = [], set(), {}, {}, []

    def visit(node):
        index[node] = low[node] = len(index)
        stack.append(node)
        active.add(node)
        for other in sorted(edges[node]):
            if other not in index:
                visit(other)
                low[node] = min(low[node], low[other])
            elif other in active:
                low[node] = min(low[node], index[other])
        if low[node] == index[node]:
            group = []
            while True:
                other = stack.pop()
                active.remove(other)
                group.append(other)
                if other == node:
                    break
            result.append(tuple(sorted(group)))

    for node in edges:
        if node not in index:
            visit(node)
    return result


def _solve(rows):
    """Exact square linear solve; a singular choice of binding constraints isn't a vertex."""
    n = len(rows)
    matrix = [[Fraction(v) for v in row] for row in rows]
    for i in range(n):
        pivot = next((k for k in range(i, n) if matrix[k][i]), None)
        if pivot is None:
            return None
        matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
        matrix[i] = [v / matrix[i][i] for v in matrix[i]]
        for k in range(n):
            if k != i and (multiplier := matrix[k][i]):
                matrix[k] = [u - multiplier * v for u, v in zip(matrix[k], matrix[i])]
    return tuple(row[-1] for row in matrix)


def _coupled(group, items, amounts, needs):
    """Select a feasible co-product balance respecting each item's chosen primary.

    Each manufactured item must be covered. A running stage must have a *tight*
    balance on at least one item assigned to it: no running a secondary supplier
    exclusively to get its incidental output instead of a pinned recipe. Try
    vertices only inside this small coupled component (two refineries in the
    vanilla catalog), not across an entire factory.
    """
    constraints = [(r, tuple(amounts[k].get(i, 0) for k in group), needs[i]) for r in group for i in items[r]]
    rows = [coeffs + (need,) for _, coeffs, need in constraints]
    rows.extend(tuple(int(k == r) for k in group) + (0,) for r in group)  # idle stage
    best = None
    for binding in combinations(rows, len(group)):
        candidate = _solve(binding)
        if candidate is None or any(x < 0 for x in candidate):
            continue
        active = {r for r, n in zip(group, candidate) if n}
        for r, coeffs, need in constraints:
            supplied = sum(a * b for a, b in zip(coeffs, candidate))
            if supplied < need:
                break
            if supplied == need:
                active.discard(r)
        else:
            if not active and (best is None or (sum(candidate), candidate) < (sum(best), best)):
                best = candidate
    if best is None:
        raise ValueError('No positive net production satisfies these coupled recipe choices; change recipes or imports')
    return best


def coupled_cycles(product, rate, selected, order, policies):
    """Resolve primary/co-product interactions in an opted-in feedback plan.

    Physical dependencies between modules must already be feed-forward. Their
    *material balances* need not be: plasma refining supplies cracking's oil
    while contributing hydrogen to the same request, for example.
    """
    items = defaultdict(list)
    unique = {}
    for i, recipe in selected.items():
        items[recipe.id].append(i)
        unique[recipe.id] = recipe
    amounts = {}
    edges = {r: set() for r in order}
    for r in order:
        recipe = unique[r]
        spray = policies.get(r)
        amounts[r] = net_outputs(recipe, spray.yield_factor if spray else Fraction(1))
        for i, n in external_inputs(recipe).items():
            amounts[r][i] = amounts[r].get(i, 0) - n
        for i in amounts[r]:
            if i in selected and (p := selected[i].id) != r:
                edges[p].add(r)
    needs = defaultdict(Fraction, {product: Fraction(rate)})
    cycles = {}
    for group in _components(edges):
        if len(group) == 1:
            r, = group
            values = (max(Fraction(0), *(needs[i] / amounts[r][i] for i in items[r])),)
        else:
            values = _coupled(group, items, amounts, needs)
        for r, n in zip(group, values):
            cycles[r] = n
            for i, a in amounts[r].items():
                needs[i] -= a * n
    return cycles, needs
