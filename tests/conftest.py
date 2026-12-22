import os
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from reportlab.pdfgen import canvas

os.environ.setdefault("KELA_KDF_LOG2N", "10")  # fast key derivation in tests; the app uses 2^17


class CsrfClient(FlaskClient):
    """Test client that adds the session's CSRF token to every form POST, like the app's own pages do."""

    csrf = True

    def open(self, *args, **kwargs):
        method = kwargs.get("method", "GET")
        data = kwargs.get("data")
        if self.csrf and method == "POST" and (data is None or isinstance(data, dict)) and "json" not in kwargs:
            with self.session_transaction() as s:
                token = s.setdefault("csrf", "test-csrf-token")
            data = dict(data or {})
            data.setdefault("csrf", token)
            kwargs["data"] = data
        return super().open(*args, **kwargs)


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


PIN = "1234567890"
_APPS = {}


def legacy_pin(data_dir, pin=PIN):
    """pin.json as Kela helper 0.2 wrote it: a scrypt hash of the PIN, and no keys.json yet."""
    import hashlib
    import json
    salt = b"0123456789abcdef"
    h = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    (Path(data_dir) / "pin.json").write_text(json.dumps({"salt": salt.hex(), "hash": h.hex(), "failures": 0,
                                                         "locked_until": None}))


def make_client(tmp_path, fetch=None, today=None, now=None, unlocked=True, pin_set=True, reader=None, background=False,
                clock=None, legacy=False):
    """Build an app and a test client; by default the PIN is set and the client is unlocked."""
    from datetime import date, datetime

    from kelahelper.app import create_app
    from kelahelper.auth import set_pin
    from kelahelper.keys import create_keys, mark_recovery_shown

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
    app.test_client_class = CsrfClient
    if legacy:  # updating from 0.2: the first unlock makes keys.json
        legacy_pin(data_dir)
    elif pin_set or unlocked:
        set_pin(data_dir, PIN)
        create_keys(data_dir, PIN)
        mark_recovery_shown(data_dir)
    client = app.test_client()
    if unlocked:
        client.post("unlock", data={"pin": PIN})
    _APPS[str(tmp_path)] = app
    return client, app


def token_in(html):
    """The Claude token from where the page shows it (random CSRF tokens elsewhere in the page can look like one)."""
    import re
    return re.search(r'<code class="select-all">(kh_[A-Za-z0-9_-]+)</code>', html).group(1)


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


def filled_download(client, response):
    """Fill now saves the form and opens it as an application; this follows that to the PDF's bytes."""
    import re
    loc = response.headers["Location"]
    assert re.match(r"\.\./\.\./applications/\d+\?filled=", loc), loc
    page = client.get(loc.replace("../../", "")).get_data(as_text=True)
    name = re.search(r'href="(?:\.\./)*download/([^"]+)"', page).group(1)
    return client.get(f"download/{name}").data
