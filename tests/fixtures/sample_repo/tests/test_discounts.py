from datetime import date

from shop.discounts import Coupon, best_coupon, validate_coupon

TODAY = date(2026, 1, 15)


def test_validate_coupon_expiry_and_minimum() -> None:
    coupon = Coupon("SAVE10", 10, expires=date(2026, 1, 31), min_subtotal=50)
    assert validate_coupon(coupon, 60, TODAY)
    assert not validate_coupon(coupon, 40, TODAY)
    assert not validate_coupon(coupon, 60, date(2026, 2, 1))


def test_best_coupon_picks_largest_valid() -> None:
    coupons = [
        Coupon("A", 5, expires=date(2026, 12, 31)),
        Coupon("B", 20, expires=date(2025, 12, 31)),
        Coupon("C", 15, expires=date(2026, 12, 31)),
    ]
    best = best_coupon(coupons, 100, TODAY)
    assert best is not None and best.code == "C"
    assert best_coupon([], 100, TODAY) is None
