"""Coupon codes."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Coupon:
    code: str
    percent: float
    expires: date
    min_subtotal: float = 0.0


def validate_coupon(coupon: Coupon, subtotal: float, today: date) -> bool:
    """True if `coupon` can be applied to an order of `subtotal` on `today`."""
    if today > coupon.expires:
        return False
    return subtotal >= coupon.min_subtotal


def best_coupon(coupons: list[Coupon], subtotal: float, today: date) -> Coupon | None:
    """The valid coupon with the largest discount, if any."""
    valid = [c for c in coupons if validate_coupon(c, subtotal, today)]
    if not valid:
        return None
    return max(valid, key=lambda c: c.percent)
