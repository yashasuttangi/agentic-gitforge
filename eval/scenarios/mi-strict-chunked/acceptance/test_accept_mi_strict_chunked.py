import pytest
from more_itertools import chunked, chunked_sums


def test_strict_by_default_landed() -> None:
    with pytest.raises(ValueError):
        list(chunked([1, 2, 3], 2))


def test_chunked_sums_works() -> None:
    assert list(chunked_sums(range(7), 3)) == [3, 12, 6]
