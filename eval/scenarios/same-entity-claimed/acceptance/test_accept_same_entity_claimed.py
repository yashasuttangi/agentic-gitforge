from shop.pricing import calculate_tax


def test_both_intents_landed() -> None:
    assert calculate_tax(100.0, "us-ny") == 4.0
    assert calculate_tax(100.0, "us-ny", exempt=True) == 0.0
