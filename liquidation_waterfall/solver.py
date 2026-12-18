"""
Reverse assessment: the minimum exit value at which one investor's payout
reaches a target payout or a target MOIC.

Payout as a function of exit value need not be monotonic (conversion decisions
can make it dip), so the solver first scans a grid for the first exit that meets
the target and only then bisects between that grid point and the one before it.
"""

from dataclasses import dataclass
from typing import Dict, Optional

from .core import PreferenceType, WaterfallCalculator
from .scenario_report import (
    _unknown_investor_message,
    investor_invested,
    investor_names,
    investor_payout_by_class,
)

_PREFERRED_TYPES = (PreferenceType.NON_PARTICIPATING, PreferenceType.PARTICIPATING)
# Payouts are sums of float shares; accept a target missed only by rounding noise.
_PAYOUT_REL_EPSILON = 1e-9
_DIP_REL_THRESHOLD = 1e-6


@dataclass
class SolveResult:
    """Outcome of a reverse assessment for one investor."""
    investor: str
    target_payout: float
    exit_value: float            # minimum exit (within tolerance) where payout >= target
    payout: float                # investor payout at exit_value
    invested: float              # basis used for MOIC
    moic: Optional[float]        # payout / invested (None if invested == 0)
    payout_by_class: Dict[str, float]
    non_monotonic: bool          # True if the scan saw payout decrease anywhere below the solution
    evaluations: int


def investor_payout(calculator: WaterfallCalculator, investor: str, exit_value: float,
                    algo: str = "nash") -> float:
    """Investor's total payout at exit_value, summed over the classes they hold."""
    return sum(investor_payout_by_class(calculator, investor, exit_value, algo).values())


def total_liquidation_preference(calculator: WaterfallCalculator) -> float:
    """Sum of invested * preference multiple over the preferred classes."""
    return sum(sc.invested * sc.preference_multiple
               for sc in calculator.share_classes if sc.preference_type in _PREFERRED_TYPES)


def solve_exit_for_payout(calculator: WaterfallCalculator, investor: str, target_payout: float,
                          algo: str = "nash", tolerance: float = 1000.0, grid_steps: int = 200,
                          max_exit: float = 1e13) -> SolveResult:
    """Smallest exit value (within tolerance) at which the investor's payout reaches target_payout."""
    _validate(calculator, investor, target_payout, tolerance, grid_steps)
    evaluate = _Evaluator(calculator, investor, algo, target_payout)

    hi = _upper_bound(evaluate, max(target_payout, total_liquidation_preference(calculator), 1.0),
                      max_exit, investor, target_payout)
    lo, hi, non_monotonic = _grid_scan(evaluate, hi, grid_steps)
    exit_value = _bisect(evaluate, lo, hi, tolerance)

    payout_by_class = evaluate.by_class(exit_value)
    payout = sum(payout_by_class.values())
    invested = investor_invested(calculator, investor)
    return SolveResult(
        investor=investor,
        target_payout=target_payout,
        exit_value=exit_value,
        payout=payout,
        invested=invested,
        moic=payout / invested if invested > 0 else None,
        payout_by_class=payout_by_class,
        non_monotonic=non_monotonic,
        evaluations=evaluate.count,
    )


def solve_exit_for_moic(calculator: WaterfallCalculator, investor: str, target_moic: float,
                        invested: Optional[float] = None, algo: str = "nash", **kw) -> SolveResult:
    """Smallest exit value at which payout / invested reaches target_moic.

    invested defaults to the sum of the investor's holdings' invested amounts;
    pass it explicitly to use another basis (e.g. actual acquisition cost).
    """
    if investor not in investor_names(calculator):
        raise ValueError(_unknown_investor_message(calculator, investor))
    if target_moic <= 0:
        raise ValueError(f"Target MOIC must be positive, got {target_moic}")
    basis = investor_invested(calculator, investor) if invested is None else invested
    if basis <= 0:
        raise ValueError(f"Investor {investor!r} has no invested capital to measure MOIC against; "
                         f"pass invested=... to set a basis")

    result = solve_exit_for_payout(calculator, investor, target_moic * basis, algo=algo, **kw)
    result.invested = basis
    result.moic = result.payout / basis
    return result


class _Evaluator:
    """Counts payout evaluations and remembers the last per-class breakdown per exit."""

    def __init__(self, calculator, investor: str, algo: str, target: float):
        self.calculator = calculator
        self.investor = investor
        self.algo = algo
        self.target = target
        self.count = 0
        self._cache: Dict[float, Dict[str, float]] = {}

    def by_class(self, exit_value: float) -> Dict[str, float]:
        if exit_value not in self._cache:
            self.count += 1
            self._cache[exit_value] = investor_payout_by_class(
                self.calculator, self.investor, exit_value, self.algo)
        return self._cache[exit_value]

    def payout(self, exit_value: float) -> float:
        return sum(self.by_class(exit_value).values())

    def meets(self, exit_value: float) -> bool:
        return self.payout(exit_value) >= self.target * (1 - _PAYOUT_REL_EPSILON)


def _validate(calculator, investor: str, target_payout: float, tolerance: float, grid_steps: int) -> None:
    if investor not in investor_names(calculator):
        raise ValueError(_unknown_investor_message(calculator, investor))
    if target_payout <= 0:
        raise ValueError(f"Target payout must be positive, got {target_payout}")
    if tolerance <= 0:
        raise ValueError(f"Tolerance must be positive, got {tolerance}")
    if grid_steps < 1:
        raise ValueError(f"grid_steps must be at least 1, got {grid_steps}")


def _upper_bound(evaluate: _Evaluator, start: float, max_exit: float, investor: str,
                 target_payout: float) -> float:
    """Double from start until the target is met; give up beyond max_exit."""
    hi = start
    while not evaluate.meets(hi):
        hi *= 2
        if hi > max_exit:
            raise ValueError(f"Target payout {target_payout:,.0f} for {investor!r} is not reachable "
                             f"at any exit value up to {max_exit:,.0f}")
    return hi


def _grid_scan(evaluate: _Evaluator, hi: float, grid_steps: int):
    """Scan (0, hi] evenly up to the first point meeting the target; return the bracket
    (previous point, first meeting point) and whether payout dipped below or around it."""
    points = [hi * i / grid_steps for i in range(1, grid_steps)] + [hi]
    first = next(i for i, x in enumerate(points) if evaluate.meets(x))
    # Look for dips below the solution and one grid step around it.
    payouts = [evaluate.payout(x) for x in points[:first + 2]]
    dip = _DIP_REL_THRESHOLD * hi
    non_monotonic = any(curr < prev - dip for prev, curr in zip(payouts, payouts[1:]))
    lo = points[first - 1] if first > 0 else 0.0
    return lo, points[first], non_monotonic


def _bisect(evaluate: _Evaluator, lo: float, hi: float, tolerance: float) -> float:
    """Narrow [lo, hi] (lo misses the target, hi meets it) to within tolerance; return hi."""
    while hi - lo > tolerance:
        mid = (lo + hi) / 2
        if evaluate.meets(mid):
            hi = mid
        else:
            lo = mid
    return hi
