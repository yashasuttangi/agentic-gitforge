from shop.pricing import calculate_price


def test_both_changes_landed() -> None:
    assert calculate_price(1.0, 100) == 95.0
    assert calculate_price(0.333, 3) == 0.99
