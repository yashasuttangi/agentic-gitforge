"""Parsing of Weave 0.7.1 CLI output (captured from real runs)."""

import pytest

from gitforge.intent.weave import WeaveError, parse_claim_output, parse_status


def test_parse_claim_output() -> None:
    claimed = parse_claim_output("✓ Entity 'calculate_price' claimed by 'dev-1'\n")
    assert claimed.acquired
    assert parse_claim_output("Entity 'calculate_price' already claimed by you.\n").acquired
    rejected = parse_claim_output("✗ Entity 'calculate_price' is already claimed by 'dev-1'\n")
    assert (rejected.acquired, rejected.holder) == (False, "dev-1")
    with pytest.raises(WeaveError):
        parse_claim_output("something new\n")


def test_parse_status() -> None:
    output = """shop/cart.py
  • class `Cart` v0
  • function `add_item` v0 [claimed by dev-2]
  • function `clear` v3
"""
    assert parse_status(output) == {"Cart": set(), "add_item": {"dev-2"}, "clear": set()}
