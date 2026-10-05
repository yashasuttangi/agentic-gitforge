"""One adapter per model API format."""

from gitforge.proxy.providers.anthropic import AnthropicAdapter
from gitforge.proxy.providers.base import ProviderAdapter

ADAPTERS: dict[str, ProviderAdapter] = {
    AnthropicAdapter.name: AnthropicAdapter(),
}


def get_adapter(name: str) -> ProviderAdapter:
    """Adapter registered under ``name``; raises ``KeyError`` if unknown."""
    return ADAPTERS[name]
