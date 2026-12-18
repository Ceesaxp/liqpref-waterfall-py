"""
New financing round scenario engine.

Given an existing cap table (a WaterfallCalculator), produce an independent
post-round calculator: a new preferred class is added and existing preferred
classes receive anti-dilution adjustments when the round price is below their
original issue price.
"""

import copy
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .core import (
    AntiDilutionType,
    InvestorHolding,
    PreferenceType,
    ShareClass,
    WaterfallCalculator,
)

NEW_INVESTORS = "New Investors"
TOLERANCE = 1e-6
# Guards floor() against float noise such as 199999.99999999997 for an exact 200000.
_FLOOR_EPSILON = 1e-9

_AD_ELIGIBLE_TYPES = (PreferenceType.NON_PARTICIPATING, PreferenceType.PARTICIPATING)


@dataclass
class NewRoundTerms:
    """Terms of a new financing round."""
    amount: float
    pre_money: Optional[float] = None
    price: Optional[float] = None
    class_name: str = "New Round"
    preference_multiple: float = 1.0
    participating: bool = False
    participation_cap: Optional[float] = None
    seniority: Optional[int] = None
    anti_dilution_type: AntiDilutionType = AntiDilutionType.WEIGHTED_AVERAGE
    allocations: Dict[str, float] = field(default_factory=dict)


@dataclass
class AntiDilutionAdjustment:
    """Record of an anti-dilution adjustment applied to one share class."""
    class_name: str
    ad_type: AntiDilutionType
    original_price: float
    adjusted_price: float
    shares_before: int
    shares_after: int


@dataclass
class RoundResult:
    """Outcome of applying a new round to a cap table."""
    calculator: WaterfallCalculator
    price: float
    new_shares: int
    pre_money_fd_shares: int
    post_money: float                    # headline: price * (pre-round FD shares + new shares)
    adjustments: List[AntiDilutionAdjustment]


def fully_diluted_shares(calculator: WaterfallCalculator) -> int:
    """Sum of shares over all classes (common, options, warrants, preferred)."""
    return sum(sc.shares for sc in calculator.share_classes)


def apply_new_round(calculator: WaterfallCalculator, terms: NewRoundTerms) -> RoundResult:
    """Return a new calculator representing the cap table after the round."""
    pre_money_fd_shares = fully_diluted_shares(calculator)
    price = _round_price(terms, pre_money_fd_shares)
    _validate_terms(calculator, terms)

    post = copy.deepcopy(calculator)
    new_class = _build_new_class(post, terms, price)

    adjustments = [
        adjustment
        for share_class in post.share_classes
        if (adjustment := _apply_anti_dilution(
            share_class, price, terms.amount, new_class.shares, pre_money_fd_shares)) is not None
    ]

    post.add_share_class(new_class)

    return RoundResult(
        calculator=post,
        price=price,
        new_shares=new_class.shares,
        pre_money_fd_shares=pre_money_fd_shares,
        post_money=price * (pre_money_fd_shares + new_class.shares),
        adjustments=adjustments,
    )


def _round_price(terms: NewRoundTerms, pre_money_fd_shares: int) -> float:
    if (terms.price is None) == (terms.pre_money is None):
        raise ValueError("Exactly one of pre_money or price must be given")
    if terms.price is not None:
        price = terms.price
    else:
        pre_money = terms.pre_money
        assert pre_money is not None
        if pre_money_fd_shares <= 0:
            raise ValueError("Cannot derive price from pre_money: cap table has no shares")
        price = pre_money / pre_money_fd_shares
    if price <= 0:
        raise ValueError(f"Round price must be positive, got {price}")
    return price


def _validate_terms(calculator: WaterfallCalculator, terms: NewRoundTerms) -> None:
    if terms.amount <= 0:
        raise ValueError(f"Round amount must be positive, got {terms.amount}")
    negative = {name: amt for name, amt in terms.allocations.items() if amt < 0}
    if negative:
        raise ValueError(f"Allocations must be non-negative: {negative}")
    if sum(terms.allocations.values()) > terms.amount + TOLERANCE:
        raise ValueError("Allocations exceed the round amount")
    if any(sc.name == terms.class_name for sc in calculator.share_classes):
        raise ValueError(f"Share class {terms.class_name!r} already exists")


def _floor_shares(value: float) -> int:
    return math.floor(value + _FLOOR_EPSILON)


def _new_round_holdings(terms: NewRoundTerms, price: float) -> List[InvestorHolding]:
    holdings = [
        InvestorHolding(name, _floor_shares(money / price), money)
        for name, money in terms.allocations.items()
    ]
    remainder = terms.amount - sum(terms.allocations.values())
    if remainder > TOLERANCE:
        holdings.append(InvestorHolding(NEW_INVESTORS, _floor_shares(remainder / price), remainder))
    return holdings


def _build_new_class(calculator: WaterfallCalculator, terms: NewRoundTerms, price: float) -> ShareClass:
    holdings = _new_round_holdings(terms, price)
    seniority = terms.seniority
    if seniority is None:
        seniority = max((sc.priority for sc in calculator.share_classes), default=0) + 1
    return ShareClass(
        name=terms.class_name,
        shares=sum(h.shares for h in holdings),
        invested=sum(h.invested for h in holdings),
        preference_type=(PreferenceType.PARTICIPATING if terms.participating
                         else PreferenceType.NON_PARTICIPATING),
        preference_multiple=terms.preference_multiple,
        participation_cap=terms.participation_cap,
        priority=seniority,
        stack_order=seniority,
        convertible=True,
        anti_dilution_type=terms.anti_dilution_type,
        investor_holdings=holdings,
    )


def _adjusted_conversion_price(ad_type: AntiDilutionType, original_price: float, round_price: float,
                               amount: float, new_shares: int, pre_money_fd_shares: int) -> Optional[float]:
    if ad_type == AntiDilutionType.FULL_RATCHET:
        return round_price
    if ad_type == AntiDilutionType.WEIGHTED_AVERAGE:
        # Broad-based: CP2 = CP1 * (A + B) / (A + C)
        a = pre_money_fd_shares
        b = amount / original_price
        c = new_shares
        return original_price * (a + b) / (a + c)
    return None


def _apply_anti_dilution(share_class: ShareClass, round_price: float, amount: float,
                         new_shares: int, pre_money_fd_shares: int) -> Optional[AntiDilutionAdjustment]:
    """Adjust share_class in place (it is a deep copy) and return the record, or None."""
    if share_class.preference_type not in _AD_ELIGIBLE_TYPES:
        return None
    if share_class.shares <= 0 or share_class.invested <= 0:
        return None
    original_price = share_class.invested / share_class.shares
    if original_price <= round_price:
        return None
    adjusted_price = _adjusted_conversion_price(share_class.anti_dilution_type, original_price,
                                                round_price, amount, new_shares, pre_money_fd_shares)
    if adjusted_price is None or adjusted_price >= original_price:
        return None

    ratio = original_price / adjusted_price
    shares_before = share_class.shares
    if share_class.has_investor_data():
        for holding in share_class.investor_holdings:
            holding.shares = _floor_shares(holding.shares * ratio)
        share_class.shares = sum(h.shares for h in share_class.investor_holdings)
    else:
        share_class.shares = _floor_shares(share_class.shares * ratio)

    return AntiDilutionAdjustment(
        class_name=share_class.name,
        ad_type=share_class.anti_dilution_type,
        original_price=original_price,
        adjusted_price=adjusted_price,
        shares_before=shares_before,
        shares_after=share_class.shares,
    )
