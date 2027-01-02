"""Command line and human-readable production report."""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from . import capacity_report, charging, solar
from .catalog import (
    ACCUMULATOR_MJ, AUX_MACHINES, ITEMS, MACHINES, MASS_LIMITS, RECIPES, RESEARCH, TECH_IDS, TECHNOLOGIES,
    UPGRADE_TITLES, item_id,
)
from .codec import bounds
from .feedback import feedback
from .fractionation import LOOP_MODES
from .optimizer import (
    DEFAULT_RESEARCH, INTERMEDIATES, OBJECTIVES, STARTUPS, STATIONS, WARPERS, Result, generate, generate_science,
    resolve_research,
)
from .photons import LENS_MODES
from .planet import BANDS, DEGREES_PER_ROW, SUPPORTED_SLICES
from .profiles import dumps_research, loads_research
from .save import load_save_research
from .search import (
    DEFAULT_SEARCH, DEFAULT_SEARCH_BUDGET, DEFAULT_SPRAY_MODE, DELIVERIES, SEARCH_METHODS, SPRAY_MODES, TARGETS,
)
from .stations import MAX_CHARGE_MW


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dsp-opt",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Optimize vanilla DSP factories. Generation writes one raw blueprint per line\n"
                    "to stdout and the production report to stderr.",
        epilog='Examples:\n  dsp-opt "Circuit Board" --rate 120 > circuit.txt 2> report.txt\n'
               '  dsp-opt "Circuit Board" --rate 120 | tee circuit.txt',
    )
    p.add_argument("product", nargs="?", help="output item name or ID")
    p.add_argument("--rate", help="target items or launches/min, decimal or fraction (default 60; omit for throughput)")
    p.add_argument("--optimize", choices=(*OBJECTIVES, 'continuous', 'density'),
                   help='default: buildings, or footprint for --solar; solar power = mean generation, '
                        'continuous = minimum generation, density = mean generation per area')
    p.add_argument("--budget", type=int, help="max total buildings, including belts and repeat stamps")
    exchange = p.add_argument_group('operational Energy Exchangers')
    mode = exchange.add_mutually_exclusive_group()
    mode.add_argument('--exchanger', choices=charging.MODES,
                      help='place chargers, dischargers or balanced pairs; omit the product')
    mode.add_argument('--discharge', dest='exchanger', action='store_const', const='discharge',
                      help='import full Accumulators and export empties')
    mode.add_argument('--balanced', dest='exchanger', action='store_const', const='balanced',
                      help='pair dischargers with priority-fed chargers on the same grid')
    exchange.add_argument('--charge-power', metavar='MW',
                          help='surplus grid power available to charge Accumulators, excluding other loads')
    exchange.add_argument('--discharge-power', metavar='MW',
                          help='gross power target instead of --rate (ceiling with throughput); implies --discharge')
    exchange.add_argument('--precoated-cells', type=int, choices=(1, 2, 3), default=0,
                          help='discharge full cells already coated at this tier; omit local spray equipment')
    p.add_argument("--max-stations", type=int, metavar="N",
                   help="limit all ILS and PLS, including spray hubs and repeats; can bound throughput alone")
    p.add_argument("--inputs", default="direct", metavar="direct|raw|N",
                   help="how many production levels to build (default direct = 1)")
    p.add_argument("--import", dest="imports", metavar="ITEM", action="append", default=[],
                   help="stop expansion at this external input (repeatable)")
    p.add_argument("--supply", metavar="ITEM=RATE", action="append", default=[],
                   help="import this item with a per-minute cap (repeatable)")
    p.add_argument("--recipe", metavar="ITEM=ID", action="append", default=[],
                   help="pin a recipe (repeatable); e.g. Hydrogen=58 opts into a seeded return loop")
    p.add_argument("--fractionator-loop", choices=LOOP_MODES, default='auto',
                   help="force recipe 115 with individual, shared or opposed (priority splitter) loops; "
                        "auto compares available routes")
    p.add_argument("--startup", choices=STARTUPS,
                   help="one-time seed for a pinned feedback recipe (default: manual)")
    p.add_argument("--station", choices=STATIONS, default="auto",
                   help="auto prefers ILS, PLS, then none; box requests ingredients and supplies products "
                        "with Logistics Distributors")
    p.add_argument('--intermediates', '--intermediaries', choices=INTERMEDIATES, default='auto',
                   help='internal transport: prefer local links (auto), require belts or boxes (belt/box), '
                        'or keep the original logistics (native). --station controls external cargo')
    p.add_argument('--no-icarus', '--no-icarus-delivery', dest='icarus_delivery', action='store_false',
                   help='disable transfers to and from Icarus on all boxes; keep box-to-box logistics')
    p.add_argument("--warpers", choices=WARPERS, default="none",
                   help="supply every ILS (default: none). auto uses regular storage where possible; "
                        "for ILS throughput, equal rates favor fewer manual spray and warper hookups")
    p.add_argument("--lenses", choices=LENS_MODES, default="auto",
                   help="Ray Receiver lens mode for Critical Photon generation (default: auto = graviton if unlocked)")

    sun = p.add_argument_group('photovoltaic generation (no product)')
    sun.add_argument('--solar', action='store_true',
                     help='place operational Solar Panels; default: one equatorial ring, one paste')
    sun.add_argument('--panels', type=int, metavar='N', help='place exactly N panels; --budget is only a ceiling')
    sun.add_argument('--polar-edge', metavar='DEG', help='equatorward edge of a solar cap, unsigned (default 65.16)')
    sun.add_argument('--solar-efficiency', metavar='PERCENT', help='planet solar energy ratio (default 100)')
    sun.add_argument('--axial-tilt', metavar='DEG', help='planet axial tilt in degrees (default 0)')
    sun.add_argument('--day-length', metavar='SECONDS', help='solar day length, for the energy-per-day report')

    sail = p.add_argument_group("Solar Sail ejectors")
    sail.add_argument("--sail", action="store_true",
                      help="place operational EM-Rail Ejectors supplied by an ILS or PLS (omit product)")
    sail.add_argument("--orbit", metavar="1..20|auto", choices=('auto', *(str(n) for n in range(1, 21))),
                      help="target an existing swarm orbit (default 1) or enable Auto Orbit")

    sci = p.add_argument_group("research mode (science consumption)")
    sci.add_argument("--science", action="store_true",
                     help="generate research-mode Matrix Lab blueprints consuming science matrices (omit product)")
    sci.add_argument("--matrix", dest="matrices", metavar="MATRIX", action="append", default=[],
                     help="matrix color, name or ID (repeatable or comma-separated; default white with --science)")
    sci.add_argument("--research-speed", type=int, metavar="N",
                     help="Research Speed level (default: saved level, else 3 with Information Matrix or 0)")
    sci.add_argument("--hashes-per-matrix", metavar="N",
                     help="hashes required per matrix (default 900)")

    site = p.add_argument_group("placement on a standard planet")
    location = site.add_mutually_exclusive_group()
    location.add_argument("--latitude", metavar="DEGREES",
                          help="center each stamp or solar ring on this signed latitude (north positive)")
    location.add_argument('--equator', action='store_true', help='equatorial solar belt (default for --solar)')
    location.add_argument('--latitude-band', nargs=2, metavar=('SOUTH', 'NORTH'),
                          help='solar field between two signed latitudes, e.g. --latitude-band -5 5')
    location.add_argument("--pizza", action="store_true",
                          help="plan one station wedge; one paste, rates and limits per slice, "
                               "no exposed belts or compact pass")
    location.add_argument("--polar", action="store_true",
                          help='solar cap through the pole, or Critical Photon / --sail rings in Bands 4–7')
    site.add_argument("--slices", type=int, choices=SUPPORTED_SLICES,
                      help="pizza slices in one hemisphere (default: 20)")
    site.add_argument("--hemisphere", choices=("north", "south"),
                      help="placement hemisphere for --pizza or --polar (default: north)")

    search = p.add_argument_group("search")
    search.add_argument("--search", choices=SEARCH_METHODS, default=DEFAULT_SEARCH,
                        help="default: %(default)s (compare recipes and routed layouts); "
                             "choose rows for standard layouts only")
    shape = search.add_mutually_exclusive_group()
    shape.add_argument("--compact", action="store_true",
                       help="compact arrays and box rows, favoring a square shape without losing throughput")
    shape.add_argument("--dense", dest="compact", action="store_const", const="dense",
                       help='minimize unused area over squareness; allow tighter solar ring spacing')
    search.add_argument("--search-budget", type=int, default=DEFAULT_SEARCH_BUDGET, metavar="N",
                        help=f'maximum graph/mode plans or continuous solar profiles (default {DEFAULT_SEARCH_BUDGET})')

    spray = p.add_argument_group("proliferation")
    spray.add_argument("--proliferator", choices=(0, 1, 2, 3), type=int, default=0,
                       help="externally supplied tier; 0 disables spraying (default)")
    spray.add_argument("--spray-target", choices=TARGETS, default="both",
                       help="coat inputs and/or outputs (default both with a tier); auto permits skipping inputs")
    spray.add_argument("--spray-mode", choices=SPRAY_MODES, default=DEFAULT_SPRAY_MODE,
                       help="default: %(default)s (extra products where supported, speedup otherwise); "
                            "auto compares eligible modes; extra or speed forces one effect")
    spray.add_argument("--spray-recipe", dest="spray_recipes", action="append", type=int, default=[],
                       metavar="ID", help="limit spraying to these recipe IDs (0 for Accumulator charging; repeatable; default all)")
    spray.add_argument("--spray-delivery", choices=DELIVERIES, default="auto",
                       help="auto normally matches the station or uses a belt. With --max-stations and "
                            "--optimize throughput: after rate and automatic hookup preferences, "
                            "prefer station reuse, requester box, dedicated station, then exposed belt")
    spray.add_argument("--self-spray", action="store_true", help="coat the incoming proliferator too")

    tech = p.add_argument_group("research and equipment")
    base = tech.add_mutually_exclusive_group()
    base.add_argument("--research", choices=RESEARCH, default=DEFAULT_RESEARCH,
                      help="default: %(default)s (includes Dark Fog equipment and all upgrades); "
                           "all-no-fog-machines excludes only the special assembler, smelter and lab")
    base.add_argument("--research-file", type=Path, metavar="PATH", help="load a JSON research profile")
    base.add_argument("--save", type=Path, metavar="PATH",
                      help="read research from a vanilla DSP .dsv save without modifying it")
    for verb in ("unlock", "lock"):
        tech.add_argument(f"--{verb}-tech", metavar="TECH", action="append", default=[],
                          help=f"{verb} individual technology by name or ID (repeatable)")
    tech.add_argument("--mass-construction", choices=MASS_LIMITS, type=int,
                      help="override per-paste facility limit with this research level")
    tech.add_argument("--pile-sorter-level", type=int, choices=range(7), help="Pile Sorter Upgrade level")
    tech.add_argument("--station-stacking", type=int, choices=range(4), help="station output stack upgrade level")
    tech.add_argument("--vertical-construction", type=int, choices=range(7), help="lab tower upgrade level")
    tech.add_argument("--max-lab-height", type=int, metavar="N", help="cap tower height within research; 1 for flat labs")
    tech.add_argument("--use", metavar="ITEM", action="append", default=[],
                      help="force a production machine, sorter or belt (one per kind)")
    tech.add_argument("--cap", metavar="ITEM", action="append", default=[],
                      help="maximum tier for that equipment kind (one per kind)")

    output = p.add_argument_group("output")
    output.add_argument("--format", choices=("both", "report", "blueprints"), default="both",
                        help="both (default), report only on stderr, or blueprints only on stdout")
    output.add_argument("--combine", action="store_true",
                        help="pack all station or box modules into one paste; fails if too large")
    query = output.add_mutually_exclusive_group()
    query.add_argument("--list", choices=("items", "recipes", "equipment", "techs", "bands"),
                       help="show catalog entries or latitude bands instead of generating blueprints")
    query.add_argument("--export-research", action="store_true",
                       help="print only the resolved JSON profile (omit the product)")
    return p


def _mapping(entries, flag, convert):
    result = {}
    for entry in entries:
        name, sep, value = entry.partition("=")
        if not sep or not name.strip() or not value.strip():
            raise ValueError(f"expected {flag} ITEM=VALUE")
        key = item_id(name)
        if key in result:
            raise ValueError(f"duplicate {flag} for {ITEMS[key]}")
        result[key] = convert(value)
    return result


def _listing(kind, research):
    if kind == "bands":
        print("Absolute latitude | grid rows | longitude segments | cells around planet")
        for band in BANDS:
            lo, hi = band.first_row, band.last_row
            print(f"{float(lo * DEGREES_PER_ROW):g}°..{float(hi * DEGREES_PER_ROW):g}° | "
                  f"{lo}..{hi} | {band.segments} | {band.cells}")
        print('88.56°..90° | 246..250 | 4 | 20 (solar only; one physical point at the pole)')
        print("Grid centers in either hemisphere; footprint and power checks still apply.")
    elif kind == "items":
        for i in sorted(ITEMS):
            print(i, ITEMS[i])
    elif kind == "equipment":
        recipe_gated = AUX_MACHINES | {solar.PANEL.id: solar.PANEL}
        for i, machine in sorted((MACHINES | recipe_gated).items()):
            unlocked = i in research.machines
            if i in recipe_gated:
                unlocked = any(i in RECIPES[rid].outputs for rid in research.recipes)
            state = "unlocked" if unlocked else "locked"
            print(i, ITEMS[i], f"({machine.kind}, {state})")
    elif kind == "recipes":
        for i, recipe in sorted(RECIPES.items()):
            state = "unlocked" if i in research.recipes else "locked"
            eligibility = "" if recipe.productive else ", speed only"
            if recipe.kind == 'fractionator':
                eligibility += ', expected net per conversion; Hydrogen recirculates'
            if feedback(recipe):
                eligibility += ", seeded feedback; pin with --recipe; gross flows"
            print(i, recipe.name, f"({recipe.kind}, {state}{eligibility}):",
                  _items(recipe.inputs), "->", _items(recipe.outputs))
        state = 'unlocked' if 77 in research.recipes and 2209 in research.machines else 'locked'
        print(f'Charge (Energy Exchanger mode, {state}, speed only): 1 x Accumulator -> 1 x Accumulator (full)')
        print(f'Discharge (Energy Exchanger mode, {state}, speed only): 1 x Accumulator (full) -> 1 x Accumulator')
    else:
        ids = {name: i for i, name in (TECH_IDS | UPGRADE_TITLES).items()}
        for name in sorted(TECHNOLOGIES.keys() | ids.keys()):
            print(ids.get(name, "-"), name)


def _items(counts):
    return ", ".join(f"{n} x {ITEMS[i]}" for i, n in sorted(counts.items()))


def _rates(amounts, cycles=1):
    return ", ".join(f"{ITEMS[i]} {n * cycles}/min" for i, n in amounts.items()) or "none"


def _search_summary(result: Result) -> list[str]:
    policy, info = result.policy, result.search
    if info.method == "rows" and not policy.tier:
        return []
    coverage = "search budget reached; plans remain untested" if info.truncated else "graph/mode choices exhausted"
    modes = {s.recipe.id: s.spray.mode if s.spray else "off" for s in result.plan.stages}
    operation = result.exchanger_mode or 'charge'
    graph = ", ".join(f"{i or operation}:{modes.get(i, 'idle')}" for i in result.plan.recipe_ids)
    show_arrays = info.arrays or result.max_stations is not None or result.pizza or result.sail
    arrays = f", {info.arrays} arrays" if show_arrays else ""
    if info.refineries:
        arrays += f", {info.refineries} feedback layouts"
    if info.routed:
        arrays += f", {info.routed} routed chains"
    if result.discharge_mw:
        summary_line = f"Energy Exchanger mode: {operation}; coating effect: {modes.get(0, 'off')}"
    elif result.sail is not None:
        summary_line = f"Solar Sail coating: {'speedup' if modes.get(0) == 'speed' else 'off'}"
    elif result.science is not None:
        summary_line = f"Research mode effect: {'extra hashes' if modes.get(0) == 'extra' else 'off'}"
    elif result.photons is not None:
        effect = "speedup" if modes.get(0) == "speed" else "off"
        summary_line = f"Ray Receiver mode: Photon Generation (lenses: {result.photons.lenses}; spray effect: {effect})"
    else:
        summary_line = f"Chosen recipes (ID:machine effect): {graph}"
    if result.polar is not None:
        n = len(result.modules)
        candidate_line = (f"Polar layout: {n} concentric ring{'s' if n != 1 else ''} "
                          "(Bands 4–7 bounded search, not a proven global optimum).")
    else:
        candidate_line = (f"Layout candidates: {info.rows} rows, {info.spatial} spatial, "
                          f"{info.shared} shared{arrays}. Bounded search, not a proven global optimum.")
    lines = [
        f"Search: {info.method}, {info.evaluated}/{info.budget} plans "
        f"(graphs: {info.graphs}, feasible plans: {info.feasible}); {coverage}.",
        candidate_line,
        summary_line,
    ]
    if info.unobserved_caps:
        names = ", ".join(ITEMS[i] for i in info.unobserved_caps)
        lines.append(f"No evaluated plan used these capped inputs: {names}.")
    if policy.tier:
        lines.append(f"Spray target: {policy.target}; requested machine mode: {policy.mode}.")
        spray = next((s.spray for s in result.plan.stages if s.spray_rate), None)
        if spray:
            rates = {}
            for stage in result.plan.stages:
                if stage.spray_rate:
                    key = stage.spray.delivery
                    rates[key] = rates.get(key, 0) + stage.spray_rate
            source = spray.delivery if len(rates) == 1 else "mixed sources"
            lines.append(f"External spray: {ITEMS[spray.item]} {result.spray_rate}/min via {source} "
                         f"({spray.uses} net sprays/item, self-spray {'on' if spray.self_spray else 'off'}).")
            if len(rates) > 1:
                lines.append("  By source: " + ", ".join(f"{k} {r}/min" for k, r in sorted(rates.items())))
        else:
            lines.append("No spraying selected.")
    return lines


def _flows(stage, show_source: bool) -> str:
    if stage.recipe.id == 0 and not stage.outputs:
        line = f"Consume: {_rates(stage.inputs, stage.cycles)}"
        if stage.spray and stage.spray_rate:
            effect = 'speedup' if stage.recipe.kind == 'ejector' else 'extra hashes'
            line += f"; {effect}, {stage.spray_rate} proliferator/min"
            if show_source:
                line += f" via {stage.spray.delivery}"
            coated = [ITEMS[i] for i in stage.inputs if stage.spray.coats(stage.recipe, i, demand=True)]
            if coated:
                line += f"; coat inputs: {', '.join(coated)}"
        return line
    if stage.recipe.kind == "receiver" and not stage.inputs:
        line = f"Dyson Sphere -> {_rates(stage.outputs, stage.cycles)}"
    else:
        line = f"{_rates(stage.inputs, stage.cycles)} -> {_rates(stage.outputs, stage.cycles)}"
    if stage.feedback or stage.recipe.kind == 'fractionator':
        line = "Net: " + line
    if stage.spray:
        if not stage.spray_rate:
            return line + f"; inherited {stage.spray.mode} from coated inputs (no local spray)"
        effect = "no machine boost" if stage.spray.mode == "off" else stage.spray.mode
        line += f"; {effect}, {stage.spray_rate} proliferator/min"
        if show_source:
            line += f" via {stage.spray.delivery}"
        for direction, amounts in (("inputs", stage.gross_inputs), ("outputs", stage.outputs)):
            coated = [ITEMS[i] for i in amounts if stage.spray.coats(stage.recipe, i, demand=direction == "inputs")]
            if coated:
                line += f"; coat {direction}: {', '.join(coated)}"
    return line


def _feedback_lines(result, module, index) -> list[str]:
    """Keep net, gross and one-time quantities distinct for each refinery stamp."""
    stage, arms = module.stage, module.array_lines
    loop, cycles = stage.feedback, stage.cycles
    item = ITEMS[loop.item]
    lines = [
        f"   Gross machine flow: {_rates(stage.gross_inputs, cycles)} -> {_rates(stage.gross_outputs, cycles)}",
        f"   Priority return: {item} {loop.returned * cycles}/min recycled; "
        f"only overflow ({loop.net * cycles}/min) exported.",
        f"   Startup ({result.startup}): {arms} independent loop(s) per stamp. "
        f"Minimum {loop.seed} {item} per loop to start one refinery.",
        f"   Recommend {module.seed // arms} {item} per loop ({module.seed} per stamp) "
        "for one batch in each refinery. Allow extra for belt buffers.",
    ]
    if result.startup == "manual":
        lines.append("   Hand-load each refinery's recycle input, or place the seed on each return belt "
                     "before its coater if fitted.")
    elif result.startup == "belt":
        lines.append("   Pulse the labeled startup belt on each loop once. Remove the temporary feed "
                     "as soon as the return starts circulating.")
    else:
        for hub in result.station_flow.hubs:
            if hub.module != index:
                continue
            slots = [str(p.slot) for p in hub.ports if p.role == "startup" and p.item == loop.item]
            if slots:
                lines.append(f"   {hub.kind.upper()} {hub.number}: {item} startup output ports "
                             f"(numbered 0-11): {', '.join(slots)}.")
        lines.append(f"   Hand-fill the {item} supply slot or temporarily request a batch, then restore "
                     "Supply. Prime one startup port at a time and verify each loop circulates. On every "
                     "stamp, clear the output filters on the listed startup ports or remove their first "
                     "belt segments. Keep the normal returns connected.")
    return lines


def _placement(result: Result, combined: bool) -> list[str]:
    if result.latitude is not None:
        lat = result.latitude
        target = "the packed factory" if combined else "each stamp"
        return [f"Latitude requested {float(lat.requested):+g}°, snapped to {float(lat.degrees):+g}° "
                f"(row {lat.row:+d}, {lat.segments} segments; band rows {lat.min_row}..{lat.max_row}).",
                f"Place the cursor of {target} on that row, east-west as exported; do not cross a tropic."]
    cap = result.polar
    if cap is not None:
        side = cap.hemisphere
        opposite, corner = ("south", "southwest") if side == "north" else ("north", "northwest")
        lines = [
            f"Polar cap: {side}, {len(result.placements)} concentric ring{'s' if len(result.placements) != 1 else ''} "
            f"({float(cap.min_latitude):g}°..{float(cap.max_latitude):g}°).",
            f"Place the {corner} cursor corner on row {cap.cursor_row:+d} ({float(cap.cursor_latitude):+g}°) "
            "at a major meridian. Keep the exported orientation; do not cross a tropic.",
        ]
        by_band = {p.band: p for p in result.placements}
        for i, band in enumerate(cap.bands):
            ring = by_band.get(i)
            usage = "empty"
            if ring is not None:
                units = f"{ring.row.counts[2311]} ejectors" if result.sail else f"{ring.receivers} receivers"
                usage = f"{units}, {len(ring.row.buildings)} buildings"
            lines.append(f"  Band {band.index} ({band.segments} segments, rows {band.min_row}..{band.max_row}, "
                         f"{band.cells} x {band.height} cells): {usage}")
        lines.append(f"Generate --hemisphere {opposite} separately for the opposite pole.")
        return lines
    sector = result.pizza
    if sector is None:
        return []
    n, side = sector.slices, sector.hemisphere
    opposite, corner = ("south", "southwest") if side == "north" else ("north", "northwest")
    lines = [
        f"Pizza: {side}, {n} slices per hemisphere ({float(sector.angle):g}° each), "
        f"equator to {float(sector.max_latitude):g}°. Rates, costs, supplies and limits are per slice.",
        f"Place the {corner} cursor corner on the equator at a shared major meridian (e.g. 0° longitude). "
        f"Keep the exported orientation; step east {sector.bands[0].width} equatorial cells per copy "
        "(share the boundary meridian).",
    ]
    for band in sector.bands:
        stamps = [p for p in result.placements if p.band == band.index]
        count = len(stamps)
        usage = "empty"
        if stamps:
            area = sum((r - l) * (t - b) for l, b, r, t in (p.bounds for p in stamps))
            buildings = sum(len(p.row.buildings) for p in stamps)
            usage = (f"{count} stamp{'s' if count > 1 else ''}, {buildings} buildings, "
                     f"{area} cells in bounding boxes")
        lines.append(f"  {band.segments} segments, rows {band.min_row}..{band.max_row}, "
                     f"{band.width} x {band.height} cells: {usage}")
    sci = result.science
    if sci is not None:
        lines.extend([
            f"Hemisphere ({n} copies): {result.hemisphere_rate}/min "
            f"({n * sci.hash_rate} effective Hash/min, {n * sci.hash_per_sec} Hash/s), "
            f"{n * result.stations} stations, {n * result.buildings} buildings, {n * result.power_kw} kW.",
            f"Planet if both hemispheres match ({2 * n} copies): {result.planet_rate}/min "
            f"({2 * n * sci.hash_rate} effective Hash/min, {2 * n * sci.hash_per_sec} Hash/s), "
            f"{2 * n * result.stations} stations, {2 * n * result.buildings} buildings, "
            f"{2 * n * result.power_kw} kW.",
        ])
    else:
        lines.extend([
            f"Hemisphere ({n} copies): {result.hemisphere_rate}/min, {n * result.stations} stations, "
            f"{n * result.buildings} buildings, {n * result.power_kw} kW.",
            f"Planet if both hemispheres match ({2 * n} copies): {result.planet_rate}/min, "
            f"{2 * n * result.stations} stations, {2 * n * result.buildings} buildings, {2 * n * result.power_kw} kW.",
        ])
    lines.extend([
        f"Generate --hemisphere {opposite} separately; verify its rate and costs before scaling up.",
        "Packing is bounded; unfilled bands do not imply more production would fit.",
    ])
    return lines


def _repeat_instructions(result: Result, combined: bool) -> list[str]:
    """Distinguish one exported design from the copies required by the plan."""
    if result.pizza or result.polar or not any(m.repeat > 1 for m in result.modules):
        return []
    copies = sum(m.repeat for m in result.modules)
    if combined:
        return [f"Combined blueprint: paste once. All {copies} module copies are included."]
    lines = []
    for i, module in enumerate(result.modules, 1):
        if module.repeat == 1:
            continue
        stage = module.stage
        if result.science:
            label, units = 'matrix consumption per type', 1
        elif result.sail:
            label, units = 'nominal Solar Sail launches', 1
        elif result.discharge_mw:
            label, units = 'discharged cells', 1
        else:
            label, units = ITEMS[module.icon], stage.outputs[module.icon]
        # Shared stamp capacities are already measured in terminal products.
        capacity = module.row.capacity * (1 if module.parts else units)
        planned = stage.cycles * units / module.repeat
        design = 'this blueprint' if len(result.modules) == 1 else f'blueprint {i}'
        lines.append(f"Paste {design} {module.repeat} times. Per paste: {label} {planned}/min planned, "
                     f"{capacity}/min capacity.")
    note = "Output and build totals include all copies."
    if result.station != 'none' and (result.research.limit is None or result.buildings <= result.research.limit):
        note += " Add --combine to try a single paste."
    return [*lines, note]


def report(result: Result | solar.Solar, combined: bool = False, *, packed=None) -> str:
    """Quantities and flows are totals across all stamp repetitions."""
    if isinstance(result, solar.Solar):
        return solar.report(result)
    mode = result.station.upper() if result.station != "none" else "belt-only"
    u = result.research.upgrades
    sci = result.science
    ph = result.photons
    sail = result.sail
    special = sci is not None or ph is not None or sail is not None
    area = "nominal repeat-pitch cells" if result.pizza else "grid cells"
    if result.discharge_mw:
        balanced = result.exchanger_mode == 'balanced'
        title = 'Balanced Energy Exchangers' if balanced else 'Accumulator discharge'
        header = [f'{title}: {result.discharge_mw} MW gross | {result.optimize} | {mode}',
                  f'Sustained discharge capacity: {result.discharge_capacity_mw} MW. '
                  f'At the design load: {result.rate} full cells/min in, {result.rate} empty cells/min out '
                  f'({ACCUMULATOR_MJ} MJ per cell).',
                  'Sizing is not a throttle. The kW total covers auxiliary equipment and standby only.',
                  'Provide startup power for logistics and sorters, or load a discharger manually.']
        if balanced:
            header.append('Put both banks on the same grid. Recharging absorbs surplus; net imports cover '
                          'the grid deficit after startup. Both banks can run at full rate even at zero deficit.')
        else:
            header.append('Discharge takes priority over ordinary generation. Use --balanced for backup power.')
        spray = result.modules[0].stage.spray
        if spray and spray.precoated:
            header.append(f'All imported full Accumulators must already carry {ITEMS[spray.item]}; no local coater.')
    elif sail is not None:
        orbit = 'Auto Orbit' if sail.orbit == 'auto' else f'swarm orbit {sail.orbit}'
        header = [
            f"Solar Sail launch: {result.rate}/min nominal | {result.optimize} | {mode} | {orbit}",
            f"{sail.ejectors} x EM-Rail Ejector ({sail.rate_per_ejector}/min each); "
            f"installed capacity {sail.capacity}/min with clear line of sight.",
        ]
    elif sci is not None:
        names = ", ".join(ITEMS[i] for i in sci.matrices)
        each = " each" if len(sci.matrices) > 1 else ""
        header = [
            f"Research: {names} {result.rate}/min{each} | {result.optimize} | {mode}",
            f"Science: Research Speed L{sci.research_speed}, {sci.hashes_per_matrix} hashes/matrix; "
            f"base {sci.base_hash_rate} Hash/min ({sci.base_hash_per_sec} Hash/s), "
            f"effective {sci.hash_rate} Hash/min ({sci.hash_per_sec} Hash/s)",
        ]
    elif ph is not None:
        lens_desc = f"{ITEMS[ph.lens_item]} ({ph.lens_rate}/min)" if ph.lens_item else "none"
        header = [
            f"Output: {ITEMS[result.product]} {result.rate}/min | {result.optimize} | {mode}",
            f"Photons: {ph.receivers} x Ray Receiver ({ph.rate_per_receiver}/min each), lenses: {lens_desc}; "
            f"Dyson Sphere: {ph.dyson_mw} MW received ({ph.dyson_mw_per_receiver} MW/receiver at 100% continuous "
            "receiving; Dyson request is higher when Ray Transmission Efficiency < 100%)",
        ]
    else:
        header = [f"Output: {ITEMS[result.product]} {result.rate}/min | {result.optimize} | {mode}"]
    footprint = result.footprint
    routed = any(m.design in ('belt', 'linked-box') for m in result.modules)
    if combined and (result.station == 'box' or routed):
        if packed is None:
            packed = result._packed_buildings()
        _, _, w, h = bounds(packed)
        header.append(f'Combined selection: {w} x {h} grid cells. '
                      f'Separate repeat pitches total {footprint} cells before packing.')
        footprint = w * h
    if len(result.plan.stages) > 1:
        made = {item for stage in result.plan.stages for item in stage.outputs}
        used = {item for stage in result.plan.stages for item in stage.inputs}
        linked = {item for m in result.modules for item in m.belt_items}
        direct = {item for m in result.modules if m.design == 'shared' for s in m.stages[:-1] for item in s.outputs}
        rest = (made & used) - linked - direct
        via = 'box' if result.station == 'box' or result.intermediates == 'box' else (
            'exposed belt ends' if result.station == 'none' else result.station.upper())
        methods = [f'{len(linked)} item types by belt', f'{len(rest)} by {via}']
        if direct:
            methods.append(f'{len(direct)} by direct sorter')
        header.append(f'Intermediate transport ({result.intermediates}): ' + ', '.join(methods) + '.')
        if rest:
            label = 'Intermediate boxes' if via == 'box' else f'Intermediates via {via}'
            header.append(label + ': ' + ', '.join(ITEMS[i] for i in sorted(rest)))
    if result.charging_mw:
        header.append(f'Accumulator charging: {result.charging_mw} MW of grid surplus at the planned rate '
                      f'({ACCUMULATOR_MJ} MJ per full cell). The kW total includes peak exchanger draw.')
    if any(s.recipe.kind == 'fractionator' for s in result.plan.stages):
        header.append('Fractionation rates are expected averages, not guaranteed production. '
                      'Allow extra Hydrogen for initial loop filling and keep Deuterium outlets clear.')
    lines = [
        *header,
        *_repeat_instructions(result, combined),
        f"Upgrades: Pile Sorter L{u.pile_sorter}, station stacking L{u.station_stacking}, "
        f"Vertical Construction L{u.vertical_construction} (lab height cap {result.max_lab_height})",
        f"External inputs: {_rates(result.plan.imports)}" + (' at design load' if result.discharge_mw else ''),
        *([] if special else [f"Surplus to remove: {_rates(result.plan.surplus)}"]),
        f"Total: {result.buildings} buildings, {footprint} {area}, "
        f"{result.power_kw} kW (active equipment + station/distributor standby)",
        f"Build list: {_items(result.counts)}",
        *_placement(result, combined),
        *_search_summary(result),
    ]
    seeds = result.seeds
    if seeds:
        lines.append(f"One-time startup stock for all placements (not a steady import): {_items(seeds)}")
    capped = result.max_stations is not None or result.pizza is not None or result.polar is not None
    exchange_hub = result.exchanger_mode and result.station in ('ils', 'pls')
    if capped or result.warpers != "none" or seeds or exchange_hub or routed or (special and result.station != 'none'):
        from . import station_flow

        lines.extend(station_flow.lines(result))
        rank_services = result.rank_warpers
        if rank_services:
            hubs = result.station_flow.hubs
            stored, boxes, exposed = (sum(h.repeat for h in hubs if h.warpers == method)
                                      for method in ("ils", "box", "belt"))
            lines.append(f"Automatic warper feeds (including repeats): regular storage {stored}, "
                         f"requester boxes {boxes}, exposed belts {exposed}.")
            services = "spray and warper feeds together" if result.auto_feeds else "warper feeds"
            lines.append("Maximize net throughput first. At equal rates, minimize manual hookups "
                         f"for automatic {services}.")
        if (capped or rank_services) and result.optimize == "throughput":
            feeds = result.auto_feeds
            cost = "footprint, then total buildings" if capped else "total buildings"
            if feeds:
                lines.append(f"Automatic spray feeds (including repeats): reused production hubs {feeds.reused}, "
                             f"requester boxes {feeds.boxes}, dedicated spray hubs {feeds.dedicated}, "
                             f"exposed belts {feeds.exposed}.")
                last = (", then exposed belt"
                        if result.max_stations is not None and not result.pizza and not result.polar else "")
                order = "Spray ties prefer" if rank_services else "Maximize net throughput first. Ties prefer"
                if not capped:
                    order = "Where ILS slots compete, spray ties prefer"
                lines.append(f"{order} reuse, then box, then dedicated station{last}. "
                             f"Remaining ties minimize {cost}.")
            else:
                ties = "Remaining" if rank_services else "Equal-throughput"
                lines.append(f"{ties} ties minimize {cost}.")
    linked_factory = result.station == 'box' and any(m.belt_items for m in result.modules)
    if result.compaction:
        changed = sum(c.changed for c in result.compaction)
        action = 'tightened' if result.station == 'box' else 'folded'
        scope = 'before belt routing' if linked_factory else 'before packing'
        lines.append(f"Compact pass ({result.compaction[0].preference}): "
                     f"{changed}/{len(result.compaction)} module designs {action}. "
                     f"Metrics per stamp {scope}; rates unchanged.")
    if result.pizza is not None:
        lines.append("One paste per slice. Included modules:")
    elif result.polar is not None:
        lines.append("One paste for the polar cap. Included rings:")
    else:
        lines.append("Paste once. Included modules:" if combined else "Stamp each module as indicated, suppliers first:")
    for i, m in enumerate(result.modules, 1):
        pitch = f"{len(m.row.buildings)} buildings"
        if result.pizza is None and result.polar is None:
            pitch += f", {m.row.width} x {m.row.height} grid pitch"
        if m.parts:
            label = ('Belt-connected factory' if m.belt_items else 'Box-connected factory'
                     if m.design == 'linked-box' else 'Shared factory')
            lines.append(f"{i}. {label}: {m.repeat} stamp(s), each {pitch}; "
                         f"{ITEMS[m.icon]} capacity {m.row.capacity * m.repeat}/min")
            if m.belt_items:
                lines.append('   Internal belts: ' + ', '.join(ITEMS[item] for item in m.belt_items))
            for stage, part in zip(m.stages, m.parts, strict=True):
                tag = 'Charge mode' if stage.recipe.kind == 'exchanger' else f'recipe {stage.recipe.id}'
                lines.append(f"   {stage.recipe.name} ({tag}): "
                             f"{part.count} x {ITEMS[part.machine.id]}, {ITEMS[part.sorter.id]}")
                lines.append(f"   {_flows(stage, capped)}")
                if stage.recipe.kind == 'exchanger':
                    lines.append(f'   Charging stores {stage.cycles * ACCUMULATOR_MJ / 60} MW of grid surplus.')
                elif summary := capacity_report.benefit(stage):
                    lines.append(f"   {summary}")
        else:
            recipe, cycles = m.stage.recipe, m.stage.cycles
            if ph is not None:
                req_rate = cycles * recipe.outputs[1208]
                cap_rate = m.row.capacity * recipe.outputs[1208] * m.repeat
                lines.extend([
                    f"{i}. {recipe.name} (photon generation): {m.repeat} {m.design} stamp(s), each with "
                    f"{m.count} x {ITEMS[m.machine.id]}, {pitch}",
                    f"   {ITEMS[m.belt.id]}, {ITEMS[m.sorter.id]}; "
                    f"{req_rate}/min required, {cap_rate}/min capacity",
                    f"   {_flows(m.stage, capped)}",
                ])
            else:
                tag = "sail mode" if sail else "research mode" if sci is not None else f"recipe {recipe.id}"
                unit_label = " conversions/min" if m.fractionation else "/min" if sci or sail else " cycles/min"
                if recipe.kind == 'exchanger':
                    tag = {'discharger': 'Discharge mode', 'balanced': 'Balanced mode'}.get(m.design, 'Charge mode')
                    unit_label = ' cells/min'
                sorter_name = 'no sorters' if m.fractionation and not m.row.counts.get(m.sorter.id) else ITEMS[m.sorter.id]
                transport = f"{ITEMS[m.belt.id]}, {sorter_name}"
                lines.extend([
                    f"{i}. {recipe.name} ({tag}): {m.repeat} {m.design} stamp(s), each with "
                    f"{m.count} x {ITEMS[m.machine.id]}, {pitch}",
                    f"   {transport}; {cycles}{unit_label} required, {m.row.capacity * m.repeat} capacity",
                    f"   {_flows(m.stage, capped)}",
                ])
                lines.extend(f"   {line}" for line in capacity_report.lines(m, result))
        if result.compaction and m.design not in ('belt', 'linked-box'):
            index = result.plan.stages.index(m.stage) if linked_factory else i - 1
            c = result.compaction[index]
            old, new = c.before, c.after
            lines.append(f"   Compact: {c.reason} ({c.tested} tried); tight selection "
                         f"{old.width} x {old.height} -> {new.width} x {new.height}; "
                         f"empty ground cells {old.empty} -> {new.empty}; "
                         f"width-height gap {old.imbalance} -> {new.imbalance}")
        if m.fold_center is not None:
            center = m.fold_center
            site = "the equator (row 0)" if center.row == 0 else f"row {center.row:+d} ({float(center.degrees):+g}°)"
            lines.append(f"   Tall collider fold: place the paste cursor exactly on {site}. "
                         "Repeat east-west only; do not rotate or shift north/south.")
        dual_lab = m.array_lines and m.stage.recipe.id == 75
        if m.stage.feedback:
            lines.extend(_feedback_lines(result, m, i))
        elif dual_lab:
            lines.append(f"   {m.array_lines} Universe Matrix banks sharing two production stations; "
                         "six input belts and one return per bank")
        elif m.fractionation:
            f = m.fractionation
            if f.loop == 'opposed':
                lines.append(f"   Opposing rows: {(m.count + 1) // 2} north, {m.count // 2} south. "
                             f"Fresh Hydrogen feeds: {f.feeds}. One elevated belt supplies the priority returns. "
                             "Two belts collect Deuterium.")
                if f.loop_stack > 1:
                    lines.append(f"   Automatic Pilers per stamp: {f.feed_pilers} on fresh supply, "
                                 f"{m.count} on returns. Keep the fresh feeds stocked during startup.")
            else:
                loops = m.array_lines if f.loop == 'shared' else m.count
                lines.append(f"   {f.loop.capitalize()} Hydrogen loops: {loops} per stamp, "
                             f"{m.count // loops} Fractionator(s) per loop. Fresh Hydrogen replaces conversions only.")
        elif m.stage.recipe.kind == 'exchanger' and not m.parts:
            if m.design == 'balanced':
                lines.append(f'   {m.count // 2} discharge + {m.count // 2} charge per stamp, '
                             f'{m.array_lines} priority loop(s). Empty cells feed chargers before export; '
                             'recharged cells feed dischargers before imports.')
                lines.append('   Supply full cells for startup and leave space for empty-cell overflow.')
            elif m.design == 'discharger':
                lines.append(f'   {m.array_lines} discharge line(s) per stamp. Supply full Accumulators and '
                             'keep the empty-cell returns clear.')
            else:
                lines.append(f'   {m.array_lines} charging line(s) per stamp. Supply empty Accumulators and '
                             'keep the full-cell returns clear.')
        elif m.array_lines and result.station == 'box' and m.machine.kind == 'smelter':
            item, = m.stage.inputs
            feeds = sum(b.item == 2107 and b.filter_id == item and b.params[1] == 2 for b in m.row.buildings)
            supply = (f'one {ITEMS[item]} requester feeds both rows on a single belt' if feeds == 1 else
                      f'{feeds} independent {ITEMS[item]} feeds per stamp')
            lines.append(f'   Two opposing smelter rows share one {ITEMS[m.icon]} output belt; {supply}.')
        elif m.array_lines:
            kind_label = "sail feed" if sail else "research" if sci else "photon return" if ph else "production"
            if m.array_lines == 1 and sail:
                lines.append("   1 sail feed line per hub")
            else:
                lines.append(f"   {m.array_lines} parallel {kind_label} lines per hub")
        if m.lab_layers:
            if dual_lab or sci is not None:
                heights = ", ".join(f"{m.lab_layers.count(h)} at height {h}" for h in sorted(set(m.lab_layers)))
                noun = "tower" if len(m.lab_layers) == 1 else "towers"
                lines.append(f"   {len(m.lab_layers)} lab {noun} ({heights}); sorters on ground labs only")
            else:
                lines.append(f"   Lab heights: {', '.join(map(str, m.lab_layers))}; sorters on ground labs only")
        if result.station == 'box' or m.design == 'linked-box':
            on_splitter = any(b.item == 2101 and b.input >= 0 and m.row.buildings[b.input].item == 2020
                              for b in m.row.buildings)
            connection = 'Splitters under depots' if on_splitter else ITEMS[m.sorter.id]
            if not m.parts:
                lines.append(f"   Box transfers: {connection}")
            else:
                exits = Counter(b.input for b in m.row.buildings if b.item == m.belt.id or 2011 <= b.item <= 2014)
                for b in m.row.buildings:
                    if b.item == 2107 and b.params[1] == 2:
                        base = m.row.buildings[b.input].input
                        lanes = exits[base if base >= 0 else b.input]
                        if lanes > 1:
                            lines.append(f'   Shared requester: {ITEMS[b.filter_id]} feeds {lanes} cargo belts.')
            for role, label in ((2, 'Request'), (1, 'Supply')):
                boxes = Counter(b.filter_id for b in m.row.buildings if b.item == 2107 and b.params[1] == role)
                if boxes:
                    names = (f'{n} × {ITEMS[i]}' if n > 1 else ITEMS[i] for i, n in boxes.items())
                    lines.append(f"   {label} boxes: {', '.join(names)}")
        incoming = u.lane_stack(m.sorter, result.station, True)
        if m.belt_items:
            lines.append(f'   Connected with {ITEMS[m.belt.id]}; keep each intermediate belt clear.')
        elif m.design == 'linked-box':
            lines.append('   Keep intermediate distributors within bot range.')
        elif m.fractionation:
            f = m.fractionation
            lines.append(f"   Stacks: fresh Hydrogen {f.inlet_stack}, loop target {f.loop_stack}, "
                         f"Deuterium collection {f.output_stack}.")
        elif m.stage.recipe.kind == 'exchanger':
            lines.append(f'   Belt limits: input stacks {incoming}, output stacks 1 (direct exchanger ports).')
        elif sci or sail:
            lines.append(f"   Belt limits: input stacks {incoming} items (no outputs)")
        elif ph is not None:
            if ph.lens_item is not None:
                lines.append(f"   Belt limits: lens input stacks {incoming} items, "
                             "photon output stacks 1 item (unstacked port 0)")
            else:
                lines.append("   Belt limits: photon output stacks 1 item (unstacked port 0)")
        else:
            outgoing = u.lane_stack(m.sorter, result.station, False)
            lines.append(f"   Belt limits: input stacks {incoming}, output stacks {outgoing} items")
        if (not combined or result.station == 'none') and m.row.ports:
            x, y, _, _ = bounds(m.row.buildings)
            if x or y:
                lines.append(f"   Ports in tile coordinates; selection SW at tile offset ({x},{y}).")
            lines.extend(f"   {port}" for port in m.row.ports)
    if combined and result.station != 'none' and any(m.row.ports for m in result.modules):
        from .packing import packed_ports

        if packed is None:
            packed = result._packed_buildings()
        lines.extend(packed_ports(result.modules, result.research.limit, buildings=packed))
    if (result.latitude is None and result.pizza is None and result.polar is None
            and not any(m.fold_center for m in result.modules)):
        if special:
            lines.append("Center near the equator, rows east-west. Offline geometry checks only; "
                         "check the paste preview on clear terrain and connect each module to power.")
        else:
            lines.append("Center near the equator, rows east-west. Connect each module to power and remove surplus.")
    else:
        tail = ("Connect each module to power." if special
                else "Connect each module to power and remove surplus.")
        lines.append(f"Offline geometry checks only. Check the paste preview on clear terrain. {tail}")
    if sci is not None:
        lines.append("Research-mode labs run at 1x speed for both Matrix Lab and Self-evolution Lab; "
                     "proliferation adds extra hashes, not speed.")
    if sail:
        lines.append("Supply Solar Sails and set up the target swarm orbit(s) in the Dyson Sphere editor. "
                     "Actual launches depend on orbital visibility and 5°–60° firing pitch; uptime is not simulated.")
    if ph is not None:
        lines.append("Ray Receivers draw 0 kW from the power grid and require a Dyson Sphere or swarm "
                     "with continuous line of sight.")
    if result.station == "none":
        if routed:
            lines.append('Connect the labeled external belt ends. Intermediate transfers are included in each stamp.')
        else:
            lines.append("Manually route all labeled belt ends, including any exposed intermediates.")
    elif result.station == "box":
        lines.append("Keep supplying and requesting distributors in bot range on the same planet. "
                     "Rates include box transfer and belt limits, not bot travel or charging.")
    if seeds:
        lines.append("Prime each loop separately; never leave a continuous seed supply connected.")
    counts = result.counts
    if counts[2103] or counts[2104]:
        lines.append("Keep logistics drones in inventory for station auto-replenishment. Supply the requested items.")
    if counts[2104]:
        lines.append("Local and remote trade enabled. Keep logistics vessels in inventory for ILS "
                     "auto-replenishment and supply warpers as needed.")
    if counts[2107]:
        if result.icarus_delivery:
            lines.append('Boxes provide to and collect from Icarus using your inventory logistics settings.')
        else:
            lines.append('Icarus delivery disabled; boxes only exchange items with other distributors.')
        lines.append("Keep logistics bots in inventory for distributor auto-replenishment.")
    chargers = ((2103, "PLS"), (2104, "ILS"), (2107, "distributor"))
    limits = [f"{label} {MAX_CHARGE_MW[item]} MW" for item, label in chargers if counts[item]]
    if limits:
        label = 'Logistics charging limits' if result.exchanger_mode else 'Charging limits'
        lines.append(f"{label} per building: {', '.join(limits)}. "
                     "Actual draw varies and is excluded from the kW total.")
    sources = {s.spray.delivery for s in result.plan.stages if s.spray_rate}
    if "box" in sources:
        lines.append("Set up an in-range proliferator provider.")
    if counts[2107] and any(b.item == 2107 and b.filter_id == 1210 and b.params[1] == 2
                            for m in result.modules for b in m.row.buildings):
        lines.append("Set up an in-range Space Warper provider.")
    if "belt" in sources:
        lines.append("Feed the exposed spray belt(s) from the north.")
    if result.spray_rate and result.policy.self_spray:
        lines.append("Allow the self-spray loop to prime before expecting steady-state rates.")
    return "\n".join(lines)


def _solar_command(args, research):
    if args.product or args.science or args.sail or args.list or args.export_research:
        raise ValueError('--solar takes no product and cannot be combined with --science, --sail or catalog queries')
    if args.rate is not None:
        raise ValueError('--solar places panels, not items/min; use --panels or --budget instead of --rate')
    if args.pizza or args.slices is not None or args.compact is True:
        raise ValueError('--solar uses connected rings, not --pizza, --slices or --compact; try --dense')
    if (args.station not in ('auto', 'none') or args.max_stations is not None or args.warpers != 'none'
            or args.proliferator or args.spray_recipes or args.spray_delivery != 'auto' or args.self_spray
            or args.spray_mode != DEFAULT_SPRAY_MODE or args.spray_target != 'both' or not args.icarus_delivery
            or args.inputs != 'direct' or args.imports or args.supply or args.recipe or args.startup
            or args.intermediates != 'auto' or args.fractionator_loop != 'auto' or args.charge_power is not None
            or args.lenses != 'auto' or args.use or args.cap or args.max_lab_height is not None
            or args.search != DEFAULT_SEARCH):
        raise ValueError('--solar does not use manufacturing, logistics, spray or equipment options')
    site = solar.generate_solar(research=research, polar=args.polar, hemisphere=args.hemisphere,
                                polar_edge=args.polar_edge, latitude=args.latitude, latitude_band=args.latitude_band,
                                panels=args.panels, budget=args.budget, optimize=args.optimize,
                                dense=args.compact == 'dense', search_budget=args.search_budget,
                                solar_efficiency=args.solar_efficiency if args.solar_efficiency is not None else 100,
                                axial_tilt=args.axial_tilt if args.axial_tilt is not None else 0,
                                day_length=args.day_length)
    text = site.combined_blueprint() if args.format != 'report' else None
    if args.format != 'blueprints':
        print(solar.report(site), file=sys.stderr)
    if text is not None:
        print(text)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.optimize is None:
            args.optimize = 'footprint' if args.solar else 'buildings'
        if not args.solar and (args.equator or args.latitude_band is not None or args.optimize not in OBJECTIVES
                               or any(v is not None for v in (args.panels, args.polar_edge, args.solar_efficiency,
                                                             args.axial_tilt, args.day_length))):
            parser.error('solar placement and generation options require --solar')
        if args.discharge_power is not None and args.exchanger is None:
            args.exchanger = 'discharge'
        if args.precoated_cells and not args.exchanger:
            parser.error('--precoated-cells requires discharge or balanced mode')
        if args.exchanger:
            if args.science or args.list or args.export_research or args.sail or args.solar:
                parser.error('Energy Exchanger modes require a standalone Accumulator operation')
            if args.product is None:
                args.product = charging.FULL if args.exchanger == 'charge' else charging.EMPTY
        if args.intermediates != 'auto' and (args.science or args.list or args.export_research or args.sail):
            parser.error('--intermediates requires a manufacturing graph')
        if args.charge_power is not None and (args.science or args.list or args.export_research or args.sail):
            parser.error('--charge-power requires an active Accumulator charging stage')
        if args.fractionator_loop != 'auto' and (args.science or args.list or args.export_research or args.sail):
            parser.error('--fractionator-loop requires a production graph with Deuterium')
        if args.orbit is not None and not args.sail:
            parser.error("--orbit requires --sail")
        if args.sail and (args.science or args.product or args.list or args.export_research or args.startup):
            parser.error("--sail takes no product and cannot be combined with --science, --list, "
                         "--export-research or --startup")
        if not args.science and (args.matrices or args.research_speed is not None or args.hashes_per_matrix is not None):
            parser.error("--matrix, --research-speed and --hashes-per-matrix require --science")
        if args.science and (args.list or args.export_research):
            parser.error("--science cannot be combined with --list or --export-research")
        if args.startup and (args.list or args.export_research):
            parser.error("--startup applies only when generating a feedback blueprint")
        if (args.list or args.export_research) and (args.latitude is not None or args.pizza or args.polar
                                                   or args.slices is not None or args.hemisphere
                                                   or args.lenses != "auto"):
            parser.error("placement and lens options apply only when generating a factory")
        if args.save:
            research = load_save_research(args.save)
        elif args.research_file:
            research = loads_research(args.research_file.read_text(encoding="utf-8"))
        else:
            research = RESEARCH[args.research]
        research = research.with_technologies(*args.unlock_tech).without_technologies(*args.lock_tech)
        research = resolve_research(research, mass_construction=args.mass_construction,
                                    pile_sorter_level=args.pile_sorter_level, station_stacking=args.station_stacking,
                                    vertical_construction=args.vertical_construction)
        if args.solar:
            return _solar_command(args, research)
        if args.export_research:
            if args.product:
                parser.error("omit the product when using --export-research")
            print(dumps_research(research))
            return 0
        if args.list:
            _listing(args.list, research)
            return 0
        if args.science:
            if args.product:
                parser.error("omit the positional product when using --science; select matrices with --matrix")
            if args.inputs != "direct":
                parser.error("--inputs does not apply to --science")
            if args.imports:
                parser.error("--import does not apply to --science")
            if args.recipe:
                parser.error("--recipe does not apply to --science")
            if args.startup:
                parser.error("--startup does not apply to --science")
            if args.spray_recipes:
                parser.error("--spray-recipe does not apply to --science")
            if args.polar or args.lenses != "auto":
                parser.error("--polar and --lenses apply only to Critical Photon generation, not --science")
            result = generate_science(
                args.matrices or None, args.rate, research=research,
                research_speed=args.research_speed,
                hashes_per_matrix=900 if args.hashes_per_matrix is None else args.hashes_per_matrix,
                icarus_delivery=args.icarus_delivery,
                station=args.station, optimize=args.optimize, budget=args.budget,
                max_stations=args.max_stations, warpers=args.warpers,
                supply=_mapping(args.supply, "--supply", str),
                use=args.use, caps=args.cap, max_lab_height=args.max_lab_height,
                proliferator=args.proliferator, spray_target=args.spray_target,
                spray_mode=args.spray_mode, spray_delivery=args.spray_delivery,
                self_spray=args.self_spray, search=args.search, search_budget=args.search_budget,
                compact=args.compact, latitude=args.latitude, pizza=args.pizza,
                slices=args.slices, hemisphere=args.hemisphere,
            )
        else:
            if not args.product and not args.sail:
                parser.error("provide an output product or use --list, --solar, --sail or --science")
            depth = int(args.inputs) if args.inputs.isdecimal() else args.inputs
            orbit = 'auto' if args.orbit == 'auto' else int(args.orbit or 1)
            result = generate(
                'Solar Sail' if args.sail else args.product, args.rate,
                sail_orbit=orbit if args.sail else None, research=research, inputs=depth, station=args.station,
                startup=args.startup or "manual", icarus_delivery=args.icarus_delivery,
                intermediates=args.intermediates,
                optimize=args.optimize, budget=args.budget, max_stations=args.max_stations,
                warpers=args.warpers, imports=args.imports,
                supply=_mapping(args.supply, "--supply", str), recipes=_mapping(args.recipe, "--recipe", int),
                use=args.use, caps=args.cap, max_lab_height=args.max_lab_height,
                proliferator=args.proliferator, spray_target=args.spray_target,
                spray_mode=args.spray_mode, spray_delivery=args.spray_delivery,
                spray_recipes=args.spray_recipes, self_spray=args.self_spray,
                search=args.search, search_budget=args.search_budget, compact=args.compact,
                latitude=args.latitude, pizza=args.pizza, slices=args.slices, hemisphere=args.hemisphere,
                lenses=args.lenses, polar=args.polar, fractionator_loop=args.fractionator_loop,
                charge_power=args.charge_power, discharge_power=args.discharge_power, exchanger=args.exchanger,
                precoated_cells=args.precoated_cells,
            )
            if args.startup and not result.seeds:
                parser.error("--startup requires a running feedback recipe selected with --recipe")
        strings = []
        packed = None
        if args.combine or args.pizza or args.polar:
            text, packed = result._combined_export()
            strings = [text]
        elif args.format != "report":
            strings = [module.blueprint for module in result.modules]
        if args.format != "blueprints":
            print(report(result, args.combine, packed=packed), file=sys.stderr)
        if args.format != "report":
            for text in strings:
                print(text)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 0
