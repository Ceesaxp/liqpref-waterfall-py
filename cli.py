#!/usr/bin/env python3
"""
Liquidation Preference Waterfall (LPW) - Command Line Interface

A standalone application for calculating liquidation preference waterfalls
from CSV cap tables. This tool models how proceeds from a company sale are
distributed among different classes of shareholders based on their liquidation
preferences, participation rights, and conversion options.

Usage:
    cli.py cap_table.csv --exit-values 15M 25M 50M 100M
    cli.py cap_table.csv --summary --detailed
    cli.py cap_table.csv --exit-values 200M --conversion-algorithm individual
"""

import argparse
import sys
from typing import List, Optional
from liquidation_waterfall import (
    parse_cap_table_csv,
    AntiDilutionType,
    NewRoundTerms,
    apply_new_round,
    build_investor_scenario,
    solve_exit_for_moic,
    render_text,
    render_csv,
    render_svg,
    render_html,
    format_cap_table_summary,
    format_waterfall_analysis,
    format_conversion_analysis,
    format_detailed_analysis,
    format_investor_analysis,
    format_investor_detail_analysis,
    format_investor_summary_report
)
from liquidation_waterfall.scenario_report import format_money, format_moic, text_table


def parse_exit_values(exit_values: List[str]) -> List[float]:
    """
    Parse exit values from command line strings.
    
    Supports formats like:
    - "15M" or "15m" -> 15,000,000
    - "1.5B" or "1.5b" -> 1,500,000,000  
    - "25000000" -> 25,000,000
    
    Args:
        exit_values: List of exit value strings
        
    Returns:
        List of float values in dollars
        
    Raises:
        ValueError: If any exit value cannot be parsed
    """
    parsed_values = []
    
    for value_str in exit_values:
        value_str = value_str.strip().upper()
        
        try:
            if value_str.endswith('M'):
                # Million
                base_value = float(value_str[:-1])
                parsed_values.append(base_value * 1_000_000)
            elif value_str.endswith('B'):
                # Billion
                base_value = float(value_str[:-1])
                parsed_values.append(base_value * 1_000_000_000)
            elif value_str.endswith('K'):
                # Thousand
                base_value = float(value_str[:-1])
                parsed_values.append(base_value * 1_000)
            else:
                # Raw number
                parsed_values.append(float(value_str))
        except ValueError:
            raise ValueError(f"Invalid exit value format: {value_str}")
    
    return parsed_values


SCENARIO_RENDERERS = {
    'text': render_text,
    'csv': render_csv,
    'html': render_html,
    'chart': render_svg,
}


class ScenarioArgumentError(ValueError):
    """Invalid or inconsistent scenario-mode flags."""


def parse_amount(flag: str, raw: Optional[str]) -> Optional[float]:
    """Parse one 15M / 1.5B / 500K style amount, naming the flag on error."""
    if raw is None:
        return None
    try:
        return parse_exit_values([raw])[0]
    except ValueError:
        raise ScenarioArgumentError(f"Invalid {flag} value: {raw!r}")


def build_round_terms(args) -> NewRoundTerms:
    """Translate scenario-mode flags into NewRoundTerms, validating flag combinations."""
    if not args.investor:
        raise ScenarioArgumentError("--investor is required when --round-amount is given")
    if (args.pre_money is None) == (args.round_price is None):
        raise ScenarioArgumentError("Give exactly one of --pre-money or --round-price")
    investor_amount = parse_amount('--investor-amount', args.investor_amount) or 0.0
    return NewRoundTerms(
        amount=parse_amount('--round-amount', args.round_amount),
        pre_money=parse_amount('--pre-money', args.pre_money),
        price=parse_amount('--round-price', args.round_price),
        class_name=args.round_name,
        preference_multiple=args.round_multiple,
        participating=args.round_participating,
        participation_cap=args.round_cap,
        seniority=args.round_seniority,
        anti_dilution_type=AntiDilutionType(args.round_ad),
        allocations={args.investor: investor_amount} if investor_amount else {},
    )


def run_scenario(args, calculator, exit_values: List[float]) -> int:
    """Scenario mode: one investor's payouts before vs after a new round."""
    try:
        terms = build_round_terms(args)
        scenario = build_investor_scenario(calculator, terms, args.investor, exit_values,
                                           args.conversion_algorithm)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    output = SCENARIO_RENDERERS[args.format](scenario)
    if args.output:
        try:
            with open(args.output, 'w', encoding='utf-8', newline='') as f:
                f.write(output)
        except OSError as e:
            print(f"Error writing '{args.output}': {e}", file=sys.stderr)
            return 1
        print(f"Wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(output)
    return 0


def parse_target_moic(raw: str) -> float:
    """Parse --target-moic as a positive number."""
    try:
        value = float(raw)
    except ValueError:
        raise ScenarioArgumentError(f"Invalid --target-moic value: {raw!r}")
    if not value > 0:
        raise ScenarioArgumentError(f"--target-moic must be positive, got {raw!r}")
    return value


def run_solver(args, calculator) -> int:
    """Solver mode: minimum exit at which --investor reaches --target-moic.

    With --round-amount the solve runs on the post-round cap table, so the
    investor's allocation in the round counts toward their invested basis.
    """
    try:
        if not args.investor:
            raise ScenarioArgumentError("--investor is required when --target-moic is given")
        target_moic = parse_target_moic(args.target_moic)
        invested = parse_amount('--invested', args.invested)
        tolerance = parse_amount('--tolerance', args.tolerance)
        round_label = None
        if args.round_amount is not None:
            terms = build_round_terms(args)
            round_result = apply_new_round(calculator, terms)
            calculator = round_result.calculator
            round_label = (f"after {terms.class_name!r} ({format_money(terms.amount)} at "
                           f"${round_result.price:,.4f}/share)")
        result = solve_exit_for_moic(calculator, args.investor, target_moic, invested=invested,
                                     algo=args.conversion_algorithm, tolerance=tolerance)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    sys.stdout.write(format_solve_result(result, target_moic, invested is not None,
                                         round_label, args.conversion_algorithm))
    return 0


def format_solve_result(result, target_moic: float, invested_overridden: bool,
                        round_label: Optional[str], algo: str) -> str:
    """Plain-text solver report: inputs, required exit, achieved MOIC, payout by class."""
    basis_source = "override" if invested_overridden else "from cap table"
    items = [
        ("Investor", result.investor),
        ("Cap table", round_label or "current"),
        ("Target MOIC", format_moic(target_moic)),
        ("Invested basis", f"{format_money(result.invested)} ({basis_source})"),
        ("Target payout", format_money(result.target_payout)),
        ("Required exit", f"{format_money(result.exit_value)} (${result.exit_value:,.0f})"),
        ("Payout at exit", format_money(result.payout)),
        ("Achieved MOIC", format_moic(result.moic)),
        ("Conversion algorithm", algo),
    ]
    label_width = max(len(label) for label, _ in items)
    title = f"Target MOIC Solver: {result.investor}"
    lines = [title, "=" * len(title), ""]
    lines += [f"{label + ':':<{label_width + 1}}  {value}" for label, value in items]
    rows = [[name, format_money(amount)] for name, amount in result.payout_by_class.items()]
    lines += ["", "Payout by class at required exit"] + text_table(["Class", "Payout"], rows)
    if result.non_monotonic:
        lines += ["", "Warning: the investor's payout falls as the exit value rises somewhere at or "
                      "below the required exit; the exit shown is the smallest that meets the target."]
    return "\n".join(lines) + "\n"


def add_solver_arguments(parser: argparse.ArgumentParser) -> None:
    """Flags for target-MOIC solver mode, which --target-moic switches on."""
    group = parser.add_argument_group(
        'target MOIC solver',
        'Find the minimum exit value at which --investor reaches a target MOIC. Enabled by '
        '--target-moic. With --round-amount, solves on the cap table after the round.')
    group.add_argument('--target-moic', metavar='X',
                       help='Target multiple on invested capital (> 0); enables solver mode')
    group.add_argument('--invested', metavar='AMT',
                       help='Override the invested basis for MOIC (default: sum of the '
                            'investor\'s holdings in the cap table)')
    group.add_argument('--tolerance', metavar='AMT', default='1000',
                       help='Precision of the solved exit value (default: 1000)')


def add_scenario_arguments(parser: argparse.ArgumentParser) -> None:
    """Flags for new-round scenario mode, which --round-amount switches on."""
    group = parser.add_argument_group(
        'new-round scenario',
        'Compare one investor\'s payouts on today\'s cap table with the cap table after a '
        'hypothetical financing round. Enabled by --round-amount. Amounts accept 15M, 1.5B, 500K.')
    group.add_argument('--investor', metavar='NAME',
                       help='Investor to report on (required in scenario mode)')
    group.add_argument('--round-amount', metavar='AMT',
                       help='Total new money raised in the round; enables scenario mode')
    group.add_argument('--pre-money', metavar='AMT',
                       help='Pre-money valuation; price = pre-money / fully diluted shares')
    group.add_argument('--round-price', metavar='PRICE',
                       help='Price per share of the new round (instead of --pre-money)')
    group.add_argument('--investor-amount', metavar='AMT', default='0',
                       help='How much --investor puts into the round (default: 0)')
    group.add_argument('--round-name', default='New Round',
                       help='Name of the new share class (default: "New Round")')
    group.add_argument('--round-multiple', type=float, default=1.0,
                       help='Liquidation preference multiple of the new class (default: 1.0)')
    group.add_argument('--round-participating', action='store_true',
                       help='Make the new class participating preferred')
    group.add_argument('--round-cap', type=float, default=None,
                       help='Participation cap multiple of the new class (default: none)')
    group.add_argument('--round-seniority', type=int, default=None,
                       help='Stack order of the new class (default: senior to all)')
    group.add_argument('--round-ad', choices=['None', 'WA', 'FR'], default='WA',
                       help='Anti-dilution protection of the new class (default: WA)')
    group.add_argument('--format', choices=sorted(SCENARIO_RENDERERS), default='text',
                       help='Scenario output format; chart is an SVG (default: text)')
    group.add_argument('--output', metavar='PATH',
                       help='Write scenario output to PATH instead of stdout')


def main():
    """Main command line interface."""
    parser = argparse.ArgumentParser(
        description='Calculate liquidation preference waterfall from CSV cap table',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s captable.csv
  %(prog)s captable.csv --exit-values 15M 25M 50M 100M
  %(prog)s captable.csv --summary --detailed
  %(prog)s captable.csv --exit-values 1.5B --detailed
  %(prog)s captable.csv --exit-values 200M --conversion-algorithm individual
  %(prog)s captable.csv --report-by investors --investor-detail
  %(prog)s captable.csv --report-by investors --investor-summary
  %(prog)s captable.csv --report-by investors --investor-summary --full-names
  %(prog)s captable.csv --exit-values 100M --report-by investors
  %(prog)s inv.csv --investor "Acme Ventures" --round-amount 5M --pre-money 20M --investor-amount 1M
  %(prog)s inv.csv --investor "Acme Ventures" --round-amount 5M --round-price 8.5 --format html --output acme.html
  %(prog)s investors.csv --investor "Acme Ventures" --target-moic 3
  %(prog)s investors.csv --investor "Acme Ventures" --target-moic 2 --invested 1.5M --round-amount 5M --pre-money 20M --investor-amount 1M

Conversion Algorithms:
  nash (default): Nash Equilibrium with cycle detection
  heuristic: Simplified fast approach  
  individual: Each class decides independently
  collective: All classes convert together when beneficial

Exit value formats:
  15M, 15m      = 15 million
  1.5B, 1.5b    = 1.5 billion  
  500K, 500k    = 500 thousand
  25000000      = 25 million (raw number)
        """
    )
    
    parser.add_argument(
        'csv_file', 
        help='Path to cap table CSV file'
    )
    
    parser.add_argument(
        '--exit-values', 
        nargs='+', 
        default=['15M', '25M', '50M', '100M'],
        help='Exit values to analyze (default: 15M 25M 50M 100M). ' +
             'Supports formats like 15M, 1.5B, 500K, or raw numbers.'
    )
    
    parser.add_argument(
        '--summary', 
        action='store_true',
        help='Show detailed cap table summary'
    )
    
    parser.add_argument(
        '--detailed', 
        action='store_true',
        help='Show detailed step-by-step analysis for each exit value'
    )
    
    parser.add_argument(
        '--conversion-only', 
        action='store_true',
        help='Show only conversion analysis'
    )
    
    parser.add_argument(
        '--conversion-algorithm', 
        choices=['nash', 'heuristic', 'individual', 'collective'],
        default='nash',
        help='Algorithm for conversion decisions: ' +
             'nash (Nash Equilibrium with cycle detection, default), ' +
             'heuristic (simplified fast approach), ' +
             'individual (each class decides independently), ' +
             'collective (all classes convert together when beneficial)'
    )
    
    parser.add_argument(
        '--report-by',
        choices=['classes', 'investors'],
        default='classes',
        help='Report aggregation level: classes (default) or investors ' +
             '(requires investor data in CSV)'
    )
    
    parser.add_argument(
        '--investor-detail',
        action='store_true',
        help='Show detailed investor breakdown by share class ' +
             '(only applicable with --report-by investors)'
    )
    
    parser.add_argument(
        '--investor-summary',
        action='store_true',
        help='Show concise investor summary across exit values with OTM indicators ' +
             '(only applicable with --report-by investors)'
    )
    
    parser.add_argument(
        '--full-names',
        action='store_true',
        help='Show full investor names without truncation ' +
             '(only applicable with --investor-summary)'
    )

    add_scenario_arguments(parser)
    add_solver_arguments(parser)

    args = parser.parse_args()

    try:
        # Parse exit values
        try:
            exit_values = parse_exit_values(args.exit_values)
        except ValueError as e:
            print(f"Error parsing exit values: {e}", file=sys.stderr)
            return 1

        # Parse cap table
        try:
            calculator = parse_cap_table_csv(args.csv_file)
        except FileNotFoundError:
            print(f"Error: Could not find file '{args.csv_file}'", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error parsing cap table: {e}", file=sys.stderr)
            return 1

        if not calculator.share_classes:
            print("Warning: No share classes found in cap table", file=sys.stderr)
            return 1

        if args.target_moic is not None:
            return run_solver(args, calculator)

        if args.round_amount is not None:
            return run_scenario(args, calculator, exit_values)

        # Show cap table summary if requested
        if args.summary:
            print(format_cap_table_summary(calculator))

        # Show conversion analysis only
        if args.conversion_only:
            print(format_conversion_analysis(calculator, exit_values, args.conversion_algorithm))
            return 0

        # Check if investor reporting is requested
        if args.report_by == 'investors':
            # Check if we have investor data
            has_investor_data = any(sc.has_investor_data() for sc in calculator.share_classes)
            if not has_investor_data:
                print("Warning: No individual investor data found in CSV. Falling back to class-based analysis.", file=sys.stderr)
                args.report_by = 'classes'
            else:
                # Show investor-based analysis
                if args.investor_summary:
                    # Show concise investor summary report
                    print(format_investor_summary_report(calculator, exit_values, args.conversion_algorithm, args.full_names))
                    return 0
                elif args.investor_detail:
                    # Show detailed investor breakdown for each exit value
                    for exit_value in exit_values:
                        print(format_investor_detail_analysis(calculator, exit_value, args.conversion_algorithm))
                        print()
                    return 0
                elif args.detailed:
                    # Show detailed investor analysis for each exit value
                    for exit_value in exit_values:
                        print(format_investor_detail_analysis(calculator, exit_value, args.conversion_algorithm))
                        print()
                else:
                    # Show standard investor waterfall analysis
                    print(format_investor_analysis(calculator, exit_values, args.conversion_algorithm))
                    return 0

        # Default class-based analysis
        # Show detailed analysis for each exit value
        if args.detailed:
            for exit_value in exit_values:
                print(format_detailed_analysis(calculator, exit_value, args.conversion_algorithm))
                print()
        else:
            # Show standard waterfall analysis
            print(format_waterfall_analysis(calculator, exit_values, args.conversion_algorithm))
            print(format_conversion_analysis(calculator, exit_values, args.conversion_algorithm))

    except KeyboardInterrupt:
        print("\nOperation cancelled by user", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())