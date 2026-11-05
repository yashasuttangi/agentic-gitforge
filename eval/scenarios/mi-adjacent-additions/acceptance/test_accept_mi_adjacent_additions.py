from more_itertools import chunked_lengths, chunked_sums


def test_both_functions_landed() -> None:
    assert list(chunked_sums(range(4), 2)) == [1, 5]
    assert list(chunked_lengths("abc", 2)) == [2, 1]
