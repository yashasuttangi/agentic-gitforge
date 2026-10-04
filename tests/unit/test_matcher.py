from gitforge.entities.models import Entity
from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import LineMatcher
from tests.conftest import numbered, read_sample

PRICING_IDS = {
    "shop/pricing.py::round_money",
    "shop/pricing.py::apply_discount",
    "shop/pricing.py::calculate_price",
    "shop/pricing.py::calculate_tax",
}


def _ids(matcher: LineMatcher, prompt: str) -> set[str]:
    return {m.entity.id for m in matcher.match(prompt)}


def test_whole_file_matches_all_its_entities(matcher: LineMatcher) -> None:
    assert _ids(matcher, read_sample("shop/pricing.py")) == PRICING_IDS


def test_line_numbered_view_matches(matcher: LineMatcher) -> None:
    prompt = "Here is the file:\n" + numbered(read_sample("shop/pricing.py"))
    assert _ids(matcher, prompt) == PRICING_IDS


def test_single_function_snippet(matcher: LineMatcher) -> None:
    snippet = '''
    def calculate_tax(amount: float, region: str) -> float:
        """Sales tax owed on `amount` in `region`."""
        if region not in TAX_RATES:
            raise KeyError(f"unknown tax region: {region}")
        return round_money(amount * TAX_RATES[region])
    '''
    assert _ids(matcher, snippet) == {"shop/pricing.py::calculate_tax"}


def test_method_without_its_class(matcher: LineMatcher) -> None:
    snippet = '''
        def remove_item(self, sku: str) -> None:
            """Remove `sku` entirely; missing items are ignored."""
            self.items.pop(sku, None)
    '''
    assert _ids(matcher, snippet) == {"shop/cart.py::Cart.remove_item"}


def test_partial_snippet_below_coverage_is_not_matched(matcher: LineMatcher) -> None:
    # One distinctive line out of calculate_price's several.
    assert _ids(matcher, "gross = unit_price * quantity") == set()


def test_unrelated_prompt_matches_nothing(matcher: LineMatcher) -> None:
    assert _ids(matcher, "Please fix the failing tests.\nelse:\n    pass\n") == set()


def test_entities_in_returns_versions(matcher: LineMatcher, sample_index: FingerprintIndex) -> None:
    found = matcher.entities_in(read_sample("shop/discounts.py"))
    record = sample_index.entity("shop/discounts.py::best_coupon")
    assert Entity(record.id, record.version) in found


def test_thresholds_are_configurable(sample_index: FingerprintIndex) -> None:
    lenient = LineMatcher(sample_index, min_hits=1, min_coverage=0.1)
    assert "shop/pricing.py::calculate_price" in _ids(lenient, "gross = unit_price * quantity")
