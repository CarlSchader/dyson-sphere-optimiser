"""Command line and human-readable production report."""

import argparse
from collections.abc import Sequence

from .catalog import (
    ITEMS, MACHINES, MASS_LIMITS, RECIPES, RESEARCH, TECH_IDS, TECHNOLOGIES, item_id,
)
from .optimizer import OBJECTIVES, STATIONS, Result, generate


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dsp-opt",
        description="Optimize vanilla DSP production rows and print pasteable blueprints.",
        epilog='Example: dsp-opt "Circuit Board" --rate 120 --inputs raw --station ils',
    )
    p.add_argument("product", nargs="?", help="output item name or ID")
    p.add_argument("--rate", help="target items/min, decimal or fraction (default 60; omit for throughput)")
    p.add_argument("--optimize", choices=OBJECTIVES, default="buildings", help="default: buildings")
    p.add_argument("--budget", type=int, help="max total buildings, including belts and repeat stamps")
    p.add_argument("--inputs", default="direct", metavar="direct|raw|N",
                   help="how many production levels to build (default direct = 1)")
    p.add_argument("--import", dest="imports", metavar="ITEM", action="append", default=[],
                   help="stop expansion at this external input (repeatable)")
    p.add_argument("--supply", metavar="ITEM=RATE", action="append", default=[],
                   help="import this item with a per-minute cap (repeatable)")
    p.add_argument("--recipe", metavar="ITEM=ID", action="append", default=[],
                   help="select a specific recipe for an item (repeatable)")
    p.add_argument("--station", choices=STATIONS, default="auto", help="auto prefers ILS, PLS, then none")

    tech = p.add_argument_group("research and equipment")
    tech.add_argument("--research", choices=RESEARCH, default="late", help="default: late")
    for verb in ("unlock", "lock"):
        tech.add_argument(f"--{verb}-tech", metavar="TECH", action="append", default=[],
                          help=f"{verb} individual technology by name or ID (repeatable)")
    tech.add_argument("--mass-construction", choices=MASS_LIMITS, type=int,
                      help="override per-paste facility limit with this research level")
    tech.add_argument("--use", metavar="ITEM", action="append", default=[],
                      help="force a production machine, sorter or belt (one per kind)")
    tech.add_argument("--cap", metavar="ITEM", action="append", default=[],
                      help="maximum tier for that equipment kind (one per kind)")

    output = p.add_argument_group("output")
    output.add_argument("--format", choices=("both", "report", "blueprints"), default="both",
                        help="report, one string per line, or both (default)")
    output.add_argument("--combine", action="store_true",
                        help="pack all station rows into one paste; fails if too large")
    output.add_argument("--list", choices=("items", "recipes", "equipment", "techs"),
                        help="show names and IDs instead of generating blueprints")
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
    if kind == "items":
        for i in sorted(ITEMS):
            print(i, ITEMS[i])
    elif kind == "equipment":
        for i in sorted(MACHINES):
            state = "unlocked" if i in research.machines else "locked"
            print(i, ITEMS[i], f"({MACHINES[i].kind}, {state})")
    elif kind == "recipes":
        for i, recipe in sorted(RECIPES.items()):
            state = "unlocked" if i in research.recipes else "locked"
            print(i, recipe.name, f"({recipe.kind}, {state}):",
                  _items(recipe.inputs), "->", _items(recipe.outputs))
    else:
        ids = {name: i for i, name in TECH_IDS.items()}
        for name in sorted(TECHNOLOGIES):
            print(ids.get(name, "-"), name)


def _items(counts):
    return ", ".join(f"{n} x {ITEMS[i]}" for i, n in sorted(counts.items()))


def _rates(amounts, cycles=1):
    return ", ".join(f"{ITEMS[i]} {n * cycles}/min" for i, n in amounts.items()) or "none"


def report(result: Result, combined: bool = False) -> str:
    """Quantities and flows are totals across all stamp repetitions."""
    mode = result.station.upper() if result.station != "none" else "belt-only"
    lines = [
        f"Output: {ITEMS[result.product]} {result.rate}/min | {result.optimize} | {mode}",
        f"External inputs: {_rates(result.plan.imports)}",
        f"Surplus to remove: {_rates(result.plan.surplus)}",
        f"Total: {result.buildings} buildings, {result.footprint} grid cells, "
        f"{result.power_kw} kW (active equipment + station standby)",
        f"Build list: {_items(result.counts)}",
        "Paste once. Included rows:" if combined else "Stamp each row as indicated, suppliers first:",
    ]
    for i, m in enumerate(result.modules, 1):
        recipe, cycles = m.stage.recipe, m.stage.cycles
        lines.extend([
            f"{i}. {recipe.name} (recipe {recipe.id}): {m.repeat} row(s), each with "
            f"{m.count} x {ITEMS[m.machine.id]}, {len(m.row.buildings)} buildings, "
            f"{m.row.width} x {m.row.height} grid pitch",
            f"   {ITEMS[m.belt.id]}, {ITEMS[m.sorter.id]}; "
            f"{cycles} cycles/min required, {m.row.capacity * m.repeat} capacity",
            f"   {_rates(recipe.inputs, cycles)} -> {_rates(recipe.outputs, cycles)}",
        ])
        lines.extend(f"   {port}" for port in m.row.ports)
    lines.append("Center near the equator, rows east-west. Connect each row to power and remove surplus.")
    if result.station == "none":
        lines.append("Manually route the labeled belt ends on every row, including intermediates.")
    else:
        lines.append("Add drones and supply the requested items. Station charging is not in the kW total.")
        if result.station == "ils":
            lines.append("Local and remote trade enabled. Add vessels and warpers for interstellar shipments.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        research = RESEARCH[args.research].with_technologies(*args.unlock_tech)
        research = research.without_technologies(*args.lock_tech)
        if args.list:
            _listing(args.list, research)
            return 0
        if not args.product:
            parser.error("provide an output product or use --list")
        depth = int(args.inputs) if args.inputs.isdecimal() else args.inputs
        result = generate(
            args.product, args.rate, research=research, inputs=depth, station=args.station,
            optimize=args.optimize, budget=args.budget, imports=args.imports,
            supply=_mapping(args.supply, "--supply", str), recipes=_mapping(args.recipe, "--recipe", int),
            use=args.use, caps=args.cap, mass_construction=args.mass_construction,
        )
        strings = []
        if args.combine:
            strings = [result.combined_blueprint()]
        elif args.format != "report":
            strings = [module.blueprint for module in result.modules]
        if args.format != "blueprints":
            print(report(result, args.combine))
        if args.format != "report":
            for i, text in enumerate(strings, 1):
                if args.format == "both":
                    print("\nCombined blueprint:" if args.combine else f"\nBlueprint {i}:")
                print(text)
    except ValueError as exc:
        parser.error(str(exc))
    return 0
