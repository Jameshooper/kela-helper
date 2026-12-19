import pytest

from kelahelper.formindex import FormIndex, normalize_code


@pytest.fixture(scope="module")
def idx():
    return FormIndex.load()


@pytest.mark.parametrize("raw,code", [("sv 4", "SV4"), ("SV4e", "SV4"), (" sv-127 ", "SV127"), ("Y 77", "Y77"), ("kv2", "KV2")])
def test_normalize_code(raw, code):
    assert normalize_code(raw) == code


def test_normalize_code_rejects_non_codes():
    assert normalize_code("matkakorvaus") is None
    assert normalize_code("../etc/passwd") is None


def test_finnish_is_default_language(idx):
    f = idx.get("SV4")
    assert f.url().endswith("/SV4.pdf") and "SV4e" not in f.url()
    assert f.title() == f.title_fi


def test_english_url_and_title_when_available(idx):
    f = idx.get("SV4")
    assert f.has_en
    assert f.url("en").endswith("/SV4e.pdf")
    assert "travel" in f.title("en").lower()


def test_english_falls_back_to_finnish_when_missing(idx):
    missing = next(f for f in idx.forms if not f.has_en)
    assert missing.url("en") == missing.url("fi")
    assert missing.language_for("en") == "fi"
    assert missing.language_for("fi") == "fi"


def test_search_by_code_and_by_finnish_word(idx):
    assert idx.search("sv4")[0].code == "SV4"
    assert "SV4" in [f.code for f in idx.search("matkakorvaus")]


def test_search_by_english_words(idx):
    assert "SV4" in [f.code for f in idx.search("reimbursement travel expenses")]


def test_search_ignores_case_and_scandics(idx):
    assert idx.search("YLEINEN ASUMISTUKI") and idx.search("yleinen asumistuki")[0].code == "AT1"


def test_search_empty_or_nonsense_returns_nothing(idx):
    assert idx.search("") == []
    assert idx.search("zzzqqq") == []


def test_unknown_code_get_returns_none(idx):
    assert idx.get("ZZ999") is None


def test_shipped_index_covers_common_benefits():
    idx = FormIndex.load()
    assert len(idx.forms) > 100
    assert [f.code for f in idx.search("EU disability card", "en")] == ["VK1"]
    assert "VK1" in [f.code for f in idx.search("vammaiskortti")]
    assert "LL1" in [f.code for f in idx.search("child benefit", "en")]
    assert "LL1" in [f.code for f in idx.search("lapsilisä")]
