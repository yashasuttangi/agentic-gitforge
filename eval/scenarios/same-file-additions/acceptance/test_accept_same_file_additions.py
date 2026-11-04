from shop.pricing import calculate_shipping, format_price


def test_both_functions_landed() -> None:
    assert calculate_shipping(0.0) == 4.99
    assert format_price(5) == "$5.00"
