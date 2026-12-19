import stat

import pytest

from conftest import make_client
from kelahelper.profile import Profile, load_profile
from kelahelper.profiles import ProfileStore


def test_first_run_has_default_profile_me(tmp_path):
    s = ProfileStore(tmp_path)
    assert s.list() == [("me", "Me")]


def test_existing_profile_json_is_migrated_to_me(tmp_path):
    (tmp_path / "profile.json").write_text('{"first_name": "Jim"}', encoding="utf-8")
    s = ProfileStore(tmp_path)
    assert load_profile(s.path("me")).first_name == "Jim"
    assert not (tmp_path / "profile.json").exists()


def test_create_makes_slug_ids_and_keeps_label(tmp_path):
    s = ProfileStore(tmp_path)
    a = s.create("Älex Öberg")
    b = s.create("Älex Öberg")
    assert a != b and a.isascii() and set(a) <= set("abcdefghijklmnopqrstuvwxyz0123456789-")
    assert ("Älex Öberg") in [l for _, l in s.list()]


def test_create_rejects_blank_label(tmp_path):
    with pytest.raises(ValueError):
        ProfileStore(tmp_path).create("   ")


def test_path_rejects_unknown_ids_and_traversal(tmp_path):
    s = ProfileStore(tmp_path)
    for bad in ("../x", "nope", ""):
        with pytest.raises(KeyError):
            s.path(bad)


def test_delete_removes_file_but_never_the_last_profile(tmp_path):
    s = ProfileStore(tmp_path)
    pid = s.create("Tristan")
    s.path(pid).write_text("{}")
    s.delete(pid)
    assert pid not in [i for i, _ in s.list()] and not (tmp_path / "profiles" / f"{pid}.json").exists()
    with pytest.raises(ValueError):
        s.delete("me")


def test_profiles_dir_is_private(tmp_path):
    ProfileStore(tmp_path)
    assert stat.S_IMODE((tmp_path / "profiles").stat().st_mode) == 0o700


def test_ui_create_select_and_edit_separate_profiles(tmp_path):
    client, app = make_client(tmp_path)
    client.post("profile", data={"first_name": "Me1"})
    r = client.post("profiles/new", data={"label": "Tristan"})
    assert r.status_code == 302
    html = client.get("profile").get_data(as_text=True)
    assert "Tristan" in html and 'value="Me1"' not in html  # new profile is active and empty
    client.post("profile", data={"first_name": "Tris"})
    pid = next(i for i, l in ProfileStore(tmp_path / "data").list() if l == "Tristan")
    client.post("profiles/select", data={"id": "me"})
    assert 'value="Me1"' in client.get("profile").get_data(as_text=True)
    client.post("profiles/select", data={"id": pid})
    assert 'value="Tris"' in client.get("profile").get_data(as_text=True)


def test_ui_select_unknown_profile_is_ignored(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.post("profiles/select", data={"id": "../x"}).status_code == 302
    assert client.get("profile").status_code == 200


def test_ui_delete_profile(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Alex"})
    pid = next(i for i, l in ProfileStore(tmp_path / "data").list() if l == "Alex")
    client.post(f"profiles/{pid}/delete")
    assert ">Alex</option>" not in client.get("profile").get_data(as_text=True)
