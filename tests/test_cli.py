import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from dsp.cli import main


class CommandTests(unittest.TestCase):
    def streams(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(args), 0)
        return out.getvalue(), err.getvalue()

    def run_cli(self, *args):
        out, err = self.streams(*args)
        self.assertEqual(err, "")
        return out

    def run_report(self, *args):
        out, err = self.streams(*args, "--format", "report")
        self.assertEqual(out, "")
        return err

    def test_module_entry_point(self):
        run = subprocess.run([sys.executable, "-m", "dsp", "Circuit Board", "--rate", "120"],
                             capture_output=True, text=True, check=True)
        self.assertIn("Output: Circuit Board 120/min", run.stderr)
        self.assertIn("Iron Ingot 120/min", run.stderr)
        self.assertIn("Copper Ingot 60/min", run.stderr)
        self.assertIn("Interstellar Logistics Station", run.stderr)
        self.assertRegex(run.stdout, r"\ABLUEPRINT:[^\r\n]+\n\Z")
        self.assertEqual(run.stdout, self.run_cli("Circuit Board", "--rate", "120", "--format", "blueprints"))

    def test_help_on_stdout(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as exit_status:
            main(["--help"])
        self.assertEqual(exit_status.exception.code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("stdout", out.getvalue())
        self.assertIn("stderr", out.getvalue())
        self.assertIn("2> report.txt", out.getvalue())
        self.assertIn("| tee", out.getvalue())

    def test_defaults_match_explicit_joint_and_all(self):
        args = ("Circuit Board", "--inputs", "raw", "--rate", "120")
        default = self.streams(*args)
        self.assertIn("Search: joint", default[1])
        self.assertEqual(default, self.streams(*args, "--search", "joint", "--research", "all"))
        self.assertNotEqual(default, self.streams(*args, "--search", "rows"))
        self.assertNotEqual(default, self.streams(*args, "--research", "late"))

    def test_lists_and_export_default_to_all(self):
        for args in (("--list", "equipment"), ("--list", "recipes"), ("--export-research",)):
            with self.subTest(args=args):
                default = self.run_cli(*args)
                self.assertEqual(default, self.run_cli(*args, "--research", "all"))
                self.assertNotEqual(default, self.run_cli(*args, "--research", "late"))

    def test_all_no_fog_machines_matches_exact_locks(self):
        named = ("--research", "all-no-fog-machines")
        locks = ("--research", "all", "--lock-tech", "1901", "--lock-tech", "1902", "--lock-tech", "1903")
        for args in (("--list", "equipment"), ("--export-research",),
                     ("Processor", "--rate", "1200", "--format", "blueprints")):
            with self.subTest(args=args):
                exact = self.run_cli(*args, *named)
                self.assertEqual(exact, self.run_cli(*args, *locks))
                self.assertNotEqual(exact, self.run_cli(*args))
                self.assertEqual(self.run_cli(*args), self.run_cli(*args, "--research", "all"))

    def test_strings_only_match_report_rows(self):
        args = ("Circuit Board", "--inputs", "raw", "--research", "mid", "--rate", "5000",
                "--search", "rows")
        raw, report = self.streams(*args)
        self.assertEqual((raw, report), self.streams(*args, "--format", "both"))
        self.assertEqual(raw, self.run_cli(*args, "--format", "blueprints"))
        self.assertEqual(report, self.run_report(*args))
        lines = raw.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line.startswith("BLUEPRINT:") for line in lines))
        self.assertNotIn("BLUEPRINT:", report)
        self.assertNotIn("Blueprint 1:", report)
        self.assertIn("PLS", report)
        self.assertIn("Iron Ore 5000/min", report)
        self.assertEqual(report.count("grid pitch"), len(lines))
        self.assertIn("kW", report)

    def test_combine_produces_one_paste(self):
        args = ("Circuit Board", "--inputs", "raw", "--search", "rows", "--combine")
        out, report = self.streams(*args)
        self.assertRegex(out, r"\ABLUEPRINT:[^\r\n]+\n\Z")
        self.assertEqual(out, self.run_cli(*args, "--format", "blueprints"))
        self.assertEqual(report, self.run_report(*args))
        self.assertIn("Paste once", report)
        self.assertNotIn("Combined blueprint:", report)

    def test_early_belts_and_hookups(self):
        report = self.run_report("1301", "--research", "early", "--search", "rows")
        self.assertIn("west input", report)
        self.assertIn("east output", report)
        self.assertIn("Manually route", report)
        self.assertIn("Sorter Mk.I", report)

    def test_depth_imports_tech_and_equipment(self):
        out = self.run_report("Processor", "--inputs", "2", "--import", "Microcrystalline Component",
                              "--research", "mid", "--unlock-tech", "1605", "--mass-construction", "2",
                              "--use", "assembler 1", "--cap", "sorter 2")
        self.assertIn("Microcrystalline Component 120/min", out)
        self.assertNotIn("Silicon Ore", out)
        self.assertIn("Assembling Machine Mk.I,", out)
        self.assertIn("Sorter Mk.II", out)
        self.assertIn("ILS", out)

    def test_recipe_supply_and_coproduct(self):
        out = self.run_report("Graphene", "--recipe", "Graphene=32", "--optimize", "throughput",
                              "--supply", "Fire Ice=60", "--budget", "500")
        self.assertIn("Graphene 60/min", out)
        self.assertIn("Surplus to remove: Hydrogen 30/min", out)
        self.assertIn("recipe 32", out)

    def test_steel_repeat_count_and_per_paste_output(self):
        from tests.test_slice_codec import read_slice

        args = ('steel', '--optimize', 'footprint', '--rate', '720', '--research', 'all',
                '--station', 'none', '--warpers', 'auto', '--proliferator', '3', '--dense',
                '--spray-mode', 'extra', '--spray-delivery', 'box', '--cap', 'belt2', '--cap', 'sorter2',
                '--cap', 'assembler1', '--cap', 'arc smelter', '--station', 'box')
        paired, report = self.streams(*args)
        self.assertEqual(len(paired.splitlines()), 1)
        self.assertEqual(sum(links[0] == 2302 for _, links, _ in read_slice(paired)[2]), 29)
        self.assertIn('Two opposing smelter rows share one Steel output belt', report)
        self.assertIn('Steel capacity: 720/min; machines alone: 725/min.', report)
        self.assertIn('Steel output belt (720/min)', report)
        self.assertNotIn('Paste this blueprint 3 times', report)

        # The ordinary row-only search still needs separate copies.
        args += ('--search', 'rows')
        single, report = self.streams(*args)
        self.assertEqual(len(single.splitlines()), 1)
        self.assertEqual(sum(links[0] == 2302 for _, links, _ in read_slice(single)[2]), 10)
        self.assertIn('Paste this blueprint 3 times. Per paste: Steel 240/min planned, 250/min capacity.', report)
        self.assertIn('Add --combine', report)
        self.assertIn('Steel capacity: 750/min', report)
        combined, report = self.streams(*args, '--combine')
        self.assertEqual(sum(links[0] == 2302 for _, links, _ in read_slice(combined)[2]), 30)
        self.assertIn('Combined blueprint: paste once. All 3 module copies are included.', report)
        self.assertNotIn('Paste this blueprint 3 times', report)
        self.assertNotIn('Add --combine', report)

    def test_magnetic_coil_bonus_saves_material_but_not_transport_capacity(self):
        args = ('magnetic coil', '--optimize', 'footprint', '--rate', '360', '--research', 'all',
                '--station', 'none', '--warpers', 'auto', '--proliferator', '3', '--dense',
                '--spray-mode', 'extra', '--spray-delivery', 'box', '--cap', 'belt1', '--cap', 'sorter1',
                '--cap', 'assembler1', '--cap', 'arc smelter', '--station', 'box')
        blueprint, summary = self.streams(*args)
        self.assertEqual(blueprint, self.run_cli(*args, '--format', 'blueprints'))
        self.assertIn('Magnetic Coil capacity: 360/min; machines alone: 450/min', summary)
        self.assertIn('Magnetic Coil output sorters (4 × 90/min)', summary)
        self.assertIn('Magnetic Coil output belt (360/min)', summary)
        self.assertNotIn('depot sorter', summary)
        self.assertIn('Without spray on the same hardware: 360/min capacity (unchanged)', summary)
        self.assertIn('+25% yield; 20% fewer ingredients', summary)
        self.assertIn('Saves Magnet 72/min, Copper Ingot 36/min', summary)

    def test_proliferation_defaults_to_extra_even_when_speed_saves_buildings(self):
        args = ("Circuit Board", "--rate", "600", "--search", "rows", "--proliferator", "3")
        default = self.run_report(*args)
        self.assertIn("50:extra", default)
        self.assertIn("Iron Ingot 480/min", default)
        self.assertIn("50:speed", self.run_report(*args, "--spray-mode", "auto"))

    def test_proliferation_report_includes_external_supply_and_hooks(self):
        args = ("Circuit Board", "--rate", "500", "--inputs", "raw", "--proliferator", "3",
                "--spray-mode", "extra", "--spray-recipe", "50")
        out = self.run_report(*args, "--spray-delivery", "box", "--self-spray")
        self.assertIn("External spray: Proliferator Mk.III", out)
        self.assertIn("74 net sprays/item", out)
        self.assertIn("logistics bots", out)
        self.assertIn("self-spray loop", out)
        self.assertIn("50:extra", out)
        self.assertIn("Iron Ore 400/min", out)
        self.assertIn("Circuit Board 500/min", out)
        exposed = self.run_report(*args, "--spray-delivery", "belt", "--self-spray")
        self.assertIn("selection SW at tile offset", exposed)
        self.assertIn("spray belt input", exposed)
        combined = self.run_report(*args, "--spray-delivery", "belt", "--combine")
        self.assertEqual(combined.count("spray belt input"), 1)
        self.assertNotIn("tile offset", combined)

    def test_joint_search_summary_and_bounded_auto(self):
        result = self.run_report("Circuit Board", "--rate", "120", "--search", "joint", "--inputs", "raw")
        self.assertIn("Shared factory", result)
        self.assertIn("not a proven global optimum", result)
        self.assertIn("1:off, 3:off, 50:off", result)
        limited = self.run_report("Gear", "--inputs", "raw", "--proliferator", "2", "--search-budget", "1",
                                  "--spray-mode", "auto", "--spray-target", "auto")
        self.assertIn("plans remain untested", limited)
        self.assertIn("No spraying selected", limited)

    def test_stack_levels_and_physical_lab_heights(self):
        report = self.run_report("Blue Matrix", "--rate", "140", "--research", "late",
                                 "--vertical-construction", "1", "--max-lab-height", "5",
                                 "--pile-sorter-level", "4", "--station-stacking", "2")
        self.assertIn("Pile Sorter L4", report)
        self.assertIn("station stacking L2", report)
        self.assertIn("Vertical Construction L1", report)
        self.assertIn("Lab heights: 4, 3", report)
        self.assertIn("input stacks 3, output stacks 3", report)

    def test_compact_and_dense_preserve_station_throughput(self):
        args = ("1126", "--research", "all-no-fog-machines", "--max-stations", "1",
                "--optimize", "throughput", "--proliferator", "3", "--warpers", "auto",
                "--spray-delivery", "belt", "--combine")
        square = self.run_report(*args, "--compact")
        dense = self.run_report(*args, "--dense")
        for summary in (square, dense):
            self.assertIn("Casimir Crystal returned to stations: 2250/min", summary)
            self.assertIn("12 x Spray Coater", summary)
            self.assertIn("empty ground cells", summary)
        self.assertIn("245 x 41 -> 63 x 63", square)
        self.assertIn("245 x 41 -> 80 x 42", dense)
        self.assertIn("not a parallel array", self.run_report("Gear", "--compact"))

    def test_spray_targets_describe_physical_coating_and_inherited_bonus(self):
        args = ("Circuit Board", "--proliferator", "3", "--rate", "500")
        self.assertEqual(self.run_report(*args), self.run_report(*args, "--spray-target", "both"))
        direct = self.run_report(*args, "--spray-target", "outputs")
        self.assertIn("no machine boost", direct)
        self.assertIn("coat outputs: Circuit Board", direct)
        inherited = self.run_report(*args, "--inputs", "raw", "--spray-target", "outputs",
                                    "--spray-recipe", "1", "--spray-recipe", "3")
        self.assertIn("inherited extra", inherited)
        self.assertIn("Proliferator Mk.III 10/min", inherited)

    def test_station_throughput_with_input_limit(self):
        args = ("Processor", "--optimize", "throughput", "--station", "ils", "--max-stations", "1",
                "--proliferator", "3", "--warpers", "auto", "--supply", "Circuit Board=14400")
        summary = self.run_report(*args)
        self.assertIn("Stations: 1/1", summary)
        self.assertIn("Processor returned to stations: 9000/min", summary)
        self.assertIn("full-belt equivalents", summary)
        self.assertIn("parallel production lines", summary)
        self.assertIn("warpers via regular storage", summary)
        self.assertIn("Logistics Carrier Engine Lv.4", summary)
        self.assertIn("reused production hubs 1", summary)
        self.assertIn("Maximize net throughput first", summary)
        self.assertIn("footprint, then total buildings", summary)
        strings = self.run_cli(*args, "--format", "blueprints").splitlines()
        self.assertEqual(len(strings), 1)
        self.assertTrue(strings[0].startswith("BLUEPRINT:"))

    def test_replenishment_and_charging_guidance_matches_placed_hardware(self):
        raw, report = self.streams("Circuit Board", "--station", "pls", "--proliferator", "3",
                                   "--spray-delivery", "ils", "--warpers", "box")
        self.assertRegex(raw, r"\ABLUEPRINT:[^\r\n]+\n\Z")
        self.assertIn("logistics drones in inventory", report)
        self.assertIn("logistics bots in inventory", report)
        self.assertIn("logistics vessels in inventory for ILS auto-replenishment", report)
        self.assertIn("Charging limits per building: PLS 60 MW, ILS 300 MW, distributor 9 MW", report)
        self.assertIn("excluded from the kW total", report)
        planetary = self.run_report("Iron Ingot", "--station", "pls")
        self.assertIn("logistics drones in inventory", planetary)
        self.assertNotIn("logistics vessels", planetary)
        bare = self.run_report("Iron Ingot", "--station", "none")
        self.assertNotIn("auto-replenishment", bare)
        self.assertNotIn("Charging limits", bare)

    def test_dense_hydrogen_reports_net_flow_and_one_time_stock(self):
        out, summary = self.streams("Hydrogen", "--recipe", "Hydrogen=58", "--optimize", "throughput",
                                    "--station", "ils", "--max-stations", "1", "--research",
                                    "all-no-fog-machines", "--dense")
        self.assertRegex(out, r"\ABLUEPRINT:[^\r\n]+\n\Z")
        self.assertIn("Hydrogen returned to stations: 4440/min", summary)
        self.assertIn("Hydrogen 13320/min", summary)
        self.assertIn("Hydrogen 8880/min recycled", summary)
        self.assertIn("only overflow (4440/min) exported", summary)
        self.assertIn("Minimum 2 Hydrogen per loop", summary)
        self.assertIn("148 Hydrogen per loop (592 per stamp)", summary)
        self.assertIn("Hand-load", summary)

    def test_seeded_combined_stamp_reports_only_actual_startup_inlets(self):
        args = ("Refined Oil", "--recipe", "Refined Oil=121", "--recipe", "Hydrogen=16",
                "--inputs", "raw", "--combine")
        belt = self.run_report(*args, "--startup", "belt")
        self.assertEqual(belt.count("startup belt input"), 1)
        self.assertIn("Remove the temporary feed", belt)
        station = self.run_report(*args, "--startup", "station")
        self.assertIn("Refined Oil startup output ports", station)
        self.assertIn("Prime one startup port at a time", station)
        self.assertIn("restore Supply", station)
        self.assertIn("Keep the normal returns connected", station)
        self.assertNotIn("startup belt input", station)

    def test_automatic_graphite_delivery_preference(self):
        args = ("Energetic Graphite", "--optimize", "throughput", "--station", "ils",
                "--max-stations", "1", "--research", "all-no-fog-machines", "--dense",
                "--warpers", "auto", "--proliferator", "3")
        auto = self.run_report(*args, "--spray-delivery", "auto")
        self.assertIn("Energetic Graphite 28800/min", auto)
        self.assertIn("requester boxes 1", auto)
        self.assertNotIn("spray belt input", auto)
        self.assertIn("in-range proliferator provider", auto)
        forced = self.run_report(*args, "--spray-delivery", "belt")
        self.assertIn("spray belt input", forced)
        self.assertNotIn("Automatic spray feeds", forced)

    def test_warper_only_box_does_not_request_proliferator(self):
        summary = self.run_report("Iron Ingot", "--warpers", "box", "--search", "rows")
        self.assertIn("Space Warper provider", summary)
        self.assertNotIn("proliferator provider", summary)

    def test_profile_round_trip_preserves_blueprints(self):
        from dsp.profiles import loads_research

        profile_args = ("--research", "mid", "--unlock-tech", "1605", "--lock-tech", "1202",
                        "--mass-construction", "2", "--station-stacking", "2",
                        "--vertical-construction", "1", "--pile-sorter-level", "4")
        text = self.run_cli(*profile_args, "--export-research")
        self.assertIsInstance(json.loads(text), dict)
        research = loads_research(text)
        self.assertIn(2104, research.machines)
        self.assertNotIn(2304, research.machines)
        self.assertEqual(research.limit, 300)
        self.assertEqual(research.upgrades.station_stacking, 2)
        self.assertEqual(research.upgrades.pile_sorter, 4)
        self.assertEqual(research.upgrades.vertical_construction, 1)
        with TemporaryDirectory() as directory:
            path = Path(directory, "save.json")
            path.write_text(text, encoding="utf-8")
            args = ("Blue Matrix", "--rate", "140", "--format", "blueprints")
            self.assertEqual(self.run_cli(*args, "--research-file", str(path)),
                             self.run_cli(*args, *profile_args))
            changed = self.run_cli("--research-file", str(path), "--station-stacking", "0",
                                   "--export-research")
            self.assertEqual(loads_research(changed).upgrades.station_stacking, 0)
            path.write_text("{bad json", encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as failure:
                main(("--research-file", str(path), "--export-research"))
            self.assertEqual(failure.exception.code, 2)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("error:", err.getvalue())

    def test_discovery(self):
        self.assertIn("1301 Circuit Board", self.run_cli("--list", "items"))
        self.assertIn("50 Circuit Board", self.run_cli("--list", "recipes"))
        self.assertIn("1605 Interstellar Logistics System", self.run_cli("--list", "techs"))
        equipment = self.run_cli("--list", "equipment", "--lock-tech", "Interstellar Logistics System")
        self.assertIn("2104 Interstellar Logistics Station (ils, locked)", equipment)

    def test_failures_do_not_emit_partial_blueprints(self):
        for args in [(), ("Unknown Product",), ("Gear", "--rate", "NaN"), ("Gear", "--inputs", "0"),
                     ("Gear", "--supply", "Iron Ingot"), ("Gear", "--recipe", "Gear=XYZ"),
                     ("Gear", "--supply", "Iron Ingot=50", "--supply", "1101=80"),
                     ("Gear", "--station", "ils", "--research", "early"),
                     ("Gear", "--station", "none", "--combine"),
                     ("Gear", "--startup", "manual"), ("Gear", "--startup", "belt"),
                     ("Hydrogen", "--recipe", "Hydrogen=58", "--station", "none", "--startup", "station"),
                     ("--list", "recipes", "--startup", "station"),
                     ("Gear", "--station", "none", "--max-stations", "1"),
                     ("Gear", "--max-stations", "0"), ("Gear", "--warpers", "bad"),
                     ("Gear", "--station", "pls", "--warpers", "ils"),
                     ("Gear", "--self-spray"), ("Gear", "--search-budget", "0"),
                     ("Gear", "--proliferator", "3", "--spray-recipe", "1"),
                     ("Gear", "--proliferator", "2", "--spray-delivery", "bad"),
                     ("Gear", "--proliferator", "2", "--spray-target", "bad"),
                     ("Gear", "--compact", "--dense"),
                     ("Gear", "--export-research"), ("Gear", "--station-stacking", "4"),
                     ("Gear", "--research-file", "absent.json", "--research", "mid"),
                     ("--export-research", "--research-file", "absent.json")]:
            out, err = io.StringIO(), io.StringIO()
            with self.subTest(args=args), redirect_stderr(err), redirect_stdout(out):
                with self.assertRaises(SystemExit) as failure:
                    main(args)
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("error:", err.getvalue())
