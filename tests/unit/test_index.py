from gitforge.perception.fingerprint import line_fingerprint
from gitforge.perception.index import FingerprintIndex

SOURCE = b"""\
class Account:
    interest_rate = 0.05

    def deposit(self, amount):
        self.balance = self.balance + amount

    def withdraw(self, amount):
        self.balance = self.balance - amount
"""


def _fp(line: str) -> str:
    fp = line_fingerprint(line)
    assert fp is not None
    return fp


def test_lines_belong_to_innermost_entity() -> None:
    index = FingerprintIndex()
    index.update_file("bank.py", SOURCE)
    deposit_line = _fp("self.balance = self.balance + amount")
    assert index.entities_with(deposit_line) == {"bank.py::Account.deposit"}
    assert index.entities_with(_fp("interest_rate = 0.05")) == {"bank.py::Account"}
    assert deposit_line not in index.fingerprints_of("bank.py::Account")


def test_update_file_replaces_previous_entries() -> None:
    index = FingerprintIndex()
    index.update_file("bank.py", SOURCE)
    old_line = _fp("self.balance = self.balance - amount")
    index.update_file("bank.py", SOURCE.replace(b"balance - amount", b"balance - amount - fee"))
    assert index.entities_with(old_line) == set()
    assert index.entities_with(_fp("self.balance = self.balance - amount - fee")) == {
        "bank.py::Account.withdraw"
    }
    assert len(index) == 3


def test_remove_file() -> None:
    index = FingerprintIndex()
    index.update_file("bank.py", SOURCE)
    index.remove_file("bank.py")
    assert len(index) == 0
    assert index.entities_with(_fp("interest_rate = 0.05")) == set()


def test_shared_lines_map_to_every_holder() -> None:
    source = b"def a(x):\n    return compute(x)\n\ndef b(x):\n    return compute(x)\n"
    index = FingerprintIndex()
    index.update_file("m.py", source)
    assert index.entities_with(_fp("return compute(x)")) == {"m.py::a", "m.py::b"}
