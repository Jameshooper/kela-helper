import io

from reportlab.pdfgen import canvas

from conftest import make_client
from kelahelper.profile import load_profile
from kelahelper.profiles import ProfileStore


def old_pdf(pid="131052-308T"):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(50, 730, "Henkilötunnus")
    c.acroForm.textfield(name="TX 1", x=50, y=700, width=200, height=22, value=pid)
    c.drawString(50, 650, "Sähköpostiosoite")
    c.acroForm.textfield(name="TX 2", x=50, y=620, width=200, height=22, value="old@example.fi")
    c.showPage()
    c.save()
    return buf.getvalue()


def upload(client, data, name="old.pdf"):
    return client.post("scan", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")


def test_scan_shows_candidates_without_saving(tmp_path):
    client, _ = make_client(tmp_path)
    html = upload(client, old_pdf()).get_data(as_text=True)
    assert "131052-308T" in html and "old@example.fi" in html
    assert load_profile(ProfileStore(tmp_path / "data").path("me")).personal_id == ""


def test_apply_saves_only_checked_values_into_active_profile(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post("scan/apply", data={"use_personal_id": "on", "personal_id": "131052-308T", "email": "old@example.fi"})
    assert r.status_code == 302
    p = load_profile(ProfileStore(tmp_path / "data").path("me"))
    assert p.personal_id == "131052-308T" and p.email == ""


def test_apply_rejects_invalid_values_and_unknown_fields(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("scan/apply", data={"use_personal_id": "on", "personal_id": "010190-123A",
                                    "use_iban": "on", "iban": "FI00 0000", "use_secret": "on", "secret": "x"})
    p = load_profile(ProfileStore(tmp_path / "data").path("me"))
    assert p.personal_id == "" and p.iban == ""


def test_apply_goes_to_the_selected_profile(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Alex"})
    client.post("scan/apply", data={"use_email": "on", "email": "alex@example.fi"})
    store = ProfileStore(tmp_path / "data")
    pid = next(i for i, l in store.list() if l == "Alex")
    assert load_profile(store.path(pid)).email == "alex@example.fi"
    assert load_profile(store.path("me")).email == ""


def test_upload_is_not_kept_on_disk(tmp_path):
    client, _ = make_client(tmp_path)
    upload(client, old_pdf())
    leftovers = [p for p in (tmp_path / "data").rglob("*") if p.is_file() and p.suffix in (".pdf", ".png", ".jpg")]
    assert leftovers == []


def test_no_file_or_wrong_type_is_a_400(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post("scan", data={}, content_type="multipart/form-data").status_code == 400
    assert upload(client, b"just text").status_code == 400


def test_oversized_upload_is_rejected(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post("scan", data={"file": (io.BytesIO(b"%PDF" + b"0" * (13 * 1024 * 1024)), "big.pdf")},
                    content_type="multipart/form-data")
    assert r.status_code == 413
