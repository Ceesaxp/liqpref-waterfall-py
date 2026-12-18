"""
Liquidation Preference Waterfall Calculator

A comprehensive library for modeling startup liquidation preferences,
including stacked liquidation preferences, participation rights, caps,
and conversion scenarios.

Example usage:
    >>> from liquidation_waterfall import WaterfallCalculator, ShareClass, PreferenceType
    >>> calc = WaterfallCalculator()
    >>> 
    >>> # Add share classes
    >>> common = ShareClass("Common", 1000000, 0, PreferenceType.COMMON)
    >>> preferred = ShareClass("Series A", 200000, 900000, PreferenceType.PARTICIPATING, 1.0, 2.0, 1)
    >>> 
    >>> calc.add_share_class(common)
    >>> calc.add_share_class(preferred)
    >>> 
    >>> # Calculate distribution (default: rational economic behavior)
    >>> distribution = calc.calculate_distribution(5000000)  # $5M exit
    >>> print(distribution)
    >>> 
    >>> # Or use individual conversion decisions
    >>> distribution_individual = calc.calculate_distribution(5000000, individual_conversion_decisions=True)
    >>> print(distribution_individual)
"""

from .core import (
    WaterfallCalculator,
    ShareClass,
    PreferenceType,
    AntiDilutionType
)

from .parser import (
    parse_cap_table_csv,
    parse_cap_table_dict
)

from .formatters import (
    format_cap_table_summary,
    format_waterfall_analysis,
    format_conversion_analysis,
    format_detailed_analysis,
    format_investor_analysis,
    format_investor_detail_analysis,
    format_investor_summary_report
)

from .scenario import (
    NewRoundTerms,
    RoundResult,
    AntiDilutionAdjustment,
    apply_new_round,
    fully_diluted_shares
)

from .scenario_report import (
    ExitRow,
    InvestorScenario,
    investor_payout_by_class,
    build_investor_scenario,
    render_text,
    render_csv,
    render_svg,
    render_html
)

from .solver import (
    SolveResult,
    investor_payout,
    solve_exit_for_payout,
    solve_exit_for_moic
)

__version__ = "1.0.0"
__author__ = "Liquidation Waterfall Calculator"

__all__ = [
    "WaterfallCalculator",
    "ShareClass", 
    "PreferenceType",
    "AntiDilutionType",
    "parse_cap_table_csv",
    "parse_cap_table_dict",
    "format_cap_table_summary",
    "format_waterfall_analysis", 
    "format_conversion_analysis",
    "format_detailed_analysis",
    "format_investor_analysis",
    "format_investor_detail_analysis",
    "format_investor_summary_report",
    "NewRoundTerms",
    "RoundResult",
    "AntiDilutionAdjustment",
    "apply_new_round",
    "fully_diluted_shares",
    "ExitRow",
    "InvestorScenario",
    "investor_payout_by_class",
    "build_investor_scenario",
    "render_text",
    "render_csv",
    "render_svg",
    "render_html",
    "SolveResult",
    "investor_payout",
    "solve_exit_for_payout",
    "solve_exit_for_moic"
]