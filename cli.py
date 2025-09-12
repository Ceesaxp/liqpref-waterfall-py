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
from typing import List
from liquidation_waterfall import (
    parse_cap_table_csv, 
    format_cap_table_summary,
    format_waterfall_analysis,
    format_conversion_analysis,
    format_detailed_analysis,
    format_investor_analysis,
    format_investor_detail_analysis,
    format_investor_summary_report
)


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