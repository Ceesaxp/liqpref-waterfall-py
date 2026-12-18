"""
End-to-end tests for the CLI's target-MOIC solver mode (triggered by --target-moic).

cli.py is run in a subprocess so these tests see exactly what a user sees.
Expected exits are hand-computed in tests/test_solver.py; the round case is
worked through below.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "cli.py"

# Founder: 900,000 common. Alice: 100,000 Series A, $10/share = $1M, 1x non-participating.
INVESTOR_CSV = """\
Investor,Share Class,Stack Order,# Shares,Price,LPMultiple,Participation,Convertible,Participation Cap,AD Type,Exercise Price
Founder,Common,0,900000,0,1,FALSE,TRUE,0,None,
Alice,Series A,1,100000,10,1,FALSE,TRUE,0,None,
"""


def run_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", cwd=REPO_ROOT)


class CliSolverTestCase(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cap_table = self.tmp / "cap.csv"
        self.cap_table.write_text(INVESTOR_CSV, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def solve(self, *extra):
        return run_cli(self.cap_table, "--investor", "Alice", *extra)

    def assert_clean_failure(self, result, *fragments):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stdout, "")
        for fragment in fragments:
            self.assertIn(fragment, result.stderr)


class TestSolverText(CliSolverTestCase):

    def test_should_print_required_exit_for_target_moic(self):
        # 2.0x of $1M = $2M; Alice converts and gets 10% of the exit -> exit $20M.
        result = self.solve("--target-moic", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("Alice", result.stdout)
        self.assertRegex(result.stdout, r"Required exit:\s+\$20\.00M")
        self.assertIn("2.00x", result.stdout)
        self.assertIn("Series A", result.stdout)
        self.assertNotIn("Warning", result.stdout)

    def test_should_use_invested_override(self):
        # Basis $500K * 2.0 = $1M payout -> exit $1M (preference fully paid).
        result = self.solve("--target-moic", "2", "--invested", "500K")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("$500.0K", result.stdout)
        self.assertIn("override", result.stdout)
        self.assertRegex(result.stdout, r"Required exit:\s+\$1\.00M")

    def test_should_solve_on_post_round_table(self):
        # Round: $1M at $5 -> 200,000 senior 1x non-participating shares; Alice buys
        # $500K (100,000 shares, half the class). Her basis is 1M + 0.5M = $1.5M,
        # so 1.0x needs a $1.5M payout. Prefs: New Round $1M first (Alice gets half),
        # then Series A $1M. At X = 2M: 0.5M + 1M = 1.5M; conversion pays less
        # (New Round 200k/1.2M * 2M = 0.33M < 1M). Required exit = $2M.
        result = self.solve("--target-moic", "1", "--round-amount", "1M", "--round-price", "5",
                            "--investor-amount", "500K")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("$1.50M", result.stdout)
        self.assertRegex(result.stdout, r"Required exit:\s+\$2\.00M")
        self.assertIn("New Round", result.stdout)
        self.assertNotIn("MOIC before", result.stdout)

    def test_should_honour_tolerance(self):
        result = self.solve("--target-moic", "2", "--tolerance", "10K")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("$20.0", result.stdout)


class TestSolverErrors(CliSolverTestCase):

    def test_should_reject_unknown_investor_with_suggestion(self):
        result = run_cli(self.cap_table, "--investor", "Alise", "--target-moic", "2")
        self.assert_clean_failure(result, "Alise", "Alice")

    def test_should_reject_zero_target(self):
        self.assert_clean_failure(self.solve("--target-moic", "0"), "--target-moic")

    def test_should_reject_non_numeric_target(self):
        self.assert_clean_failure(self.solve("--target-moic", "lots"), "--target-moic", "lots")

    def test_should_require_investor(self):
        self.assert_clean_failure(run_cli(self.cap_table, "--target-moic", "2"), "--investor")

    def test_should_reject_zero_invested(self):
        result = run_cli(self.cap_table, "--investor", "Founder", "--target-moic", "2")
        self.assert_clean_failure(result, "invested")

    def test_should_reject_bad_invested_amount(self):
        self.assert_clean_failure(self.solve("--target-moic", "2", "--invested", "abc"), "--invested", "abc")

    def test_should_reject_bad_tolerance(self):
        self.assert_clean_failure(self.solve("--target-moic", "2", "--tolerance", "0"), "olerance")


class TestWithoutTargetMoic(CliSolverTestCase):

    def test_should_keep_existing_output_without_target_moic(self):
        result = run_cli(self.cap_table, "--exit-values", "5M")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Waterfall Analysis", result.stdout)
        self.assertNotIn("Required exit", result.stdout)

    def test_should_keep_round_report_without_target_moic(self):
        result = self.solve("--round-amount", "1M", "--round-price", "5", "--exit-values", "5M")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("MOIC before", result.stdout)
        self.assertNotIn("Required exit", result.stdout)


if __name__ == "__main__":
    unittest.main()
