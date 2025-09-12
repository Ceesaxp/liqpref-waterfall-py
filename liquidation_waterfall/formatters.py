"""
Output formatting utilities for liquidation preference analysis.

This module provides functions to format cap table summaries and waterfall
analysis results in various human-readable formats.
"""

from typing import Dict, List

from .core import PreferenceType, WaterfallCalculator


def format_cap_table_summary(calculator: WaterfallCalculator) -> str:
    """
    Format a summary of the cap table.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes

    Returns:
        Formatted string showing cap table summary
    """
    lines = []
    lines.append("Cap Table Summary")
    lines.append("=" * 80)

    total_shares = sum(sc.shares for sc in calculator.share_classes)
    total_invested = sum(sc.invested for sc in calculator.share_classes)

    # Sort by priority for display
    sorted_classes = sorted(
        calculator.share_classes, key=lambda x: x.priority, reverse=True
    )

    lines.append(
        f"{'Series':<12} {'Stack':<5} {'Shares':<12} {'Price':<10} {'Invested':<18} {'Type':<17} {'Cap':<8} {'Ownership':<7}"
    )
    lines.append("-" * 100)

    for sc in sorted_classes:
        ownership_pct = sc.shares / total_shares * 100
        pref_type = sc.preference_type.value.replace("_", " ").title()
        price = sc.invested / sc.shares if sc.shares > 0 and sc.invested > 0 else 0
        cap_str = f"{sc.participation_cap:.1f}x" if sc.participation_cap else "None"

        lines.append(
            f"{sc.name:<12} {sc.stack_order:<5} {sc.shares:>12,} ${price:>9.4f} ${sc.invested:>17,.2f} {pref_type:<17} {cap_str:<8} {ownership_pct:>3.1f}%"
        )

    lines.append("-" * 100)
    lines.append(
        f"{'Total':<12} {'':>5} {total_shares:<12,} {'':>10} ${total_invested:<14,.2f}"
    )
    lines.append("")

    return "\n".join(lines)


def format_waterfall_analysis(
    calculator: WaterfallCalculator,
    exit_values: List[float],
    conversion_algorithm: str = "nash",
) -> str:
    """
    Format waterfall analysis for given exit values.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes
        exit_values: List of exit values to analyze
        conversion_algorithm: Algorithm to use for conversion decisions

    Returns:
        Formatted string showing waterfall analysis across all exit values
    """
    lines = []
    lines.append("Waterfall Analysis")
    lines.append("=" * 120)

    # Header with exit values
    header = f"{'Series':<18} {'Type':<17} {'Invested':<12}"
    for exit_value in exit_values:
        header += f"${exit_value/1000000:>10.0f}M"
    lines.append(header)
    lines.append("-" * 120)

    # Calculate distributions for each exit value
    all_distributions = []
    for exit_value in exit_values:
        distribution = calculator.calculate_distribution(
            exit_value, conversion_algorithm
        )
        all_distributions.append(distribution)

    # Print results for each share class
    sorted_classes = sorted(
        calculator.share_classes, key=lambda x: x.priority, reverse=True
    )

    for sc in sorted_classes:
        pref_type = sc.preference_type.value.replace("_", " ").title()
        row = f"{sc.name:<18} {pref_type:<17} ${sc.invested/1000000:<11.2f}M"

        for distribution in all_distributions:
            amount = distribution.get(sc.name, 0)
            row += f"${amount/1000000:>10.2f}M"
        lines.append(row)

    # Print totals
    lines.append("-" * 120)
    total_invested = sum(sc.invested for sc in calculator.share_classes)
    row = f"{'Total':<18} {'':>17} ${total_invested/1000000:<11.2f}M"
    for distribution in all_distributions:
        total = sum(distribution.values())
        row += f"${total/1000000:>10.2f}M"
    lines.append(row)
    lines.append("")

    return "\n".join(lines)


def format_conversion_analysis(
    calculator: WaterfallCalculator,
    exit_values: List[float],
    conversion_algorithm: str = "nash",
) -> str:
    """
    Format conversion analysis showing which share classes convert at each exit value.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes
        exit_values: List of exit values to analyze

    Returns:
        Formatted string showing conversion decisions and rationale
    """
    lines = []
    lines.append("Conversion Analysis")
    lines.append("-" * 60)

    # Calculate distributions for each exit value
    all_distributions = []
    for exit_value in exit_values:
        distribution = calculator.calculate_distribution(
            exit_value, conversion_algorithm
        )
        all_distributions.append(distribution)

    for i, exit_value in enumerate(exit_values):
        lines.append(f"At ${exit_value/1000000:.0f}M exit:")
        distribution = all_distributions[i]

        # Check which classes actually converted based on distribution
        # total_shares = sum(sc.shares for sc in calculator.share_classes)
        converted = []

        for sc in calculator.share_classes:
            if sc.preference_type != PreferenceType.COMMON and sc.convertible:
                liquidation_amount = sc.invested * sc.preference_multiple
                actual_amount = distribution.get(sc.name, 0)

                # For non-participating: check if they got more than liquidation preference
                # For participating: they don't convert, but may hit their cap
                if sc.preference_type == PreferenceType.NON_PARTICIPATING:
                    if actual_amount > liquidation_amount * 1.01:  # 1% tolerance
                        converted.append(
                            f"{sc.name} (${liquidation_amount/1000000:.2f}M → ${actual_amount/1000000:.2f}M)"
                        )
                elif sc.preference_type == PreferenceType.PARTICIPATING:
                    # Check if they hit their cap
                    if (
                        sc.participation_cap
                        and actual_amount >= sc.invested * sc.participation_cap * 0.99
                    ):
                        converted.append(
                            f"{sc.name} (capped at ${actual_amount/1000000:.2f}M)"
                        )

        if converted:
            lines.append(f"  Converted to common: {', '.join(converted)}")
        else:
            lines.append("  No conversions")
        lines.append("")

    return "\n".join(lines)


def format_detailed_analysis(
    calculator: WaterfallCalculator,
    exit_value: float,
    conversion_algorithm: str = "nash",
) -> str:
    """
    Format a detailed step-by-step analysis of the waterfall calculation.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes
        exit_value: Single exit value to analyze in detail

    Returns:
        Formatted string showing step-by-step waterfall calculation
    """
    lines = []
    lines.append(f"Detailed Waterfall Analysis: ${exit_value/1000000:.1f}M Exit")
    lines.append("=" * 80)

    distribution = calculator.calculate_distribution(exit_value)

    # Show the priority structure
    lines.append("Priority Structure:")
    lines.append("-" * 40)

    preferred_classes = [
        sc
        for sc in calculator.share_classes
        if sc.preference_type != PreferenceType.COMMON
    ]

    if preferred_classes:
        priority_groups = {}
        for sc in preferred_classes:
            if sc.priority not in priority_groups:
                priority_groups[sc.priority] = []
            priority_groups[sc.priority].append(sc)

        for priority in sorted(priority_groups.keys(), reverse=True):
            group = priority_groups[priority]
            total_lp = sum(sc.invested * sc.preference_multiple for sc in group)
            lines.append(
                f"Priority {priority}: ${total_lp/1000000:.2f}M total liquidation preference"
            )
            for sc in group:
                lp_amount = sc.invested * sc.preference_multiple
                lines.append(
                    f"  - {sc.name}: ${lp_amount/1000000:.2f}M ({sc.preference_multiple}x)"
                )
        lines.append("")

    # Show final distribution
    lines.append("Final Distribution:")
    lines.append("-" * 40)

    sorted_classes = sorted(
        calculator.share_classes, key=lambda x: x.priority, reverse=True
    )

    for sc in sorted_classes:
        amount = distribution.get(sc.name, 0)
        pref_type = sc.preference_type.value.replace("_", " ").title()
        lines.append(f"{sc.name:<15} ({pref_type:<17}): ${amount/1000000:>8.2f}M")

    lines.append("-" * 40)
    total = sum(distribution.values())
    lines.append(f"{'Total':<35}: ${total/1000000:>8.2f}M")

    return "\n".join(lines)


def format_investor_analysis(
    calculator: WaterfallCalculator,
    exit_values: List[float],
    conversion_algorithm: str = "nash",
) -> str:
    """
    Format waterfall analysis aggregated by individual investors.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes
        exit_values: List of exit values to analyze
        conversion_algorithm: Algorithm to use for conversion decisions

    Returns:
        Formatted string showing waterfall analysis by investor across all exit values
    """
    lines = []
    lines.append("Investor Waterfall Analysis")
    lines.append("=" * 120)

    # Check if we have investor data
    has_investor_data = any(sc.has_investor_data() for sc in calculator.share_classes)
    if not has_investor_data:
        lines.append(
            "No individual investor data available. Use class-based analysis instead."
        )
        return "\n".join(lines)

    # Aggregate all investors across share classes
    investor_data = {}

    for sc in calculator.share_classes:
        if sc.has_investor_data():
            for holding in sc.investor_holdings:
                if holding.investor_name not in investor_data:
                    investor_data[holding.investor_name] = {
                        "total_invested": 0,
                        "holdings": [],
                    }
                investor_data[holding.investor_name][
                    "total_invested"
                ] += holding.invested
                investor_data[holding.investor_name]["holdings"].append(
                    {
                        "share_class": sc.name,
                        "shares": holding.shares,
                        "invested": holding.invested,
                    }
                )
        else:
            # Handle classes without investor breakdown (treat as single entity)
            class_name = f"{sc.name} (Class Total)"
            investor_data[class_name] = {
                "total_invested": sc.invested,
                "holdings": [
                    {
                        "share_class": sc.name,
                        "shares": sc.shares,
                        "invested": sc.invested,
                    }
                ],
            }

    # Header with exit values
    header = f"{'Investor':<25} {'Total Invested':<15}"
    for exit_value in exit_values:
        header += f"${exit_value/1000000:>12.0f}M"
    lines.append(header)
    lines.append("-" * 120)

    # Calculate distributions for each exit value
    all_distributions = []
    for exit_value in exit_values:
        distribution = calculator.calculate_distribution(
            exit_value, conversion_algorithm
        )
        all_distributions.append(distribution)

    # Calculate investor returns
    for investor_name in sorted(investor_data.keys()):
        investor = investor_data[investor_name]
        row = f"{investor_name:<25} ${investor['total_invested']/1000000:<14.2f}M"

        # For each exit value, sum up this investor's returns across all their holdings
        for distribution in all_distributions:
            total_return = 0

            for holding in investor["holdings"]:
                sc_name = holding["share_class"]
                sc_total_amount = distribution.get(sc_name, 0)

                # Find the share class to get total shares
                sc = next(
                    (s for s in calculator.share_classes if s.name == sc_name), None
                )
                if sc and sc.shares > 0:
                    # Calculate pro-rata share of class distribution
                    pro_rata_share = holding["shares"] / sc.shares
                    investor_amount = sc_total_amount * pro_rata_share
                    total_return += investor_amount

            row += f"${total_return/1000000:>12.2f}M"
        lines.append(row)

    # Print totals
    lines.append("-" * 120)
    total_invested = sum(data["total_invested"] for data in investor_data.values())
    row = f"{'Total':<25} ${total_invested/1000000:<14.2f}M"
    for distribution in all_distributions:
        total = sum(distribution.values())
        row += f"${total/1000000:>12.2f}M"
    lines.append(row)
    lines.append("")

    return "\n".join(lines)


def format_investor_detail_analysis(
    calculator: WaterfallCalculator,
    exit_value: float,
    conversion_algorithm: str = "nash",
) -> str:
    """
    Format a detailed analysis showing each investor's holdings and returns by share class.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes
        exit_value: Single exit value to analyze in detail
        conversion_algorithm: Algorithm to use for conversion decisions

    Returns:
        Formatted string showing detailed investor breakdown
    """
    lines = []
    lines.append(f"Detailed Investor Analysis: ${exit_value/1000000:.1f}M Exit")
    lines.append("=" * 100)

    # Check if we have investor data
    has_investor_data = any(sc.has_investor_data() for sc in calculator.share_classes)
    if not has_investor_data:
        lines.append(
            "No individual investor data available. Use class-based analysis instead."
        )
        return "\n".join(lines)

    # Calculate distribution
    distribution = calculator.calculate_distribution(exit_value, conversion_algorithm)

    # Aggregate all investors
    investor_data = {}

    for sc in calculator.share_classes:
        if sc.has_investor_data():
            for holding in sc.investor_holdings:
                if holding.investor_name not in investor_data:
                    investor_data[holding.investor_name] = {
                        "total_invested": 0,
                        "total_return": 0,
                        "holdings": [],
                    }

                # Calculate this holding's return
                sc_total_amount = distribution.get(sc.name, 0)
                pro_rata_share = holding.shares / sc.shares if sc.shares > 0 else 0
                holding_return = sc_total_amount * pro_rata_share

                investor_data[holding.investor_name][
                    "total_invested"
                ] += holding.invested
                investor_data[holding.investor_name]["total_return"] += holding_return
                investor_data[holding.investor_name]["holdings"].append(
                    {
                        "share_class": sc.name,
                        "shares": holding.shares,
                        "invested": holding.invested,
                        "return": holding_return,
                        "ownership_pct": pro_rata_share * 100,
                    }
                )

    # Display results
    for investor_name in sorted(investor_data.keys()):
        investor = investor_data[investor_name]
        multiple = (
            investor["total_return"] / investor["total_invested"]
            if investor["total_invested"] > 0
            else 0
        )

        lines.append(f"\n{investor_name}:")
        lines.append(f"  Total Invested: ${investor['total_invested']/1000000:.2f}M")
        lines.append(
            f"  Total Return:   ${investor['total_return']/1000000:.2f}M ({multiple:.2f}x)"
        )
        lines.append(f"  Holdings:")
        lines.append(
            f"    {'Class':<15} {'Shares':<12} {'Invested':<12} {'Return':<12} {'Own%':<6}"
        )
        lines.append(f"    {'-'*15} {'-'*12} {'-'*12} {'-'*12} {'-'*6}")

        for holding in investor["holdings"]:
            lines.append(
                f"    {holding['share_class']:<15} {holding['shares']:>12,} "
                f"${holding['invested']/1000000:>11.2f}M ${holding['return']/1000000:>11.2f}M "
                f"{holding['ownership_pct']:>5.1f}%"
            )

    return "\n".join(lines)


def format_investor_summary_report(
    calculator: WaterfallCalculator,
    exit_values: List[float],
    conversion_algorithm: str = "nash",
    full_names: bool = False,
) -> str:
    """
    Format a concise investor summary report across multiple exit values with OTM indicators.

    Args:
        calculator: WaterfallCalculator instance with loaded share classes
        exit_values: List of exit values to analyze
        conversion_algorithm: Algorithm to use for conversion decisions
        full_names: If False, truncate long investor names to fit field width

    Returns:
        Formatted string showing investor returns across exit values with 'OTM' for zero returns
    """
    lines = []
    lines.append("Investor Summary Report")
    lines.append("=" * 100)

    # Check if we have investor data
    has_investor_data = any(sc.has_investor_data() for sc in calculator.share_classes)
    if not has_investor_data:
        lines.append(
            "No individual investor data available. Use class-based analysis instead."
        )
        return "\n".join(lines)

    # Aggregate all investors across share classes
    investor_data = {}

    for sc in calculator.share_classes:
        if sc.has_investor_data():
            for holding in sc.investor_holdings:
                if holding.investor_name not in investor_data:
                    investor_data[holding.investor_name] = {"holdings": []}
                investor_data[holding.investor_name]["holdings"].append(
                    {
                        "share_class": sc.name,
                        "shares": holding.shares,
                        "invested": holding.invested,
                    }
                )
        else:
            # Handle classes without investor breakdown (treat as single entity)
            class_name = f"{sc.name} (Class Total)"
            investor_data[class_name] = {
                "holdings": [
                    {
                        "share_class": sc.name,
                        "shares": sc.shares,
                        "invested": sc.invested,
                    }
                ]
            }

    # Calculate distributions for each exit value
    all_distributions = []
    for exit_value in exit_values:
        distribution = calculator.calculate_distribution(
            exit_value, conversion_algorithm
        )
        all_distributions.append(distribution)

    # Calculate investor returns for each exit value
    investor_returns = {}
    for investor_name in investor_data.keys():
        investor_returns[investor_name] = []

        for distribution in all_distributions:
            total_return = 0

            for holding in investor_data[investor_name]["holdings"]:
                sc_name = holding["share_class"]
                sc_total_amount = distribution.get(sc_name, 0)

                # Find the share class to get total shares
                sc = next(
                    (s for s in calculator.share_classes if s.name == sc_name), None
                )
                if sc and sc.shares > 0:
                    # Calculate pro-rata share of class distribution
                    pro_rata_share = holding["shares"] / sc.shares
                    investor_amount = sc_total_amount * pro_rata_share
                    total_return += investor_amount

            investor_returns[investor_name].append(total_return)

    # Build header with exit values
    header = f"{'Investor':<30}"
    for exit_value in exit_values:
        header += f" ${exit_value/1000000:>9.0f}M"
    lines.append(header)
    lines.append("=" * 100)

    # Sort investors by their total return at the highest exit value
    max_exit_returns = [
        (name, returns[-1]) for name, returns in investor_returns.items()
    ]
    sorted_investors = sorted(max_exit_returns, key=lambda x: x[1], reverse=True)

    # Display results for each investor
    for investor_name, _ in sorted_investors:
        returns = investor_returns[investor_name]

        # Truncate long investor names unless full_names is True
        display_name = investor_name
        if not full_names and len(investor_name) > 30:
            display_name = investor_name[:27] + "..."

        row = f"{display_name:<30}"

        for return_amount in returns:
            if return_amount < 1000:  # Less than $1K is considered "out of the money"
                row += f"{'OTM':>12}"
            else:
                row += f" ${return_amount/1000000:>9.2f}M"

        lines.append(row)

    # Add separator and totals
    lines.append("-" * 100)
    totals_row = f"{'Total':<30}"
    for distribution in all_distributions:
        total = sum(distribution.values())
        totals_row += f"${total/1000000:>10.2f}M"
    lines.append(totals_row)
    lines.append("")

    return "\n".join(lines)
