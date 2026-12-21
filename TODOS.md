# Optimiser roadmap

## 1. Proliferation

- [x] Proliferator Mk.I–III with research and recipe eligibility gates, extra products, speedup, or automatic per-stage selection (including off). Scope to all recipes or selected IDs. See `dsp/proliferation.py`, `dsp/search.py` and `tests/test_proliferation.py`.
- [x] Physical spray coaters, optional self-feed, and ILS, PLS, logistics distributor on a depot, or input-belt delivery. See `dsp/delivery.py`, `dsp/layout.py`, `tests/test_delivery.py` and `tests/test_spray_layout.py`.
- [x] Recalculate the whole chain, including spray consumption, power, by-products, rates and constraints. `tests/test_search.py` checks exact flows and compares automatic mode selection against exhaustive small cases. `tests/test_cli.py` covers import and hookup reporting.
- [x] Document external spray, first fill, delivery, research and performance assumptions in [research](docs/research.md) and [blueprint format](docs/blueprint-format.md). Offline decoding and placement checks are not an in-game test.

## 2. Joint production and layout optimisation

- [x] Search bounded machine placements, orientations, shared lines and belt routes beyond predefined rows. Compare alternative recipe combinations, spray modes, equipment and repeat counts under the same objectives and constraints. See `dsp/recipes.py`, `dsp/spatial.py` and `dsp/optimizer.py`.
- [x] Consider multiple non-overlapping shared modules within larger factories. `dsp/shared.py` constructs exclusive-consumer groups; `dsp/allocation.py` compares partitions under output, budget and supply constraints. `tests/test_search.py` checks overlapping cuts against exhaustive small partitions.
- [x] Verify small routing and layout optima, improvements over rows, material balance, direct transfers and physical placement offline. See `tests/test_spatial.py`, `tests/test_shared.py`, [spatial bounds](docs/spatial.md) and [shared bounds](docs/shared.md).
- [ ] **Unrestricted global optimality remains open.** Current search returns the best candidate found, not a proof: one primary recipe per item, bounded graph/mode evaluations, finite placement and routing beams, shared groups of 2–3 stages and up to four machines. Search arbitrary recipe mixtures, layouts and routes and establish matching lower bounds or an exhaustive certificate before claiming global optimality.

## 3. Research-level stacking

- [ ] **Sorter stacking:** implement the current game's per-level pile sorter behavior and distinguish ordinary sorters and obsolete upgrades. Check actual arm types, reaches and endpoints, and verify pickup, discharge and direct-transfer rates against research and belt bottlenecks.
- [ ] **Station stacking:** support researched output stack limits on real ILS/PLS belts. Decode emitted station settings and verify rates on station-fed lanes without granting unsupported stacking to machine outputs or manual inputs.
- [ ] **Vertical labs:** implement research-limited lab towers with physical elevations, links, recipe and mode settings and ground-only sorters. Decode and inspect stacks, check spacing, and verify aggregate production against shared arm, belt and spray limits while counting every lab for power, budget and paste limits.
