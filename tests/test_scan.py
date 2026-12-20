import pytest

from kelahelper.scan import find_candidates, valid_iban, valid_pid


@pytest.mark.parametrize("pid,ok", [
    ("131052-308T", True), ("010190-123A", False), ("131052-308t", True),
    ("131052A308T", True), ("", False), ("131052-308", False),
])
def test_personal_id_checksum(pid, ok):
    assert valid_pid(pid) is ok


@pytest.mark.parametrize("iban,ok", [
    ("FI21 1234 5600 0007 85", True), ("FI2112345600000785", True),
    ("FI21 1234 5600 0007 86", False), ("hello", False), ("", False),
])
def test_iban_checksum(iban, ok):
    assert valid_iban(iban) is ok


def test_find_candidates_from_free_text_validates_values():
    text = ("Henkilötunnus 131052-308T\nPuhelin +358 40 123 4567\n"
            "Sähköposti: jim.o@example.fi\nTilinumero FI21 1234 5600 0007 85\n"
            "Toinen tunnus 010190-123A")
    c = find_candidates(text)
    assert c["personal_id"] == "131052-308T"  # the invalid one is ignored
    assert c["email"] == "jim.o@example.fi"
    assert c["iban"] == "FI2112345600000785"
    assert c["phone"].replace(" ", "") == "+358401234567"


def test_find_candidates_empty_text():
    assert find_candidates("nothing useful here") == {}
