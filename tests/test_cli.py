import io
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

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

    def test_strings_only_match_report_rows(self):
        args = ("Circuit Board", "--inputs", "raw", "--research", "mid", "--rate", "5000")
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
        report = self.run_cli("1301", "--research", "early", "--format", "report")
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
                               "--spray-mode", "auto", "--format", "report")
        self.assertIn("plans remain untested", limited)
        self.assertIn("No spraying selected", limited)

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
                     ("Gear", "--self-spray"), ("Gear", "--search-budget", "0"),
                     ("Gear", "--proliferator", "3", "--spray-recipe", "1"),
                     ("Gear", "--proliferator", "2", "--spray-delivery", "bad")]:
            out, err = io.StringIO(), io.StringIO()
            with self.subTest(args=args), redirect_stderr(err), redirect_stdout(out):
                with self.assertRaises(SystemExit) as failure:
                    main(args)
                self.assertEqual(failure.exception.code, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("error:", err.getvalue())
