# Optimiser roadmap

## 1. Proliferation

- [x] Proliferator Mk.I–III with research and recipe eligibility gates, extra products, speedup, or automatic per-stage mode. Select all recipes or particular IDs. See `dsp/proliferation.py`, `dsp/search.py` and `tests/test_proliferation.py`.
- [x] Separate coating targets (inputs, outputs, both, none, optional input auto) from machine effects. Count bonus outputs, co-products and partial upstream coating credit once, including inherited boosts with no local supply. `tests/test_spray_targets.py`, `tests/test_target_layout.py` and `tests/test_target_search.py` check balance, actual downstream coating and power.
- [x] Physical spray coaters, optional self-feed, and ILS, PLS, logistics distributor on a depot, or input-belt delivery. See `dsp/delivery.py`, `dsp/layout.py`, `tests/test_delivery.py` and `tests/test_spray_layout.py`.
- [x] Recalculate the whole chain, including spray consumption, power, by-products, rates and constraints. `tests/test_search.py` checks exact flows and compares automatic mode selection against exhaustive small cases. `tests/test_cli.py` covers import and hookup reporting.
- [x] Document external spray, first fill, delivery, research and performance assumptions in [research](docs/research.md) and [blueprint format](docs/blueprint-format.md). Offline decoding and placement checks are not an in-game test.

## 2. Joint production and layout optimisation

- [x] Search bounded machine placements, orientations, shared lines and belt routes beyond predefined rows. Compare alternative recipe combinations, spray modes, equipment and repeat counts under the same objectives and constraints. See `dsp/recipes.py`, `dsp/spatial.py` and `dsp/optimizer.py`.
- [x] Consider multiple non-overlapping shared modules within larger factories. `dsp/shared.py` constructs exclusive-consumer groups; `dsp/allocation.py` compares partitions under output, budget and supply constraints. `tests/test_search.py` checks overlapping cuts against exhaustive small partitions.
- [x] Verify small routing and layout optima, improvements over rows, material balance, direct transfers and physical placement offline. See `tests/test_spatial.py`, `tests/test_shared.py`, [spatial bounds](docs/spatial.md) and [shared bounds](docs/shared.md).
- [x] Opt-in `--compact` and `--dense` reroute eligible winning arrays, including two- and three-lane chemical plants, in a second pass. Check tight area, empty ground cells and width–height difference without rewarding padding; preserve throughput, co-products, services and budgets or fall back. See [compact layouts](docs/compact.md), `tests/test_folds.py`, `tests/test_compact_arrays.py`, `tests/test_chemical_compaction.py` and `tests/test_compactness.py`.
- [ ] **Unrestricted global optimality remains open.** Current search returns the best candidate found, not a proof: one primary recipe per item, bounded graph/mode evaluations, finite placement and routing beams, shared groups of 2–3 stages and up to four machines. Search arbitrary recipe mixtures, layouts and routes and establish matching lower bounds or an exhaustive certificate before claiming global optimality.

## 3. Station-limited throughput and warper service

- [x] Count every station, including repeats and separate spray feeds; maximize actual product returns under station, material and building limits. At equal throughput rank automatic spray sources (reuse, box, dedicated hub, exposed belt), then minimize footprint and buildings. See [allocation](docs/station-allocation.md) and `tests/test_station_allocation.py`.
- [x] Compare parallel [station arrays](docs/arrays.md) and per-module spray sources. Report actual port assignments, rated return belts, sustained product and full-belt equivalents. `tests/test_station_search.py` covers forced and mixed sources, simultaneous caps and ties.
- [x] Supply each ILS with [warpers](docs/warpers.md) via regular storage, belt or distributor. External traffic, charging and carrier-engine unlocks remain assumptions, not a vessel simulation. See `tests/test_warpers.py` and `tests/test_station_flow.py`.

## 4. Per-save research profiles

- [x] Export and reload validated JSON (`--export-research`, `--research-file`, `dsp/profiles.py`). `tests/test_cli.py` checks technology and upgrade overrides, facility limits, invalid input and byte-identical blueprints after a round trip. See [profiles](docs/profiles.md).

## 5. Research-level stacking

- [x] **Sorter stacking:** `dsp/upgrades.py` distinguishes current Pile Sorter levels from ordinary sorters and obsolete upgrades. Directional pickup, discharge and direct rates use actual reaches; `tests/test_upgrades.py` and shared/spatial tests cover transport bottlenecks. Some rates are conservative estimates, not in-game measurements by this project.
- [x] **Station stacking:** configure ILS/PLS outgoing cargo per research, independently of machine outputs and exposed belt inputs. `tests/test_stations.py` and `tests/test_upgrade_search.py` check station parameters, actual rate limits and coater power.
- [x] **Vertical labs:** `dsp/layout.py` and `dsp/_row_rates.py` build and evaluate linked, balanced towers within research. `tests/test_layout.py` and `tests/test_upgrade_search.py` check elevations, recipe and mode settings, ground-only arms, uneven heights, shared belt capacity, layer power and placement limits. Offline decoding and geometry checks only.

## 6. Seeded refinery feedback

- [x] Opt in with recipe pins for X-ray Cracking (58) and Reformed Refinement (121). `dsp/feedback.py` and `tests/test_feedback.py` distinguish gross output, priority return, net exports and coupled upstream co-products. Arbitrary inter-module cycles remain unsupported.
- [x] Generate [physical loops](docs/refinery.md) using priority splitters, optional starter mergers and separate return/overflow coating paths. `tests/test_feedback_optimizer.py` and `tests/test_cli.py` exercise research, dense layouts, startup labels, one-time seed quantities, actual station returns and rate constraints. Prime every loop before expecting steady rates; offline validation is not a cold-start simulation.

## 7. Latitude and repeatable pizza slices

- [x] Target a signed cursor row (`--latitude`, `--list bands`), choose compatible stamp designs and export the native longitude segment count. Recheck folds and combined pastes at the actual target. See [planetary grid](docs/latitude.md), `dsp/lat_layout.py` and `tests/test_placement.py`.
- [x] Optimise one [pizza slice](docs/pizza.md) per paste (`--pizza`, `--slices`, `--hemisphere`), with geometry, research and logistics limits per slice. Check sector seams, rotated stamp envelopes and native multi-area exports. Report per-slice production and conditional hemisphere/planet totals. See `dsp/pizza.py`, `dsp/pizza_allocation.py` and `tests/test_slice_codec.py`.
- [ ] Check representative placements and adjacent repetitions in game. Search is bounded, with no arbitrary belt routing across tropics, terrain maps, polar disk or modded planet radii.
