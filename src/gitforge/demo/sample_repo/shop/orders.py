"""Order placement and cancellation."""

from dataclasses import dataclass
from enum import Enum

from shop.cart import Cart
from shop.inventory import Inventory
from shop.pricing import apply_discount, calculate_tax, round_money


class OrderStatus(Enum):
    PLACED = "placed"
    CANCELLED = "cancelled"


@dataclass
class Order:
    lines: dict[str, int]
    subtotal: float
    tax: float
    status: OrderStatus = OrderStatus.PLACED

    @property
    def total(self) -> float:
        return round_money(self.subtotal + self.tax)


def place_order(
    cart: Cart, inventory: Inventory, region: str, discount_percent: float = 0.0
) -> Order:
    """Reserve stock for every cart line and create an order."""
    if not cart.items:
        raise ValueError("cannot place an empty order")
    for item in cart.items.values():
        inventory.reserve(item.sku, item.quantity)
    subtotal = round_money(apply_discount(cart.subtotal(), discount_percent))
    lines = {sku: item.quantity for sku, item in cart.items.items()}
    return Order(lines=lines, subtotal=subtotal, tax=calculate_tax(subtotal, region))


def cancel_order(order: Order, inventory: Inventory) -> None:
    """Cancel a placed order and release its reserved stock."""
    if order.status is OrderStatus.CANCELLED:
        raise ValueError("order already cancelled")
    for sku, quantity in order.lines.items():
        inventory.release(sku, quantity)
    order.status = OrderStatus.CANCELLED
