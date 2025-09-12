"""
Core liquidation preference waterfall calculation logic.

This module contains the main WaterfallCalculator class and supporting data structures
for modeling startup liquidation preferences, including stacked liquidation preferences,
participation rights, caps, and conversion scenarios.
"""

from dataclasses import dataclass
from typing import List, Dict, Optional
from enum import Enum


class PreferenceType(Enum):
    """Types of liquidation preferences."""
    COMMON = "common"
    NON_PARTICIPATING = "non_participating"
    PARTICIPATING = "participating"
    WARRANT = "warrant"
    OPTION = "option"


class AntiDilutionType(Enum):
    """Types of anti-dilution provisions."""
    NONE = "None"
    FULL_RATCHET = "FR"
    WEIGHTED_AVERAGE = "WA"


@dataclass
class InvestorHolding:
    """
    Represents an individual investor's holding within a share class.
    
    Attributes:
        investor_name: Name of the investor
        shares: Number of shares this investor holds
        invested: Amount this investor invested
    """
    investor_name: str
    shares: int
    invested: float


@dataclass
class ShareClass:
    """
    Represents a class of shares with liquidation preferences.

    Attributes:
        name: Name of the share class (e.g., "Series A", "Common")
        shares: Number of shares outstanding
        invested: Total amount invested in this share class
        preference_type: Type of liquidation preference
        preference_multiple: Liquidation preference multiple (e.g., 1.0 for 1x)
        participation_cap: Cap on participating preference (None = uncapped)
        priority: Priority level for liquidation (higher = paid first)
        stack_order: Original stack order from cap table
        convertible: Whether shares can convert to common
        anti_dilution_type: Type of anti-dilution protection
        exercise_price: Exercise price for options/warrants (None for other share types)
        investor_holdings: List of individual investor holdings (empty if no investor data)
    """
    name: str
    shares: int
    invested: float
    preference_type: PreferenceType = PreferenceType.COMMON
    preference_multiple: float = 1.0
    participation_cap: Optional[float] = None  # None means uncapped, 0 means no cap
    priority: int = 0  # Higher number = higher priority
    stack_order: int = 0  # Stack order from CSV
    convertible: bool = True  # Whether the shares can convert to common
    anti_dilution_type: AntiDilutionType = AntiDilutionType.NONE
    exercise_price: Optional[float] = None  # Exercise price for options/warrants
    investor_holdings: List[InvestorHolding] = None  # Individual investor holdings

    def __post_init__(self):
        if self.investor_holdings is None:
            self.investor_holdings = []
    
    def has_investor_data(self) -> bool:
        """Check if this share class has investor-level data."""
        return len(self.investor_holdings) > 0


class WaterfallCalculator:
    """
    Calculates liquidation preference waterfalls for startup cap tables.

    This calculator models the distribution of proceeds from a company sale
    among different classes of shareholders based on their liquidation
    preferences, participation rights, and conversion options.

    The waterfall algorithm:
    1. Pay liquidation preferences in priority order
    2. Distribute remaining proceeds to participating preferred and common
    3. Apply participation caps iteratively
    4. Consider conversion to common for non-participating preferred

    Example:
        >>> calc = WaterfallCalculator()
        >>> common = ShareClass("Common", 1000000, 0, PreferenceType.COMMON)
        >>> preferred = ShareClass("Series A", 200000, 900000, PreferenceType.PARTICIPATING, 1.0, 2.0, 1)
        >>> calc.add_share_class(common)
        >>> calc.add_share_class(preferred)
        >>> distribution = calc.calculate_distribution(5000000)
    """

    def __init__(self):
        self.share_classes: List[ShareClass] = []

    def add_share_class(self, share_class: ShareClass):
        """Add a share class to the cap table."""
        self.share_classes.append(share_class)
    
    def has_investor_data(self) -> bool:
        """Check if any share class has investor-level data."""
        return any(sc.has_investor_data() for sc in self.share_classes)
    
    def _should_exercise_options(self, exit_value: float, share_class: ShareClass) -> bool:
        """
        Determine if options/warrants should be exercised based on exit value.
        
        Options/warrants should only exercise if:
        1. They have an exercise price (are actually options/warrants)
        2. The exit value per share exceeds their exercise price
        3. They would get more by exercising than staying unexercised
        
        Args:
            exit_value: Total exit proceeds
            share_class: The option/warrant share class to evaluate
            
        Returns:
            True if options should be exercised, False otherwise
        """
        # If no exercise price, treat as regular shares
        if share_class.exercise_price is None:
            return True
            
        # Only exercise if exit value per share exceeds exercise price
        total_shares_if_exercised = sum(sc.shares for sc in self.share_classes)
        exit_value_per_share = exit_value / total_shares_if_exercised
        
        return exit_value_per_share > share_class.exercise_price

    def calculate_distribution(self, exit_value: float, conversion_algorithm: str = "nash") -> Dict[str, float]:
        """
        Calculate the distribution of exit proceeds among all share classes.

        Args:
            exit_value: Total proceeds from the company sale
            conversion_algorithm: Algorithm to use for conversion decisions:
                                - "nash": Nash Equilibrium with cycle detection (default)
                                - "heuristic": Simplified heuristic approach
                                - "individual": Individual decisions (original --all-or-nothing)
                                - "collective": All eligible classes convert together

        Returns:
            Dictionary mapping share class names to their payout amounts
        """
        if not self.share_classes:
            return {}

        # Step 1: Determine which options/warrants should be exercised
        exercising_options = []
        for share_class in self.share_classes:
            if share_class.preference_type in [PreferenceType.OPTION, PreferenceType.WARRANT]:
                if self._should_exercise_options(exit_value, share_class):
                    exercising_options.append(share_class.name)

        # Step 2: Create effective share classes (exercised options become common)
        effective_share_classes = []
        exercise_costs = {}
        
        for share_class in self.share_classes:
            if share_class.name in exercising_options:
                # Convert to common shares after exercise
                exercised_class = ShareClass(
                    name=share_class.name,
                    shares=share_class.shares,
                    invested=0,  # No liquidation preference after exercise
                    preference_type=PreferenceType.COMMON,
                    convertible=False,
                    exercise_price=None
                )
                effective_share_classes.append(exercised_class)
                # Track exercise cost for later subtraction
                if share_class.exercise_price:
                    exercise_costs[share_class.name] = share_class.shares * share_class.exercise_price
            elif share_class.preference_type not in [PreferenceType.OPTION, PreferenceType.WARRANT]:
                effective_share_classes.append(share_class)
            # Unexercised options/warrants are excluded (get nothing)

        # Step 3: Run liquidation waterfall on FULL exit value with effective classes
        original_share_classes = self.share_classes
        self.share_classes = effective_share_classes

        # Step 4: Determine conversion strategy based on algorithm
        if conversion_algorithm == "nash":
            converting_classes = self._find_nash_equilibrium_conversions(exit_value)
        elif conversion_algorithm == "heuristic":
            converting_classes = self._find_heuristic_conversions(exit_value)
        elif conversion_algorithm == "individual":
            converting_classes = self._find_individual_conversions(exit_value)
        elif conversion_algorithm == "collective":
            converting_classes = self._find_collective_conversions(exit_value)
        else:
            raise ValueError(f"Unknown conversion algorithm: {conversion_algorithm}")

        # Step 5: Calculate final distribution
        if converting_classes:
            distribution = self._calculate_with_conversions(exit_value, converting_classes)
        else:
            distribution = self._calculate_with_all_liquidation_preferences(exit_value)

        # Step 6: Exercise costs are not subtracted from distribution
        # The full exit value is distributed pro-rata among all shareholders
        # Exercise costs are simply what warrant holders paid to acquire their shares

        # Step 7: Add zero payouts for unexercised options/warrants
        for share_class in original_share_classes:
            if (share_class.preference_type in [PreferenceType.OPTION, PreferenceType.WARRANT] and
                share_class.name not in exercising_options):
                distribution[share_class.name] = 0

        # Restore original share_classes
        self.share_classes = original_share_classes

        return distribution

    def _calculate_with_all_liquidation_preferences(self, exit_value: float) -> Dict[str, float]:
        """Calculate distribution assuming all preferred shares take liquidation preferences"""
        distribution = {}
        remaining_value = exit_value

        # Group preferred shares by priority/stack order
        preferred_classes = [sc for sc in self.share_classes
                           if sc.preference_type != PreferenceType.COMMON]

        # Group by priority
        priority_groups = {}
        for sc in preferred_classes:
            if sc.priority not in priority_groups:
                priority_groups[sc.priority] = []
            priority_groups[sc.priority].append(sc)

        # Process each priority level in order (highest first)
        for priority in sorted(priority_groups.keys(), reverse=True):
            group = priority_groups[priority]

            # Calculate total liquidation preference for this priority level
            total_lp_amount = sum(sc.invested * sc.preference_multiple for sc in group)

            if total_lp_amount <= remaining_value:
                # Enough money to pay all at this level
                for share_class in group:
                    liquidation_amount = share_class.invested * share_class.preference_multiple
                    distribution[share_class.name] = liquidation_amount
                    remaining_value -= liquidation_amount
            else:
                # Not enough money - pro-rate within this priority level
                for share_class in group:
                    liquidation_amount = share_class.invested * share_class.preference_multiple
                    pro_rata_share = liquidation_amount / total_lp_amount
                    payout = remaining_value * pro_rata_share
                    distribution[share_class.name] = payout

                remaining_value = 0
                break

        # For participating preferred, they also get pro-rata share of remaining
        if remaining_value > 0:
            participating_classes = [sc for sc in self.share_classes
                                   if sc.preference_type in [PreferenceType.COMMON, PreferenceType.PARTICIPATING]]

            if participating_classes:
                # Apply caps iteratively for participating preferred
                remaining_to_distribute = remaining_value
                uncapped_classes = participating_classes.copy()

                while uncapped_classes and remaining_to_distribute > 0:
                    total_uncapped_shares = sum(sc.shares for sc in uncapped_classes)
                    classes_to_remove = []
                    total_distributed_this_round = 0

                    for share_class in uncapped_classes:
                        ownership_percentage = share_class.shares / total_uncapped_shares
                        additional_payout = remaining_to_distribute * ownership_percentage

                        # Check if this would exceed the cap for participating preferred
                        if (share_class.preference_type == PreferenceType.PARTICIPATING and
                            share_class.participation_cap is not None and
                            share_class.participation_cap > 0):

                            max_total = share_class.invested * share_class.participation_cap
                            current_total = distribution.get(share_class.name, 0)

                            if current_total + additional_payout > max_total:
                                # Cap this class
                                capped_payout = max_total - current_total
                                distribution[share_class.name] = max_total
                                total_distributed_this_round += capped_payout
                                classes_to_remove.append(share_class)
                            else:
                                # No cap hit, add the payout
                                distribution[share_class.name] = current_total + additional_payout
                                total_distributed_this_round += additional_payout
                        else:
                            # Common shares or uncapped participating
                            if share_class.name in distribution:
                                distribution[share_class.name] += additional_payout
                            else:
                                distribution[share_class.name] = additional_payout
                            total_distributed_this_round += additional_payout

                    remaining_to_distribute -= total_distributed_this_round

                    # Remove capped classes and recalculate
                    for cls in classes_to_remove:
                        uncapped_classes.remove(cls)

                    if not classes_to_remove:
                        # No caps hit, we're done
                        break

        # Ensure all share classes have an entry (even if 0)
        for share_class in self.share_classes:
            if share_class.name not in distribution:
                distribution[share_class.name] = 0

        return distribution

    def _calculate_with_conversions(self, exit_value: float, converting_classes: List[str]) -> Dict[str, float]:
        """Calculate distribution with some preferred shares converting to common"""
        distribution = {}
        remaining_value = exit_value

        # First, pay liquidation preferences to non-converting preferred
        preferred_classes = [sc for sc in self.share_classes
                           if sc.preference_type != PreferenceType.COMMON
                           and sc.name not in converting_classes]

        # Group by priority
        priority_groups = {}
        for sc in preferred_classes:
            if sc.priority not in priority_groups:
                priority_groups[sc.priority] = []
            priority_groups[sc.priority].append(sc)

        # Process each priority level
        for priority in sorted(priority_groups.keys(), reverse=True):
            group = priority_groups[priority]

            # Calculate total liquidation preference for non-converting shares at this level
            total_lp_amount = sum(sc.invested * sc.preference_multiple for sc in group)

            if total_lp_amount <= remaining_value:
                # Enough money to pay all at this level
                for share_class in group:
                    liquidation_amount = share_class.invested * share_class.preference_multiple
                    distribution[share_class.name] = liquidation_amount
                    remaining_value -= liquidation_amount
            else:
                # Not enough money - pro-rate within this priority level
                for share_class in group:
                    liquidation_amount = share_class.invested * share_class.preference_multiple
                    pro_rata_share = liquidation_amount / total_lp_amount
                    payout = remaining_value * pro_rata_share
                    distribution[share_class.name] = payout

                remaining_value = 0
                break

        # Then distribute remaining pro-rata among common + converting preferred + participating
        if remaining_value > 0:
            eligible_classes = [sc for sc in self.share_classes
                              if (sc.preference_type == PreferenceType.COMMON or
                                  sc.name in converting_classes or
                                  (sc.preference_type == PreferenceType.PARTICIPATING and
                                   sc.name not in converting_classes))]

            if eligible_classes:
                # Apply caps iteratively for participating preferred
                remaining_to_distribute = remaining_value
                uncapped_classes = eligible_classes.copy()

                while uncapped_classes and remaining_to_distribute > 0:
                    total_uncapped_shares = sum(sc.shares for sc in uncapped_classes)
                    classes_to_remove = []
                    total_distributed_this_round = 0

                    for share_class in uncapped_classes:
                        ownership_percentage = share_class.shares / total_uncapped_shares
                        additional_payout = remaining_to_distribute * ownership_percentage

                        # Check cap for participating preferred
                        if (share_class.preference_type == PreferenceType.PARTICIPATING and
                            share_class.participation_cap is not None and
                            share_class.participation_cap > 0 and
                            share_class.name not in converting_classes):

                            max_total = share_class.invested * share_class.participation_cap
                            current_total = distribution.get(share_class.name, 0)

                            if current_total + additional_payout > max_total:
                                # Cap this class
                                capped_payout = max_total - current_total
                                distribution[share_class.name] = max_total
                                total_distributed_this_round += capped_payout
                                classes_to_remove.append(share_class)
                            else:
                                # No cap hit
                                distribution[share_class.name] = current_total + additional_payout
                                total_distributed_this_round += additional_payout
                        else:
                            # Common, converting preferred, or uncapped
                            if share_class.name in distribution:
                                distribution[share_class.name] += additional_payout
                            else:
                                distribution[share_class.name] = additional_payout
                            total_distributed_this_round += additional_payout

                    remaining_to_distribute -= total_distributed_this_round

                    # Remove capped classes
                    for cls in classes_to_remove:
                        uncapped_classes.remove(cls)

                    if not classes_to_remove:
                        break

        # Ensure all share classes have an entry
        for share_class in self.share_classes:
            if share_class.name not in distribution:
                distribution[share_class.name] = 0

        return distribution

    def _find_nash_equilibrium_conversions(self, exit_value: float, max_iterations: int = 20) -> List[str]:
        """
        Find Nash equilibrium conversion decisions using iterative best response.
        Returns list of class names that should convert.
        """
        convertible_classes = [sc for sc in self.share_classes
                             if (sc.preference_type == PreferenceType.NON_PARTICIPATING and sc.convertible)]
        
        if not convertible_classes:
            return []
        
        # Track decision history to detect cycles
        decision_history = []
        converting = {sc.name: False for sc in convertible_classes}
        
        for iteration in range(max_iterations):
            # Store current state
            current_state = dict(converting)
            decision_history.append(current_state)
            
            changed = False
            for share_class in convertible_classes:
                # What does this class get if they take LP (given others' current decisions)?
                current_converting = [name for name, converts in converting.items() 
                                    if converts and name != share_class.name]
                lp_distribution = self._calculate_with_conversions(exit_value, current_converting)
                lp_payout = lp_distribution.get(share_class.name, 0)
                
                # What do they get if they convert (given others' current decisions)?
                test_converting = current_converting + [share_class.name]
                convert_distribution = self._calculate_with_conversions(exit_value, test_converting)
                convert_payout = convert_distribution.get(share_class.name, 0)
                
                # Should they convert?
                should_convert = convert_payout > lp_payout
                
                if should_convert != converting[share_class.name]:
                    converting[share_class.name] = should_convert
                    changed = True
            
            if not changed:
                # Nash equilibrium found
                return [name for name, converts in converting.items() if converts]
            
            # Cycle detection - check if we've seen this state before
            state_tuple = tuple(sorted(current_state.items()))
            history_tuples = [tuple(sorted(s.items())) for s in decision_history[:-1]]
            if state_tuple in history_tuples:
                # Cycle detected - use fallback strategy
                return self._resolve_conversion_cycle(decision_history, exit_value)
        
        # No convergence - use fallback strategy
        return self._find_individual_conversions(exit_value)

    def _resolve_conversion_cycle(self, decision_history: List[Dict[str, bool]], exit_value: float) -> List[str]:
        """
        When cycles are detected, use the state that maximizes total shareholder value.
        """
        best_state = []
        best_total_value = 0
        
        unique_states = []
        seen_states = set()
        for state in decision_history:
            state_tuple = tuple(sorted(state.items()))
            if state_tuple not in seen_states:
                unique_states.append(state)
                seen_states.add(state_tuple)
        
        for state in unique_states:
            converting_classes = [name for name, converts in state.items() if converts]
            distribution = self._calculate_with_conversions(exit_value, converting_classes)
            total_value = sum(distribution.values())
            
            if total_value > best_total_value:
                best_total_value = total_value
                best_state = converting_classes
        
        return best_state

    def _find_heuristic_conversions(self, exit_value: float) -> List[str]:
        """
        Simplified heuristic: Each class converts if they individually benefit,
        assuming others will also make rational decisions.
        """
        convertible_classes = [sc for sc in self.share_classes
                             if (sc.preference_type == PreferenceType.NON_PARTICIPATING and sc.convertible)]
        
        if not convertible_classes:
            return []
        
        # Assume all classes that would individually benefit will convert
        potential_converters = []
        for share_class in convertible_classes:
            # What would they get with LP vs converting alone?
            lp_distribution = self._calculate_with_all_liquidation_preferences(exit_value)
            lp_payout = lp_distribution.get(share_class.name, 0)
            
            convert_distribution = self._calculate_with_conversions(exit_value, [share_class.name])
            convert_payout = convert_distribution.get(share_class.name, 0)
            
            if convert_payout > lp_payout:
                potential_converters.append(share_class.name)
        
        if not potential_converters:
            return []
        
        # Test if this assumption holds (single validation step)
        distribution = self._calculate_with_conversions(exit_value, potential_converters)
        
        # Verify each converter is still better off
        validated_converters = []
        for name in potential_converters:
            others_converting = [n for n in potential_converters if n != name]
            lp_dist = self._calculate_with_conversions(exit_value, others_converting)
            
            if distribution[name] > lp_dist.get(name, 0):
                validated_converters.append(name)
        
        return validated_converters

    def _find_individual_conversions(self, exit_value: float) -> List[str]:
        """
        Individual conversion decisions: Each class decides independently.
        
        Each share class makes its conversion decision based solely on whether
        it would receive more value by converting to common shares versus
        maintaining its liquidation preference, without considering the
        strategic implications of other classes' decisions.
        
        Future Enhancement: Class-wide Conversion Thresholds
        ====================================================
        Currently, conversion decisions are made at the individual share class level.
        A future enhancement could implement class-wide conversion thresholds where
        a share class only converts if a minimum percentage (e.g., 75%) of investors
        within that class agree to convert. This would require:
        
        1. Extension of InvestorHolding to include conversion preferences
        2. Addition of conversion_threshold field to ShareClass (default 1.0 = 100%)
        3. Aggregation logic to count investor conversion decisions within each class
        4. Modified conversion algorithms to respect class-wide thresholds
        
        This enhancement would be particularly relevant for classes with many
        individual investors who may have different risk tolerances and exit strategies.
        
        Args:
            exit_value: Total exit value to distribute
            
        Returns:
            List of share class names that should convert to common
        """
        convertible_classes = [sc for sc in self.share_classes
                             if (sc.preference_type == PreferenceType.NON_PARTICIPATING and sc.convertible)]
        
        converting_classes = []
        for share_class in convertible_classes:
            # What would they get with liquidation preference?
            lp_distribution = self._calculate_with_all_liquidation_preferences(exit_value)
            lp_amount = lp_distribution.get(share_class.name, 0)

            # What would they get if they alone converted?
            test_distribution = self._calculate_with_conversions(exit_value, [share_class.name])
            convert_amount = test_distribution.get(share_class.name, 0)

            # Only convert if converting gives more
            if convert_amount > lp_amount:
                converting_classes.append(share_class.name)
        
        return converting_classes

    def _find_collective_conversions(self, exit_value: float) -> List[str]:
        """
        Collective conversion decisions: All eligible classes convert together when beneficial.
        """
        convertible_classes = [sc for sc in self.share_classes
                             if (sc.preference_type == PreferenceType.NON_PARTICIPATING and sc.convertible)]
        
        if not convertible_classes:
            return []
        
        # What would all convertible classes get if they all converted together?
        all_convertible_names = [sc.name for sc in convertible_classes]
        all_convert_distribution = self._calculate_with_conversions(exit_value, all_convertible_names)
        
        # What do they get with liquidation preferences?
        lp_distribution = self._calculate_with_all_liquidation_preferences(exit_value)
        
        # Check if ALL convertible classes benefit from collective conversion
        all_benefit = True
        for share_class in convertible_classes:
            lp_amount = lp_distribution.get(share_class.name, 0)
            convert_amount = all_convert_distribution.get(share_class.name, 0)
            if convert_amount <= lp_amount:
                all_benefit = False
                break
        
        # If all classes benefit, they all convert
        return all_convertible_names if all_benefit else []
