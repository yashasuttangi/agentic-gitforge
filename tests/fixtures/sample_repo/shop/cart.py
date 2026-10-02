"""Shopping cart."""

from dataclasses import dataclass, field

from shop.pricing import calculate_price, calculate_tax, round_money


@dataclass
class CartItem:
    sku: str
    unit_price: float
    quantity: int = 1

    def line_total(self) -> float:
        return calculate_price(self.unit_price, self.quantity)


@dataclass
class Cart:
    items: dict[str, CartItem] = field(default_factory=dict)

    def add_item(self, sku: str, unit_price: float, quantity: int = 1) -> None:
        """Add units of `sku`, merging with any existing line."""
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        existing = self.items.get(sku)
        if existing is not None:
            existing.quantity += quantity
        else:
            self.items[sku] = CartItem(sku, unit_price, quantity)

    def remove_item(self, sku: str) -> None:
        """Remove `sku` entirely; missing items are ignored."""
        self.items.pop(sku, None)

    def subtotal(self) -> float:
        return round_money(sum(item.line_total() for item in self.items.values()))

    def total(self, region: str) -> float:
        """Subtotal plus tax for `region`."""
        subtotal = self.subtotal()
        return round_money(subtotal + calculate_tax(subtotal, region))

    def clear(self) -> None:
        self.items.clear()
