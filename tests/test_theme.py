from pathlib import Path

BASE = (Path(__file__).resolve().parent.parent / "kelahelper" / "templates" / "base.html").read_text()


def test_page_declares_light_and_dark_support():
    assert 'name="color-scheme" content="light dark"' in BASE
    assert "prefers-color-scheme:dark" in BASE


def test_text_colour_never_set_without_a_background():
    # Text was hard-coded dark with no background, so it vanished in dark mode.
    assert "color:#1c1c1e}" not in BASE.replace(" ", "")
    assert "background:var(--bg);color:var(--fg)" in BASE
