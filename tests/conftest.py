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
_APPS = {}


def make_client(tmp_path, fetch=None, today=None, now=None, unlocked=True, pin_set=True, reader=None, background=False,
                clock=None):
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
        **({"clock": clock} if clock else {}),
    )
    app.config["TESTING"] = True
    if pin_set or unlocked:
        set_pin(data_dir, PIN)
    client = app.test_client()
    if unlocked:
        client.post("unlock", data={"pin": PIN})
    _APPS[str(tmp_path)] = app
    return client, app


def kela(app):
    """The app's own stores and vault (they need the app to be unlocked)."""
    return app.extensions["kela"]


def sealer_for(tmp_path):
    """The data key of the app made for this test (the app must be unlocked)."""
    return _APPS[str(tmp_path)].extensions["kela"]["vault"].current()


def app_store(tmp_path):
    from kelahelper.applications import ApplicationStore
    d = tmp_path / "data"
    return ApplicationStore(d / "applications.db", d / "originals", lambda: sealer_for(tmp_path))


def profile_store(tmp_path):
    from kelahelper.profiles import ProfileStore
    return ProfileStore(tmp_path / "data", lambda: sealer_for(tmp_path))


def pid_of(tmp_path, label):
    """The (random) id of the profile with this name."""
    return next(i for i, l in profile_store(tmp_path).list() if l == label)
