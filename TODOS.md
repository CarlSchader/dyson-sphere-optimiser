# Optimiser roadmap

## 1. Proliferation

- [ ] Support Proliferator Mk.I, Mk.II and Mk.III, subject to research and recipe eligibility. Keep no spray available and preserve existing unsprayed plans.
- [ ] Offer extra products, speedup and automatic per-stage choice for the selected objective. Allow all recipes or a selected subset, with optional self-spray of the proliferator.
- [ ] Generate physical spray coaters and connected delivery routes from an ILS, PLS, logistics distributor on a storage box, or an exposed input belt. Include the required buildings, configuration, power coverage and external hookups.
- [ ] Account for spray consumption and self-spray, bonus output, speed, additional power, by-products and changes to upstream demand. Enforce exact rates, equipment and transport capacities, supply limits, building budgets and per-paste limits.
- [ ] **Acceptance:** check hand-calculated rates and costs across tiers, modes and scopes; compare automatic choices with exhaustive small cases; test locks, infeasible supplies and unsprayed regressions. Decode generated examples for each delivery method and check connections, coater orientation and clearance.
- [ ] **Remaining limits:** document unsupported recipes or delivery combinations, external requirements, assumptions and any behavior not yet verified in game.

## 2. Joint production and layout optimisation

- [ ] **Goal: global optimality.** Find the best feasible factory for the selected objective and constraints, not just the best repeated row from predefined designs.
- [ ] Search arbitrary building positions and orientations, shared production lines, belt routes and alternative recipe combinations jointly with machine tiers, proliferation, material balance and throughput. Include placement, routing and power constraints in feasibility and cost.
- [ ] Minimise buildings, footprint or power at a requested rate, or maximise production subject to input and building limits. Count actual placed equipment and prevent shared-line bottlenecks and double counting.
- [ ] **Acceptance:** compare with exhaustive optima on small instances, include cases where shared lines or non-row arrangements improve the result, and validate decoded layouts for collisions, routing, capacity, power and exact material balance.
- [ ] **Remaining limits and proof:** report search bounds, excluded arrangements, stopping conditions and any known optimality gap. Label a bounded or heuristic result as best found, not globally optimal. Claim a proven optimum only with exhaustive coverage or a valid optimality certificate for the stated problem.
