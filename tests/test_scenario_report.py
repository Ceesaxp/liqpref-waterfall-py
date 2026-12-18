"""
Tests for the investor scenario report (liquidation_waterfall.scenario_report).

All expected numbers are hand-computed; the arithmetic is shown in comments.
"""

import csv
import io
import unittest
import xml.etree.ElementTree as ET

from liquidation_waterfall import (
    AntiDilutionType,
    NewRoundTerms,
    PreferenceType,
    ShareClass,
    WaterfallCalculator,
)
from liquidation_waterfall.core import InvestorHolding
from liquidation_waterfall.scenario_report import (
    build_investor_scenario,
    investor_payout_by_class,
    render_csv,
    render_html,
    render_svg,
    render_text,
)

SVG_NS = "{http://www.w3.org/2000/svg}"


def founder_alice_calculator(alice_name="Alice"):
    """
    Common: 900,000 shares, $0, all held by Founder.
    Series A: 100,000 shares, $1,000,000 (CP 10), 1x non-participating, all held by Alice.
    FD = 1,000,000. Series A AD is NONE so the round leaves it untouched.
    """
    calc = WaterfallCalculator()
    calc.add_share_class(ShareClass(
        "Common", 900_000, 0, PreferenceType.COMMON,
        investor_holdings=[InvestorHolding("Founder", 900_000, 0)],
    ))
    calc.add_share_class(ShareClass(
        "Series A", 100_000, 1_000_000, PreferenceType.NON_PARTICIPATING, 1.0,
        priority=1, stack_order=1, anti_dilution_type=AntiDilutionType.NONE,
        investor_holdings=[InvestorHolding(alice_name, 100_000, 1_000_000)],
    ))
    return calc


def round_terms(allocations=None):
    """Price 5, $1M: 200,000 new shares, senior to Series A, 1x non-participating."""
    return NewRoundTerms(
        amount=1_000_000, price=5.0,
        allocations={"Alice": 500_000} if allocations is None else allocations,
    )


EXITS = [5_000_000, 24_000_000]


class TestInvestorPayoutByClass(unittest.TestCase):

    def test_should_return_investor_share_of_each_class_payout(self):
        # Exit 5M: Series A converting would get 10% * 5M = 0.5M < 1M pref, so it takes 1M.
        payout = investor_payout_by_class(founder_alice_calculator(), "Alice", 5_000_000)
        self.assertEqual(set(payout), {"Series A"})
        self.assertAlmostEqual(payout["Series A"], 1_000_000, places=2)

    def test_should_return_empty_dict_for_unknown_investor(self):
        self.assertEqual(investor_payout_by_class(founder_alice_calculator(), "Nobody", 5_000_000), {})


class TestBuildInvestorScenario(unittest.TestCase):
    """
    After the round: New Round 200,000 shares (Alice 500,000/5 = 100,000; New Investors 100,000),
    1x non-participating, senior (priority 2). FD after = 1,200,000.

    Exit 5M before: Series A prefers its 1M pref over 10% * 5M = 0.5M  -> Alice 1.0M.
    Exit 5M after:  New Round takes 1M (converting: 200k/1.1M * 4M = 0.73M),
                    Series A takes 1M (converting: 100k/1.0M * 4M = 0.4M)
                    -> Alice 1.0M (Series A) + 1M * 100k/200k (New Round) = 1.5M.
    Exit 24M before: Series A converts, 10% * 24M = 2.4M -> Alice 2.4M.
    Exit 24M after:  everybody converts, 24M / 1.2M = $20/share
                    -> Alice 100k * 20 + 100k * 20 = 4.0M.
    """

    def setUp(self):
        self.scenario = build_investor_scenario(founder_alice_calculator(), round_terms(), "Alice", EXITS)

    def row(self, exit_value):
        return next(r for r in self.scenario.rows if r.exit_value == exit_value)

    def test_should_pay_preference_before_and_after_at_low_exit(self):
        row = self.row(5_000_000)
        self.assertAlmostEqual(row.before_payout, 1_000_000, places=2)
        self.assertAlmostEqual(row.after_payout, 1_500_000, places=2)
        self.assertAlmostEqual(row.delta, 500_000, places=2)
        self.assertEqual(set(row.before_by_class), {"Series A"})
        self.assertAlmostEqual(row.after_by_class["Series A"], 1_000_000, places=2)
        self.assertAlmostEqual(row.after_by_class["New Round"], 500_000, places=2)

    def test_should_convert_before_and_after_at_high_exit(self):
        row = self.row(24_000_000)
        self.assertAlmostEqual(row.before_payout, 2_400_000, places=2)
        self.assertAlmostEqual(row.after_payout, 4_000_000, places=2)
        self.assertAlmostEqual(row.delta, 1_600_000, places=2)

    def test_should_compute_moic_and_share_of_exit(self):
        row = self.row(24_000_000)
        # before: 2.4M / 1M invested = 2.4x; after: 4.0M / 1.5M invested = 2.6667x
        self.assertAlmostEqual(row.before_moic, 2.4)
        self.assertAlmostEqual(row.after_moic, 4.0 / 1.5)
        # 2.4M / 24M = 0.10; 4.0M / 24M = 0.16667
        self.assertAlmostEqual(row.before_pct, 0.10)
        self.assertAlmostEqual(row.after_pct, 4.0 / 24.0)

    def test_should_compute_invested_shares_and_ownership(self):
        s = self.scenario
        self.assertEqual(s.investor, "Alice")
        self.assertAlmostEqual(s.before_invested, 1_000_000)
        self.assertAlmostEqual(s.after_invested, 1_500_000)        # 1M + 0.5M allocation
        self.assertEqual(s.before_shares, 100_000)
        self.assertEqual(s.after_shares, 200_000)                  # 100k Series A + 100k New Round
        self.assertAlmostEqual(s.before_fd_pct, 0.10)              # 100k / 1.0M
        self.assertAlmostEqual(s.after_fd_pct, 200_000 / 1_200_000)
        self.assertEqual(len(s.rows), 2)
        self.assertEqual(s.round_result.new_shares, 200_000)

    def test_should_reject_unknown_investor_with_close_match(self):
        with self.assertRaises(ValueError) as ctx:
            build_investor_scenario(founder_alice_calculator(), round_terms({}), "Alise", EXITS)
        message = str(ctx.exception)
        self.assertIn("Alise", message)
        self.assertIn("Alice", message)

    def test_should_accept_new_investor_with_allocation_only(self):
        scenario = build_investor_scenario(
            founder_alice_calculator(), round_terms({"Bob": 500_000}), "Bob", EXITS)
        self.assertEqual(scenario.before_shares, 0)
        self.assertEqual(scenario.before_invested, 0)
        self.assertEqual(scenario.after_shares, 100_000)
        for row in scenario.rows:
            self.assertEqual(row.before_payout, 0)
            self.assertIsNone(row.before_moic)
            self.assertEqual(row.before_by_class, {})
        # Exit 24M: all convert at $20/share -> Bob 100k * 20 = 2.0M
        self.assertAlmostEqual(scenario.rows[1].after_payout, 2_000_000, places=2)

    def test_should_report_zero_pct_for_zero_exit(self):
        scenario = build_investor_scenario(founder_alice_calculator(), round_terms(), "Alice", [0])
        self.assertEqual(scenario.rows[0].before_pct, 0)
        self.assertEqual(scenario.rows[0].after_pct, 0)


class TestRenderCsv(unittest.TestCase):

    def test_should_write_one_numeric_row_per_exit_value(self):
        scenario = build_investor_scenario(founder_alice_calculator(), round_terms(), "Alice", EXITS)
        rows = list(csv.DictReader(io.StringIO(render_csv(scenario))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(list(rows[0])[:8], [
            "exit_value", "before_payout", "after_payout", "delta",
            "before_moic", "after_moic", "before_pct", "after_pct"])
        self.assertIn("after:New Round", rows[0])
        self.assertIn("after:Series A", rows[0])
        for row in rows:
            for value in row.values():
                float(value)
        self.assertAlmostEqual(float(rows[0]["after_payout"]), 1_500_000, places=2)
        self.assertAlmostEqual(float(rows[1]["after:New Round"]), 2_000_000, places=2)

    def test_should_leave_moic_blank_when_nothing_invested(self):
        scenario = build_investor_scenario(
            founder_alice_calculator(), round_terms({"Bob": 500_000}), "Bob", EXITS)
        rows = list(csv.DictReader(io.StringIO(render_csv(scenario))))
        self.assertEqual(rows[0]["before_moic"], "")
        float(rows[0]["after_moic"])


def table_block(text, header_word):
    """Lines of the table whose header contains header_word, up to the next blank line."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if header_word in line)
    block = []
    for line in lines[start:]:
        if not line.strip():
            break
        block.append(line)
    return block


class TestRenderText(unittest.TestCase):

    def setUp(self):
        self.scenario = build_investor_scenario(founder_alice_calculator(), round_terms(), "Alice", EXITS)
        self.text = render_text(self.scenario)

    def test_should_show_investor_price_and_exit_labels(self):
        self.assertIn("Alice", self.text)
        self.assertIn("$5.0000", self.text)          # price per share
        self.assertIn("$5.00M", self.text)           # exit 5M
        self.assertIn("$24.00M", self.text)          # exit 24M
        self.assertIn("$1.50M", self.text)           # after payout at 5M
        self.assertIn("MOIC before", self.text)

    def test_should_align_main_table_columns(self):
        block = table_block(self.text, "MOIC before")
        self.assertEqual(len(block), 4, block)       # header, rule, two exits
        self.assertEqual(len({len(line) for line in block}), 1, block)

    def test_should_align_after_round_class_table(self):
        lines = self.text.splitlines()
        section = "\n".join(lines[lines.index("After-round payout by class"):])
        block = table_block(section, "Exit Value")
        self.assertEqual(len(block), 4, block)
        self.assertIn("Series A", block[0])
        self.assertIn("New Round", block[0])
        self.assertEqual(len({len(line) for line in block}), 1, block)

    def test_should_format_small_amounts_in_thousands(self):
        self.assertIn("$500.0K", self.text)          # delta at 5M exit

    def test_should_list_anti_dilution_adjustments(self):
        calc = founder_alice_calculator()
        calc.share_classes[1].anti_dilution_type = AntiDilutionType.FULL_RATCHET
        text = render_text(build_investor_scenario(calc, round_terms(), "Alice", EXITS))
        # Series A CP 10 -> full ratchet to 5; shares 100,000 -> 200,000
        self.assertIn("Series A", text)
        self.assertIn("FR", text)
        self.assertIn("200,000", text)

    def test_should_show_placeholders_for_new_investor(self):
        scenario = build_investor_scenario(
            founder_alice_calculator(), round_terms({"Bob": 500_000}), "Bob", EXITS)
        block = table_block(render_text(scenario), "MOIC before")
        self.assertIn("n/a", block[2])
        self.assertEqual(len({len(line) for line in block}), 1, block)


def scenario_for(investor_name, exits=EXITS):
    calc = founder_alice_calculator(alice_name=investor_name)
    return build_investor_scenario(calc, round_terms({investor_name: 500_000}), investor_name, exits)


class TestRenderSvg(unittest.TestCase):

    def test_should_draw_two_series_with_legend(self):
        svg = render_svg(scenario_for("Alice"))
        self.assertTrue(svg.startswith("<svg"))
        root = ET.fromstring(svg)
        self.assertEqual(root.tag, f"{SVG_NS}svg")
        self.assertEqual(len(root.findall(f".//{SVG_NS}polyline")), 2)
        self.assertGreaterEqual(len(root.findall(f".//{SVG_NS}circle")), 4)   # 2 series x 2 exits
        texts = [t.text for t in root.iter(f"{SVG_NS}text")]
        self.assertIn("Before", texts)
        self.assertIn("After", texts)
        self.assertTrue(any(t and t.startswith("$") and t.endswith("M") for t in texts))

    def test_should_escape_investor_name(self):
        svg = render_svg(scenario_for("A&B <Capital>"))
        self.assertIn("A&amp;B &lt;Capital&gt;", svg)
        root = ET.fromstring(svg)
        self.assertTrue(any(t.text and "A&B <Capital>" in t.text for t in root.iter(f"{SVG_NS}text")))

    def test_should_plot_points_in_exit_order_with_higher_payout_higher_up(self):
        root = ET.fromstring(render_svg(scenario_for("Alice", exits=[24_000_000, 5_000_000])))
        for polyline in root.findall(f".//{SVG_NS}polyline"):
            points = [tuple(map(float, p.split(","))) for p in polyline.get("points").split()]
            xs = [x for x, _ in points]
            self.assertEqual(xs, sorted(xs))
            # payouts at 24M exceed those at 5M, so the right point sits higher (smaller y)
            self.assertLess(points[1][1], points[0][1])

    def test_should_handle_single_exit_and_zero_payouts(self):
        ET.fromstring(render_svg(scenario_for("Alice", exits=[0])))
        ET.fromstring(render_svg(scenario_for("Alice", exits=[5_000_000])))


class TestRenderHtml(unittest.TestCase):

    def test_should_produce_complete_document(self):
        html_doc = render_html(scenario_for("Alice"))
        self.assertTrue(html_doc.startswith("<!DOCTYPE html>"))
        self.assertIn("<title>", html_doc)
        self.assertIn("<table", html_doc)
        self.assertIn("<svg", html_doc)
        self.assertIn("$5.0000", html_doc)
        self.assertIn("$24.00M", html_doc)

    def test_should_escape_user_text(self):
        html_doc = render_html(scenario_for("A&B <Capital>"))
        self.assertNotIn("<Capital>", html_doc)
        self.assertIn("A&amp;B &lt;Capital&gt;", html_doc)


if __name__ == "__main__":
    unittest.main()
