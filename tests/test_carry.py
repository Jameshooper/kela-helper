"""Which saved answers go into which boxes of a blank form."""
import pytest

from kelahelper.applications import Field
from kelahelper.autolabel import Widget
from kelahelper.carry import carried_over, fit, fit_same_form


def text(name, label="", page=0):
    return Widget(page, name, "text", (0, 0, 1, 1), label, "")


def box(name, on, label=""):
    return Widget(0, name, "check", (0, 0, 1, 1), label, on)


@pytest.mark.parametrize("label", ["Maksussa olevan tuen tarkistus seuraavalta kaudelta", "Neuropsykologinen kuntoutus",
                                   "Päivähoitopaikka", "Eurooppalainen sairaanhoitokortti", "Updated information"])
def test_ordinary_labels_are_carried(label):
    assert carried_over(Field("TX 1", label, "text", 1, "x"))


@pytest.mark.parametrize("label", ["Päiväys", "Matkapäivä", "Syntymäpäivä", "Alkamispäivämäärä", "Paikka ja aika", "Allekirjoitus",
                                   "Dates for overnight stay", "Signature", "Euroa kuukaudessa", "Määrä euroina:", "Euromäärä",
                                   "Summa", "Total amount", "Vuokra, €/kk", "EUR", "Pvm"])
def test_dates_sums_and_signatures_are_not_carried(label):
    assert not carried_over(Field("TX 1", label, "text", 1, "x"))


def test_unsure_empty_and_date_values_are_not_carried():
    assert not carried_over(Field("TX 1", "Nimi", "text", 1, "x", True))
    assert not carried_over(Field("TX 1", "Nimi", "text", 1, ""))
    assert not carried_over(Field("TX 1", "Muu", "text", 1, "3.3.2026"))


def test_a_tick_finds_its_box_when_the_language_copy_names_it_differently():
    saved = [Field("CB 1|/Kyllä.", "Kyllä.", "check", 1, ""), Field("CB 1|/Ei.", "Ei.", "check", 1, "on"),
             Field("CB 2|/Haen.", "Haen.", "check", 1, "on")]
    blank = [box("CB 1", "/Yes."), box("CB 1", "/No."), box("CB 2", "/yes")]
    assert fit(saved, blank) == {"CB 1": "/No.", "CB 2": "/yes"}


def test_a_tick_that_cannot_be_placed_is_left_out():
    saved = [Field("CB 1|/Ei.", "Ei.", "check", 1, "on")]
    assert fit(saved, [box("CB 1", "/a"), box("CB 1", "/b")]) == {}


def test_same_form_reports_answers_whose_question_changed():
    saved = [Field("TX 1", "Nimi", "text", 1, "Anna"), Field("TX 2", "Osoite", "text", 1, "Katu 1"), Field("TX 3", "Puhelin", "text", 1, "")]
    values, left = fit_same_form(saved, [text("TX 1", "Nimi"), text("TX 2", "Tilinumero"), text("TX 3", "Puhelin")])
    assert values == {"TX 1": "Anna"} and left == ["Osoite"]


def test_same_form_refuses_a_different_form():
    saved = [Field("TX 1", "Nimi", "text", 1, "Anna"), Field("TX 2", "Osoite", "text", 1, "Katu 1")]
    assert fit_same_form(saved, [text("TX 1", "Työnantaja"), text("TX 2", "Palkka")]) is None


def test_same_form_repeats_a_corrected_answer_on_later_pages():
    saved = [Field("TX 1", "Henkilötunnus", "text", 1, "new"), Field("TX 1copy", "Henkilötunnus", "text", 2, "old"),
             Field("TX 2", "Nimi", "text", 1, ""), Field("TX 2copy", "Nimi", "text", 2, "old")]
    w = [text("TX 1", "Henkilötunnus"), text("TX 1copy", "Henkilötunnus"), text("TX 2", "Nimi"), text("TX 2copy", "Nimi")]
    assert fit_same_form(saved, w)[0] == {"TX 1": "new", "TX 1copy": "new"}
