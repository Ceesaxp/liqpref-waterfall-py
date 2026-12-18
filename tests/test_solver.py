"""
Tests for the target-MOIC / target-payout solver (liquidation_waterfall.solver).

All expected numbers are hand-computed; the arithmetic is shown in comments.
"""

import unittest

from liquidation_waterfall import (
    AntiDilutionType,
    PreferenceType,
    ShareClass,
    WaterfallCalculator,
)
from liquidation_waterfall.core import InvestorHolding
from liquidation_waterfall.solver import (
    SolveResult,
    investor_payout,
    solve_exit_for_moic,
    solve_exit_for_payout,
)

TOL = 1_000.0


def founder_alice_calculator():
    """
    Common: 900,000 shares, $0, held by Founder.
    Series A: 100,000 shares, $1,000,000, 1x non-participating, held by Alice.

    Alice's payout at exit X: min(X, 1M) while she takes her preference; she
    converts once 10% * X > 1M, i.e. X > 10M, and then gets 0.1 * X.
    """
    calc = WaterfallCalculator()
    calc.add_share_class(ShareClass(
        "Common", 900_000, 0, PreferenceType.COMMON,
        investor_holdings=[InvestorHolding("Founder", 900_000, 0)],
    ))
    calc.add_share_class(ShareClass(
        "Series A", 100_000, 1_000_000, PreferenceType.NON_PARTICIPATING, 1.0,
        priority=1, stack_order=1, anti_dilution_type=AntiDilutionType.NONE,
        investor_holdings=[InvestorHolding("Alice", 100_000, 1_000_000)],
    ))
    return calc


def capped_alice_calculator():
    """
    Series A: $1M, 1x participating, capped at 2x, NOT convertible, held by Alice.
    Common: 900,000 shares held by Founder.

    Alice gets her 1M preference, then participates until her total hits the cap
    2 * 1M = 2M. She cannot convert, so 2M is the most she can ever receive:
    a 5x MOIC (5M) is unreachable at any exit value.
    """
    calc = WaterfallCalculator()
    calc.add_share_class(ShareClass(
        "Common", 900_000, 0, PreferenceType.COMMON,
        investor_holdings=[InvestorHolding("Founder", 900_000, 0)],
    ))
    calc.add_share_class(ShareClass(
        "Series A", 100_000, 1_000_000, PreferenceType.PARTICIPATING, 1.0,
        participation_cap=2.0, priority=1, stack_order=1, convertible=False,
        investor_holdings=[InvestorHolding("Alice", 100_000, 1_000_000)],
    ))
    return calc


class FakeCalculator:
    """
    Stand-in with the interface the solver uses: share_classes and
    calculate_distribution(exit_value, algo). One class, wholly held by Alice,
    pays out payout_fn(exit_value). Its $20M preference only widens the solver's
    initial search range to (0, 20M], so the grid scan sees the whole curve.
    """

    def __init__(self, payout_fn, preference=20_000_000):
        self.payout_fn = payout_fn
        self.share_classes = [ShareClass(
            "Fake", 1_000, preference, PreferenceType.NON_PARTICIPATING, 1.0,
            investor_holdings=[InvestorHolding("Alice", 1_000, preference)],
        )]

    def calculate_distribution(self, exit_value, conversion_algorithm="nash"):
        return {"Fake": self.payout_fn(exit_value)}


class TestInvestorPayout(unittest.TestCase):

    def test_should_sum_payout_across_classes(self):
        # Exit 5M: Alice takes her 1M preference (converting would give 0.5M).
        self.assertAlmostEqual(investor_payout(founder_alice_calculator(), "Alice", 5_000_000),
                               1_000_000, places=2)

    def test_should_be_zero_for_investor_without_holdings(self):
        self.assertEqual(investor_payout(founder_alice_calculator(), "Nobody", 5_000_000), 0.0)


class TestSolveExitForPayout(unittest.TestCase):

    def test_should_find_exit_where_preference_covers_target(self):
        # Below 1M Alice receives the whole exit, so 500K needs an exit of 500K.
        result = solve_exit_for_payout(founder_alice_calculator(), "Alice", 500_000)
        self.assertIsInstance(result, SolveResult)
        self.assertGreaterEqual(result.exit_value, 500_000 - 1e-6)
        self.assertLessEqual(result.exit_value, 500_000 + TOL)
        self.assertGreaterEqual(result.payout, 500_000 - 1e-6)
        self.assertEqual(result.investor, "Alice")
        self.assertEqual(result.target_payout, 500_000)
        self.assertFalse(result.non_monotonic)
        self.assertGreater(result.evaluations, 0)

    def test_should_report_moic_against_cap_table_basis(self):
        # Alice invested 1M; payout ~500K -> MOIC ~0.5x. Founder invested 0 -> MOIC None.
        result = solve_exit_for_payout(founder_alice_calculator(), "Alice", 500_000)
        self.assertEqual(result.invested, 1_000_000)
        self.assertAlmostEqual(result.moic, result.payout / 1_000_000, places=9)
        founder = solve_exit_for_payout(founder_alice_calculator(), "Founder", 100_000)
        self.assertIsNone(founder.moic)

    def test_should_report_payout_by_class_at_solution(self):
        result = solve_exit_for_payout(founder_alice_calculator(), "Alice", 500_000)
        self.assertEqual(set(result.payout_by_class), {"Series A"})
        self.assertAlmostEqual(result.payout_by_class["Series A"], result.payout, places=6)

    def test_should_reject_unknown_investor_with_suggestion(self):
        with self.assertRaises(ValueError) as ctx:
            solve_exit_for_payout(founder_alice_calculator(), "Alise", 500_000)
        self.assertIn("Alice", str(ctx.exception))

    def test_should_reject_non_positive_target(self):
        for target in (0, -1):
            with self.subTest(target=target), self.assertRaises(ValueError):
                solve_exit_for_payout(founder_alice_calculator(), "Alice", target)

    def test_should_reject_non_positive_tolerance(self):
        with self.assertRaises(ValueError):
            solve_exit_for_payout(founder_alice_calculator(), "Alice", 500_000, tolerance=0)

    def test_should_reject_unreachable_target(self):
        # Capped, non-convertible Series A never pays Alice more than 2M (see fixture).
        with self.assertRaises(ValueError) as ctx:
            solve_exit_for_payout(capped_alice_calculator(), "Alice", 5_000_000)
        self.assertIn("not reachable", str(ctx.exception))

    def test_should_return_minimum_crossing_when_payout_dips_later(self):
        # Payout = X up to 4M, then drops to 1M until 12M, then X - 11M.
        # Target 3M is first reached at X = 3M. The dip starts at 4M, well above the
        # solution (grid step 20M / 200 = 100K), so it is not flagged.
        def payout_fn(x):
            if x <= 4_000_000:
                return x
            if x <= 12_000_000:
                return 1_000_000
            return x - 11_000_000

        result = solve_exit_for_payout(FakeCalculator(payout_fn), "Alice", 3_000_000)
        self.assertFalse(result.non_monotonic)
        self.assertGreaterEqual(result.exit_value, 3_000_000 - 1e-6)
        self.assertLessEqual(result.exit_value, 3_000_000 + TOL)

    def test_should_return_minimum_crossing_after_a_dip(self):
        # Payout = X up to 2M, drops to 0.5M until 6M, then X - 5.5M.
        # Target 3M: below 6M the payout never reaches 3M; X - 5.5M = 3M -> X = 8.5M.
        def payout_fn(x):
            if x <= 2_000_000:
                return x
            if x <= 6_000_000:
                return 500_000
            return x - 5_500_000

        result = solve_exit_for_payout(FakeCalculator(payout_fn), "Alice", 3_000_000)
        self.assertTrue(result.non_monotonic)
        self.assertGreaterEqual(result.exit_value, 8_500_000 - 1e-6)
        self.assertLessEqual(result.exit_value, 8_500_000 + TOL)


class TestSolveExitForMoic(unittest.TestCase):

    def test_should_find_exit_for_1x(self):
        # 1.0x of 1M invested = 1M payout: the preference is fully paid at X = 1M.
        result = solve_exit_for_moic(founder_alice_calculator(), "Alice", 1.0)
        self.assertEqual(result.invested, 1_000_000)
        self.assertEqual(result.target_payout, 1_000_000)
        self.assertGreaterEqual(result.exit_value, 1_000_000 - 1e-6)
        self.assertLessEqual(result.exit_value, 1_000_000 + TOL)
        self.assertAlmostEqual(result.moic, 1.0, places=6)

    def test_should_find_exit_for_2x_via_conversion(self):
        # 2.0x = 2M. The preference caps out at 1M; converted Alice gets 0.1 * X,
        # and 0.1 * X = 2M -> X = 20M.
        result = solve_exit_for_moic(founder_alice_calculator(), "Alice", 2.0)
        self.assertGreaterEqual(result.exit_value, 20_000_000 - 1e-6)
        self.assertLessEqual(result.exit_value, 20_000_000 + TOL)
        self.assertGreaterEqual(result.moic, 2.0 - 1e-9)
        self.assertFalse(result.non_monotonic)

    def test_should_satisfy_result_invariants(self):
        # payout(exit) >= target, and one tolerance lower the target is not yet met:
        # 0.1 * (20M - 1000) = 1,999,900 < 2M.
        calc = founder_alice_calculator()
        result = solve_exit_for_moic(calc, "Alice", 2.0)
        self.assertGreaterEqual(result.payout, result.target_payout - 1e-6)
        self.assertLess(investor_payout(calc, "Alice", result.exit_value - TOL), result.target_payout)
        self.assertAlmostEqual(result.payout, investor_payout(calc, "Alice", result.exit_value), places=6)

    def test_should_use_invested_override(self):
        # Basis 500K * 2.0 = 1M target payout -> exit 1M (preference fully paid).
        result = solve_exit_for_moic(founder_alice_calculator(), "Alice", 2.0, invested=500_000)
        self.assertEqual(result.invested, 500_000)
        self.assertEqual(result.target_payout, 1_000_000)
        self.assertGreaterEqual(result.exit_value, 1_000_000 - 1e-6)
        self.assertLessEqual(result.exit_value, 1_000_000 + TOL)
        self.assertAlmostEqual(result.moic, result.payout / 500_000, places=9)

    def test_should_reject_investor_without_invested_capital(self):
        with self.assertRaises(ValueError) as ctx:
            solve_exit_for_moic(founder_alice_calculator(), "Founder", 2.0)
        self.assertIn("invested", str(ctx.exception))

    def test_should_reject_non_positive_moic(self):
        with self.assertRaises(ValueError):
            solve_exit_for_moic(founder_alice_calculator(), "Alice", 0)

    def test_should_reject_unknown_investor(self):
        with self.assertRaises(ValueError) as ctx:
            solve_exit_for_moic(founder_alice_calculator(), "Alise", 2.0)
        self.assertIn("Alice", str(ctx.exception))

    def test_should_reject_unreachable_moic(self):
        # Capped at 2x and unable to convert, Alice can never reach 5x.
        with self.assertRaises(ValueError):
            solve_exit_for_moic(capped_alice_calculator(), "Alice", 5.0)


if __name__ == "__main__":
    unittest.main()
