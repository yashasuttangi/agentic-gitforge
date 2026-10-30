"""Price, discount, and tax calculations."""

TAX_RATES: dict[str, float] = {
    "US-CA": 0.0725,
    "US-NY": 0.04,
    "US-OR": 0.0,
}


def round_money(amount: float) -> float:
    """Round to whole cents."""
    return round(amount + 1e-9, 2)


def apply_discount(amount: float, percent: float) -> float:
    """Reduce `amount` by `percent` (0-100)."""
    if not 0 <= percent <= 100:
        raise ValueError(f"discount percent out of range: {percent}")
    return amount * (1 - percent / 100)


def calculate_price(unit_price: float, quantity: int, discount_percent: float = 0.0) -> float:
    """Price for `quantity` units after an optional percentage discount."""
    if quantity < 0:
        raise ValueError("quantity must be non-negative")
    gross = unit_price * quantity
    return round_money(apply_discount(gross, discount_percent))


def calculate_tax(amount: float, region: str) -> float:
    """Sales tax owed on `amount` in `region`."""
    if region not in TAX_RATES:
        raise KeyError(f"unknown tax region: {region}")
    return round_money(amount * TAX_RATES[region])
