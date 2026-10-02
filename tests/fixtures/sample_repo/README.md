# sample_repo

A small Python shop used as the target repo throughout GitForge development.
It is intentionally simple but has real cross-module dependencies
(e.g. `orders.place_order` relies on `pricing.calculate_price`) so collisions are realistic.

Run its tests from this directory:

    python -m pytest
