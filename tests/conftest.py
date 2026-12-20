from pathlib import Path

import pytest
from reportlab.pdfgen import canvas


@pytest.fixture
def blank_form(tmp_path: Path) -> Path:
    """A tiny AcroForm PDF with three text fields."""
    path = tmp_path / "blank.pdf"
    c = canvas.Canvas(str(path))
    form = c.acroForm
    for i, name in enumerate(["first_name", "last_name", "email"]):
        form.textfield(name=name, x=50, y=700 - i * 40, width=200, height=24, borderStyle="solid")
    c.showPage()
    c.save()
    return path


PIN = "123456"


def make_client(tmp_path, fetch=None, today=None, now=None, unlocked=True, pin_set=True, reader=None, background=False):
    """Build an app and a test client; by default the PIN is set and the client is unlocked."""
    from datetime import date, datetime

    from kelahelper.app import create_app
    from kelahelper.auth import set_pin

    def default_fetch(url, dest):
        raise AssertionError("network fetch not expected in this test")

    data_dir = tmp_path / "data"
    app = create_app(
        data_dir,
        fetch=fetch or default_fetch,
        today=lambda: today or date(2026, 12, 19),
        now=now or (lambda: datetime(2026, 12, 19, 12, 0)),
        reader=reader,
        background_reads=background,
    )
    app.config["TESTING"] = True
    if pin_set or unlocked:
        set_pin(data_dir, PIN)
    client = app.test_client()
    if unlocked:
        client.post("unlock", data={"pin": PIN})
    return client, app
