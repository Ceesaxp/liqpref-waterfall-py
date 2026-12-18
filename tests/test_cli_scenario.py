"""
End-to-end tests for the CLI's new-round scenario mode (triggered by --round-amount).

cli.py is run in a subprocess so these tests see exactly what a user sees.
"""

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "cli.py"
REAL_DATA = REPO_ROOT / "inv.csv"

INVESTOR_CSV = """\
Investor,Share Class,Stack Order,# Shares,Price,LPMultiple,Participation,Convertible,Participation Cap,AD Type,Exercise Price
Founder,Common,0,900000,0,1,FALSE,TRUE,0,None,
Alice,Series A,1,100000,10,1,FALSE,TRUE,0,None,
"""

CLASS_CSV = """\
Share Class,Stack Order,# Shares,Price,LPMultiple,Participation,Convertible,Participation Cap,AD Type
Series A,1,100000,10,1,FALSE,TRUE,0,None
Common,0,900000,0,1,FALSE,FALSE,0,None
"""


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)


class CliScenarioTestCase(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cap_table = self.tmp / "cap.csv"
        self.cap_table.write_text(INVESTOR_CSV, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def scenario(self, *extra):
        return run_cli(self.cap_table, "--investor", "Alice", "--round-amount", "1M",
                       "--round-price", "5", "--investor-amount", "500K",
                       "--exit-values", "5M", "24M", *extra)


class TestScenarioText(CliScenarioTestCase):

    def test_should_print_text_report(self):
        result = self.scenario()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Alice", result.stdout)
        self.assertIn("MOIC before", result.stdout)
        self.assertIn("$24.00M", result.stdout)
        self.assertIn("$1.50M", result.stdout)      # after payout at 5M, see test_scenario_report
        self.assertEqual(result.stderr, "")

    def test_should_accept_pre_money(self):
        # pre-money 5M / 1,000,000 FD shares = $5.0000
        result = run_cli(self.cap_table, "--investor", "Alice", "--round-amount", "1M",
                         "--pre-money", "5M", "--exit-values", "5M")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("$5.0000", result.stdout)

    def test_should_model_new_investor_on_class_format_table(self):
        self.cap_table.write_text(CLASS_CSV, encoding="utf-8")
        result = run_cli(self.cap_table, "--investor", "Bob", "--round-amount", "1M",
                         "--round-price", "5", "--investor-amount", "500K", "--exit-values", "24M")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Bob", result.stdout)


class TestScenarioFiles(CliScenarioTestCase):

    def test_should_write_csv_file(self):
        out = self.tmp / "out.csv"
        result = self.scenario("--format", "csv", "--output", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), f"Wrote {out}")
        with out.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 2)
        self.assertIn("after:New Round", rows[0])
        self.assertAlmostEqual(float(rows[0]["after_payout"]), 1_500_000, places=2)

    def test_should_print_csv_to_stdout(self):
        result = self.scenario("--format", "csv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("exit_value,"))

    def test_should_write_html_file(self):
        out = self.tmp / "out.html"
        result = self.scenario("--format", "html", "--output", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>"))

    def test_should_write_chart_file(self):
        out = self.tmp / "out.svg"
        result = self.scenario("--format", "chart", "--output", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(out.read_text(encoding="utf-8").startswith("<svg"))


class TestScenarioErrors(CliScenarioTestCase):

    def assert_clean_failure(self, result, *fragments):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stdout, "")
        for fragment in fragments:
            self.assertIn(fragment, result.stderr)

    def test_should_reject_unknown_investor_with_suggestion(self):
        result = run_cli(self.cap_table, "--investor", "Alise", "--round-amount", "1M", "--round-price", "5")
        self.assert_clean_failure(result, "Alise", "Alice")

    def test_should_reject_both_pre_money_and_price(self):
        result = run_cli(self.cap_table, "--investor", "Alice", "--round-amount", "1M",
                         "--round-price", "5", "--pre-money", "5M")
        self.assert_clean_failure(result, "--pre-money", "--round-price")

    def test_should_reject_neither_pre_money_nor_price(self):
        result = run_cli(self.cap_table, "--investor", "Alice", "--round-amount", "1M")
        self.assert_clean_failure(result, "--pre-money", "--round-price")

    def test_should_require_investor(self):
        result = run_cli(self.cap_table, "--round-amount", "1M", "--round-price", "5")
        self.assert_clean_failure(result, "--investor")

    def test_should_reject_invalid_terms(self):
        # Allocation larger than the round
        result = self.scenario("--investor-amount", "2M")
        self.assert_clean_failure(result, "exceed")

    def test_should_reject_bad_amount(self):
        result = run_cli(self.cap_table, "--investor", "Alice", "--round-amount", "lots", "--round-price", "5")
        self.assert_clean_failure(result, "lots")

    def test_should_reject_bad_price(self):
        result = run_cli(self.cap_table, "--investor", "Alice", "--round-amount", "1M", "--round-price", "abc")
        self.assert_clean_failure(result, "--round-price", "abc")


class TestWithoutRound(CliScenarioTestCase):

    def test_should_keep_existing_output_without_round_amount(self):
        result = run_cli(self.cap_table, "--exit-values", "5M")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Waterfall Analysis", result.stdout)
        self.assertNotIn("MOIC before", result.stdout)


@unittest.skipUnless(REAL_DATA.exists(), "inv.csv (real data, untracked) not present")
class TestRealDataSmoke(unittest.TestCase):

    def test_should_run_on_real_cap_table(self):
        from liquidation_waterfall import parse_cap_table_csv
        calc = parse_cap_table_csv(str(REAL_DATA))
        funded = [sc for sc in calc.share_classes if sc.investor_holdings and sc.invested > 0]
        investor = max(funded, key=lambda sc: sc.priority).investor_holdings[0].investor_name
        result = run_cli(REAL_DATA, "--investor", investor, "--round-amount", "5M",
                         "--pre-money", "20M", "--investor-amount", "1M",
                         "--exit-values", "10M", "25M", "50M", "100M")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(investor, result.stdout)


if __name__ == "__main__":
    unittest.main()
