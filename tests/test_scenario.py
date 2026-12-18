"""
Tests for the new financing round scenario engine (liquidation_waterfall.scenario).

All expected numbers are hand-computed; the arithmetic is shown in comments.
"""

import os
import unittest

from liquidation_waterfall import (
    WaterfallCalculator,
    ShareClass,
    PreferenceType,
    AntiDilutionType,
    parse_cap_table_csv,
    NewRoundTerms,
    RoundResult,
    AntiDilutionAdjustment,
    apply_new_round,
    fully_diluted_shares,
)
from liquidation_waterfall.core import InvestorHolding


def common_only_calculator(shares=1_000_000):
    calc = WaterfallCalculator()
    calc.add_share_class(ShareClass("Common", shares, 0, PreferenceType.COMMON))
    return calc


def calculator_with_series_a(ad_type=AntiDilutionType.WEIGHTED_AVERAGE, holdings=None):
    """FD = 900,000 common + 100,000 Series A = 1,000,000. Series A CP1 = 2,000,000 / 100,000 = 20."""
    calc = WaterfallCalculator()
    calc.add_share_class(ShareClass("Common", 900_000, 0, PreferenceType.COMMON))
    calc.add_share_class(ShareClass(
        "Series A", 100_000, 2_000_000, PreferenceType.NON_PARTICIPATING, 1.0,
        priority=1, stack_order=1, anti_dilution_type=ad_type,
        investor_holdings=holdings,
    ))
    return calc


def find_class(calc, name):
    return next(sc for sc in calc.share_classes if sc.name == name)


def holding_shares(share_class):
    return {h.investor_name: h.shares for h in share_class.investor_holdings}


class TestFullyDilutedShares(unittest.TestCase):

    def test_should_sum_shares_over_all_classes(self):
        calc = calculator_with_series_a()
        calc.add_share_class(ShareClass("Options", 50_000, 0, PreferenceType.OPTION, exercise_price=1.0))
        calc.add_share_class(ShareClass("Warrants", 25_000, 0, PreferenceType.WARRANT, exercise_price=5.0))
        # 900,000 + 100,000 + 50,000 + 25,000 = 1,075,000
        self.assertEqual(fully_diluted_shares(calc), 1_075_000)


class TestPriceAndShares(unittest.TestCase):

    def test_should_derive_price_from_pre_money(self):
        result = apply_new_round(common_only_calculator(), NewRoundTerms(amount=2_000_000, pre_money=10_000_000))
        # price = 10,000,000 / 1,000,000 = 10.0
        self.assertAlmostEqual(result.price, 10.0)
        # new shares = 2,000,000 / 10 = 200,000
        self.assertEqual(result.new_shares, 200_000)
        self.assertEqual(result.pre_money_fd_shares, 1_000_000)
        # post money = 10 * (1,000,000 + 200,000) = 12,000,000
        self.assertAlmostEqual(result.post_money, 12_000_000)
        self.assertEqual(result.adjustments, [])
        self.assertIsInstance(result, RoundResult)

    def test_should_use_explicit_price_as_given(self):
        result = apply_new_round(common_only_calculator(), NewRoundTerms(amount=1_000_000, price=8.0))
        # 1,000,000 / 8 = 125,000 shares
        self.assertEqual(result.price, 8.0)
        self.assertEqual(result.new_shares, 125_000)

    def test_should_reject_invalid_terms(self):
        calc = common_only_calculator()
        invalid = [
            NewRoundTerms(amount=1_000_000, pre_money=10_000_000, price=10.0),  # both
            NewRoundTerms(amount=1_000_000),  # neither
            NewRoundTerms(amount=0, price=10.0),
            NewRoundTerms(amount=-5, price=10.0),
            NewRoundTerms(amount=1_000_000, price=10.0, allocations={"Alice": -1}),
            NewRoundTerms(amount=1_000_000, price=10.0, allocations={"Alice": 600_000, "Bob": 500_000}),
        ]
        for terms in invalid:
            with self.subTest(terms=terms):
                with self.assertRaises(ValueError):
                    apply_new_round(calc, terms)

    def test_should_tolerate_allocations_equal_to_amount_within_rounding(self):
        terms = NewRoundTerms(amount=1_000_000, price=10.0, allocations={"Alice": 1_000_000 + 1e-7})
        result = apply_new_round(common_only_calculator(), terms)
        self.assertEqual(holding_shares(find_class(result.calculator, "New Round")), {"Alice": 100_000})


class TestNewClass(unittest.TestCase):

    def test_should_split_allocations_and_remainder_to_new_investors(self):
        terms = NewRoundTerms(amount=2_000_000, price=10.0, allocations={"Alice": 500_000})
        new_class = find_class(apply_new_round(common_only_calculator(), terms).calculator, "New Round")
        # Alice: 500,000 / 10 = 50,000; remainder 1,500,000 / 10 = 150,000
        self.assertEqual(holding_shares(new_class), {"Alice": 50_000, "New Investors": 150_000})
        self.assertEqual(new_class.shares, 200_000)
        self.assertAlmostEqual(new_class.invested, 2_000_000)
        invested = {h.investor_name: h.invested for h in new_class.investor_holdings}
        self.assertAlmostEqual(invested["Alice"], 500_000)
        self.assertAlmostEqual(invested["New Investors"], 1_500_000)

    def test_should_floor_shares_per_holding(self):
        terms = NewRoundTerms(amount=100, price=3.0, allocations={"Alice": 50})
        result = apply_new_round(common_only_calculator(), terms)
        # Alice: floor(50/3) = 16; New Investors: floor(50/3) = 16; total 32
        self.assertEqual(holding_shares(find_class(result.calculator, "New Round")),
                         {"Alice": 16, "New Investors": 16})
        self.assertEqual(result.new_shares, 32)

    def test_should_not_lose_a_share_to_float_noise(self):
        # 0.3 / 0.1 == 2.9999999999999996 in floats; exact answer is 3 shares
        result = apply_new_round(common_only_calculator(), NewRoundTerms(amount=0.3, price=0.1))
        self.assertEqual(result.new_shares, 3)

    def test_should_build_class_from_terms(self):
        terms = NewRoundTerms(amount=1_000_000, price=10.0, class_name="Series B",
                              preference_multiple=2.0, participating=True, participation_cap=3.0,
                              anti_dilution_type=AntiDilutionType.FULL_RATCHET)
        new_class = find_class(apply_new_round(common_only_calculator(), terms).calculator, "Series B")
        self.assertEqual(new_class.preference_type, PreferenceType.PARTICIPATING)
        self.assertEqual(new_class.preference_multiple, 2.0)
        self.assertEqual(new_class.participation_cap, 3.0)
        self.assertTrue(new_class.convertible)
        self.assertEqual(new_class.anti_dilution_type, AntiDilutionType.FULL_RATCHET)

    def test_should_default_to_non_participating(self):
        new_class = find_class(
            apply_new_round(common_only_calculator(), NewRoundTerms(amount=1_000, price=10.0)).calculator,
            "New Round")
        self.assertEqual(new_class.preference_type, PreferenceType.NON_PARTICIPATING)

    def test_should_default_seniority_to_max_priority_plus_one(self):
        result = apply_new_round(calculator_with_series_a(), NewRoundTerms(amount=1_000_000, price=30.0))
        new_class = find_class(result.calculator, "New Round")
        # max existing priority = 1 (Series A) -> 2
        self.assertEqual(new_class.priority, 2)
        self.assertEqual(new_class.stack_order, 2)

    def test_should_respect_explicit_seniority_for_pari_passu(self):
        terms = NewRoundTerms(amount=1_000_000, price=30.0, seniority=1)
        new_class = find_class(apply_new_round(calculator_with_series_a(), terms).calculator, "New Round")
        self.assertEqual(new_class.priority, 1)
        self.assertEqual(new_class.stack_order, 1)

    def test_should_reject_duplicate_class_name(self):
        with self.assertRaises(ValueError):
            apply_new_round(calculator_with_series_a(),
                            NewRoundTerms(amount=1_000, price=30.0, class_name="Series A"))


class TestAntiDilution(unittest.TestCase):

    def test_should_apply_broad_based_weighted_average(self):
        result = apply_new_round(calculator_with_series_a(), NewRoundTerms(amount=1_000_000, price=10.0))
        # A = 1,000,000; C = 1,000,000 / 10 = 100,000; B = 1,000,000 / 20 = 50,000
        # CP2 = 20 * (1,000,000 + 50,000) / (1,000,000 + 100,000) = 20 * 1.05 / 1.1 = 19.090909...
        # shares_after = floor(100,000 * 20 / 19.0909...) = floor(104,761.90) = 104,761
        self.assertEqual(len(result.adjustments), 1)
        adj = result.adjustments[0]
        self.assertIsInstance(adj, AntiDilutionAdjustment)
        self.assertEqual(adj.class_name, "Series A")
        self.assertEqual(adj.ad_type, AntiDilutionType.WEIGHTED_AVERAGE)
        self.assertAlmostEqual(adj.original_price, 20.0)
        self.assertAlmostEqual(adj.adjusted_price, 20 * 1_050_000 / 1_100_000)
        self.assertEqual(adj.shares_before, 100_000)
        self.assertEqual(adj.shares_after, 104_761)

        series_a = find_class(result.calculator, "Series A")
        self.assertEqual(series_a.shares, 104_761)
        # Preference amount unchanged
        self.assertEqual(series_a.invested, 2_000_000)
        self.assertEqual(series_a.preference_multiple, 1.0)
        self.assertEqual(series_a.priority, 1)
        # post money = price * (pre-round FD + new shares) = 10 * (1,000,000 + 100,000) = 11,000,000
        # (anti-dilution shares are extra dilution, not part of the headline post-money)
        self.assertAlmostEqual(result.post_money, 11_000_000)
        self.assertEqual(result.pre_money_fd_shares, 1_000_000)

    def test_should_skip_weighted_average_when_rounding_would_raise_conversion_price(self):
        # CP1 = 20, price 19.99, amount 30: C = floor(30 / 19.99) = 1, B = 30 / 20 = 1.5
        # CP2 = 20 * (1,000,000 + 1.5) / (1,000,000 + 1) > 20 -> would cut shares; must be skipped
        result = apply_new_round(calculator_with_series_a(), NewRoundTerms(amount=30, price=19.99))
        self.assertEqual(result.adjustments, [])
        self.assertEqual(find_class(result.calculator, "Series A").shares, 100_000)

    def test_should_apply_full_ratchet(self):
        result = apply_new_round(calculator_with_series_a(AntiDilutionType.FULL_RATCHET),
                                 NewRoundTerms(amount=1_000_000, price=10.0))
        adj = result.adjustments[0]
        # CP2 = 10; shares_after = 100,000 * 20 / 10 = 200,000
        self.assertEqual(adj.ad_type, AntiDilutionType.FULL_RATCHET)
        self.assertAlmostEqual(adj.adjusted_price, 10.0)
        self.assertEqual(adj.shares_after, 200_000)
        self.assertEqual(find_class(result.calculator, "Series A").shares, 200_000)

    def test_should_not_adjust_when_price_not_below_cp1(self):
        for price in (20.0, 25.0):
            with self.subTest(price=price):
                result = apply_new_round(calculator_with_series_a(), NewRoundTerms(amount=1_000_000, price=price))
                self.assertEqual(result.adjustments, [])
                self.assertEqual(find_class(result.calculator, "Series A").shares, 100_000)

    def test_should_not_adjust_when_ad_type_none(self):
        result = apply_new_round(calculator_with_series_a(AntiDilutionType.NONE),
                                 NewRoundTerms(amount=1_000_000, price=10.0))
        self.assertEqual(result.adjustments, [])
        self.assertEqual(find_class(result.calculator, "Series A").shares, 100_000)

    def test_should_never_adjust_common_options_or_warrants(self):
        calc = WaterfallCalculator()
        # CP1 = 20 for each, above round price 10, all marked WA
        for name, ptype in (("Common", PreferenceType.COMMON), ("Options", PreferenceType.OPTION),
                            ("Warrants", PreferenceType.WARRANT)):
            calc.add_share_class(ShareClass(name, 100_000, 2_000_000, ptype,
                                            anti_dilution_type=AntiDilutionType.WEIGHTED_AVERAGE))
        result = apply_new_round(calc, NewRoundTerms(amount=1_000_000, price=10.0))
        self.assertEqual(result.adjustments, [])
        for name in ("Common", "Options", "Warrants"):
            self.assertEqual(find_class(result.calculator, name).shares, 100_000)

    def test_should_adjust_participating_preferred(self):
        calc = WaterfallCalculator()
        calc.add_share_class(ShareClass("Common", 900_000, 0, PreferenceType.COMMON))
        calc.add_share_class(ShareClass("Series A", 100_000, 2_000_000, PreferenceType.PARTICIPATING,
                                        priority=1, anti_dilution_type=AntiDilutionType.FULL_RATCHET))
        result = apply_new_round(calc, NewRoundTerms(amount=1_000_000, price=10.0))
        # Full ratchet: 100,000 * 20 / 10 = 200,000
        self.assertEqual(find_class(result.calculator, "Series A").shares, 200_000)

    def test_should_adjust_each_holding_separately(self):
        holdings = [InvestorHolding("Alice", 60_000, 1_200_000), InvestorHolding("Bob", 40_000, 800_000)]
        result = apply_new_round(calculator_with_series_a(holdings=holdings),
                                 NewRoundTerms(amount=1_000_000, price=10.0))
        # ratio CP1/CP2 = 1,100,000 / 1,050,000 = 1.047619...
        # Alice: floor(60,000 * 1.047619) = floor(62,857.14) = 62,857
        # Bob:   floor(40,000 * 1.047619) = floor(41,904.76) = 41,904
        series_a = find_class(result.calculator, "Series A")
        self.assertEqual(holding_shares(series_a), {"Alice": 62_857, "Bob": 41_904})
        # class shares = 62,857 + 41,904 = 104,761
        self.assertEqual(series_a.shares, 104_761)
        self.assertEqual(result.adjustments[0].shares_after, 104_761)
        invested = {h.investor_name: h.invested for h in series_a.investor_holdings}
        self.assertEqual(invested, {"Alice": 1_200_000, "Bob": 800_000})


class TestImmutability(unittest.TestCase):

    def test_should_not_mutate_original_calculator(self):
        holdings = [InvestorHolding("Alice", 60_000, 1_200_000), InvestorHolding("Bob", 40_000, 800_000)]
        calc = calculator_with_series_a(holdings=holdings)
        original_classes = list(calc.share_classes)
        result = apply_new_round(calc, NewRoundTerms(amount=1_000_000, price=10.0,
                                                     allocations={"Alice": 100_000}))
        self.assertIsNot(result.calculator, calc)
        self.assertEqual(len(calc.share_classes), 2)
        self.assertEqual([sc.name for sc in calc.share_classes], ["Common", "Series A"])
        self.assertTrue(all(a is b for a, b in zip(calc.share_classes, original_classes)))
        series_a = find_class(calc, "Series A")
        self.assertEqual(series_a.shares, 100_000)
        self.assertEqual(holding_shares(series_a), {"Alice": 60_000, "Bob": 40_000})
        self.assertEqual(len(result.calculator.share_classes), 3)


def first_senior_investor(calculator):
    """Name of an investor in the most senior funded class, read from data, never hard-coded."""
    funded = [sc for sc in calculator.share_classes if sc.investor_holdings and sc.invested > 0]
    return max(funded, key=lambda sc: sc.priority).investor_holdings[0].investor_name


class TestInvestorCapTableSmoke(unittest.TestCase):

    INV_CSV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "inv.csv")

    @unittest.skipUnless(os.path.exists(INV_CSV), "inv.csv not present")
    def test_should_apply_round_to_real_investor_cap_table(self):
        calc = parse_cap_table_csv(self.INV_CSV)
        investor = first_senior_investor(calc)
        terms = NewRoundTerms(amount=5_000_000, pre_money=20_000_000, allocations={investor: 1_000_000})
        result = apply_new_round(calc, terms)

        distribution = result.calculator.calculate_distribution(50_000_000)
        self.assertAlmostEqual(sum(distribution.values()), 50_000_000, delta=1.0)
        new_class = find_class(result.calculator, "New Round")
        self.assertIn(investor, holding_shares(new_class))
        self.assertIn("New Investors", holding_shares(new_class))


if __name__ == "__main__":
    unittest.main()
