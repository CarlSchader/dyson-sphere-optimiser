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
    def run_cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(args), 0)
        return out.getvalue()

    def test_module_entry_point(self):
        run = subprocess.run([sys.executable, "-m", "dsp", "Circuit Board", "--rate", "120"],
                             capture_output=True, text=True, check=True)
        self.assertIn("Output: Circuit Board 120/min", run.stdout)
        self.assertIn("Iron Ingot 120/min", run.stdout)
        self.assertIn("Copper Ingot 60/min", run.stdout)
        self.assertIn("Interstellar Logistics Station", run.stdout)
        self.assertTrue(run.stdout.splitlines()[-1].startswith("BLUEPRINT:"))
        self.assertEqual(run.stderr, "")

    def test_defaults_match_explicit_joint_and_all(self):
        args = ("Circuit Board", "--inputs", "raw", "--rate", "120")
        default = self.run_cli(*args)
        self.assertIn("Search: joint", default)
        self.assertEqual(default, self.run_cli(*args, "--search", "joint", "--research", "all"))
        self.assertNotEqual(default, self.run_cli(*args, "--search", "rows"))
        self.assertNotEqual(default, self.run_cli(*args, "--research", "late"))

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
        lines = self.run_cli(*args, "--format", "blueprints").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line.startswith("BLUEPRINT:") for line in lines))
        report = self.run_cli(*args, "--format", "report")
        self.assertNotIn("BLUEPRINT:", report)
        self.assertIn("PLS", report)
        self.assertIn("Iron Ore 5000/min", report)
        self.assertEqual(report.count("grid pitch"), len(lines))
        self.assertIn("kW", report)

    def test_combine_produces_one_paste(self):
        out = self.run_cli("Circuit Board", "--inputs", "raw", "--combine", "--format", "blueprints")
        self.assertEqual(len(out.splitlines()), 1)
        self.assertTrue(out.startswith("BLUEPRINT:"))

    def test_early_belts_and_hookups(self):
        report = self.run_cli("1301", "--research", "early", "--search", "rows", "--format", "report")
        self.assertIn("west input", report)
        self.assertIn("east output", report)
        self.assertIn("Manually route", report)
        self.assertIn("Sorter Mk.I", report)

    def test_depth_imports_tech_and_equipment(self):
        out = self.run_cli("Processor", "--inputs", "2", "--import", "Microcrystalline Component",
                           "--research", "mid", "--unlock-tech", "1605", "--mass-construction", "2",
                           "--use", "assembler 1", "--cap", "sorter 2", "--format", "report")
        self.assertIn("Microcrystalline Component 120/min", out)
        self.assertNotIn("Silicon Ore", out)
        self.assertIn("Assembling Machine Mk.I,", out)
        self.assertIn("Sorter Mk.II", out)
        self.assertIn("ILS", out)

    def test_recipe_supply_and_coproduct(self):
        out = self.run_cli("Graphene", "--recipe", "Graphene=32", "--format", "report",
                           "--optimize", "throughput", "--supply", "Fire Ice=60", "--budget", "500")
        self.assertIn("Graphene 60/min", out)
        self.assertIn("Surplus to remove: Hydrogen 30/min", out)
        self.assertIn("recipe 32", out)

    def test_proliferation_report_includes_external_supply_and_hooks(self):
        args = ("Circuit Board", "--rate", "500", "--inputs", "raw", "--proliferator", "3",
                "--spray-mode", "extra", "--spray-recipe", "50", "--format", "report")
        out = self.run_cli(*args, "--spray-delivery", "box", "--self-spray")
        self.assertIn("External spray: Proliferator Mk.III", out)
        self.assertIn("74 net sprays/item", out)
        self.assertIn("logistics bots", out)
        self.assertIn("self-spray loop", out)
        self.assertIn("50:extra", out)
        self.assertIn("Iron Ore 400/min", out)
        self.assertIn("Circuit Board 500/min", out)
        exposed = self.run_cli(*args, "--spray-delivery", "belt", "--self-spray")
        self.assertIn("selection SW at tile offset", exposed)
        self.assertIn("spray belt input", exposed)
        combined = self.run_cli(*args, "--spray-delivery", "belt", "--combine")
        self.assertEqual(combined.count("spray belt input"), 1)
        self.assertNotIn("tile offset", combined)

    def test_joint_search_summary_and_bounded_auto(self):
        result = self.run_cli("Circuit Board", "--rate", "120", "--search", "joint",
                              "--inputs", "raw", "--format", "report")
        self.assertIn("Shared factory", result)
        self.assertIn("not a proven global optimum", result)
        self.assertIn("1:off, 3:off, 50:off", result)
        limited = self.run_cli("Gear", "--inputs", "raw", "--proliferator", "2", "--search-budget", "1",
                               "--spray-mode", "auto", "--spray-target", "auto", "--format", "report")
        self.assertIn("plans remain untested", limited)
        self.assertIn("No spraying selected", limited)

    def test_stack_levels_and_physical_lab_heights(self):
        report = self.run_cli("Blue Matrix", "--rate", "140", "--research", "late", "--vertical-construction", "1",
                              "--max-lab-height", "5", "--pile-sorter-level", "4",
                              "--station-stacking", "2", "--format", "report")
        self.assertIn("Pile Sorter L4", report)
        self.assertIn("station stacking L2", report)
        self.assertIn("Vertical Construction L1", report)
        self.assertIn("Lab heights: 4, 3", report)
        self.assertIn("input stacks 3, output stacks 3", report)

    def test_compact_and_dense_preserve_station_throughput(self):
        args = ("1126", "--research", "all-no-fog-machines", "--max-stations", "1",
                "--optimize", "throughput", "--proliferator", "3", "--warpers", "auto",
                "--combine", "--format", "report")
        square = self.run_cli(*args, "--compact")
        dense = self.run_cli(*args, "--dense")
        for summary in (square, dense):
            self.assertIn("Casimir Crystal returned to stations: 2250/min", summary)
            self.assertIn("12 x Spray Coater", summary)
            self.assertIn("empty ground cells", summary)
        self.assertIn("245 x 41 -> 63 x 63", square)
        self.assertIn("245 x 41 -> 80 x 42", dense)
        self.assertIn("not a parallel array", self.run_cli("Gear", "--compact", "--format", "report"))

    def test_spray_targets_describe_physical_coating_and_inherited_bonus(self):
        args = ("Circuit Board", "--proliferator", "3", "--rate", "500", "--format", "report")
        self.assertEqual(self.run_cli(*args), self.run_cli(*args, "--spray-target", "both"))
        direct = self.run_cli(*args, "--spray-target", "outputs")
        self.assertIn("no machine boost", direct)
        self.assertIn("coat outputs: Circuit Board", direct)
        inherited = self.run_cli(*args, "--inputs", "raw", "--spray-target", "outputs",
                                 "--spray-recipe", "1", "--spray-recipe", "3")
        self.assertIn("inherited extra", inherited)
        self.assertIn("Proliferator Mk.III 10/min", inherited)

    def test_station_throughput_with_input_limit(self):
        args = ("Processor", "--optimize", "throughput", "--station", "ils", "--max-stations", "1",
                "--proliferator", "3", "--warpers", "auto", "--supply", "Circuit Board=14400")
        summary = self.run_cli(*args, "--format", "report")
        self.assertIn("Stations: 1/1", summary)
        self.assertIn("Processor returned to stations: 9000/min", summary)
        self.assertIn("full-belt equivalents", summary)
        self.assertIn("parallel production lines", summary)
        self.assertIn("warpers via regular storage", summary)
        self.assertIn("Logistics Carrier Engine Lv.4", summary)
        self.assertIn("footprint, then total buildings", summary)
        strings = self.run_cli(*args, "--format", "blueprints").splitlines()
        self.assertEqual(len(strings), 1)
        self.assertTrue(strings[0].startswith("BLUEPRINT:"))

    def test_warper_only_box_does_not_request_proliferator(self):
        summary = self.run_cli("Iron Ingot", "--warpers", "box", "--search", "rows", "--format", "report")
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
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                main(("--research-file", str(path), "--export-research"))
            self.assertEqual(failure.exception.code, 2)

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
