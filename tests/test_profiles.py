import stat

import pytest

from conftest import app_store, make_client, profile_store, sealer_for
from kelahelper.profile import Profile
from kelahelper.profiles import ProfileStore
from kelahelper.vault import Locked, Sealer

SEALER = Sealer(bytes(32))


@pytest.fixture
def store(tmp_path):
    return ProfileStore(tmp_path, lambda: SEALER)


def test_first_run_has_default_profile_me(store):
    assert store.list() == [("me", "Me")]


def test_new_store_writes_nothing(tmp_path, store):
    assert list((tmp_path / "profiles").iterdir()) == []


def test_profiles_on_disk_are_sealed(tmp_path, store):
    pid = store.create("Anna Virtanen")
    store.save(pid, Profile(first_name="Anna", iban="FI2112345600000785"))
    files = list((tmp_path / "profiles").iterdir())
    assert len(files) == 2
    for f in files:
        raw = f.read_bytes()
        assert raw.startswith(b"KH2") and b"Anna" not in raw and b"FI21" not in raw
    assert store.load(pid).iban == "FI2112345600000785"
    assert (pid, "Anna Virtanen") in store.list()


def test_locked_store_raises(tmp_path):
    def locked():
        raise Locked("locked")
    s = ProfileStore(tmp_path, locked)
    with pytest.raises(Locked):
        s.create("Anna")


def test_load_missing_profile_is_empty(store):
    assert store.load("me") == Profile()


def test_create_makes_unique_ids_and_keeps_label(store):
    a = store.create("Älex Öberg")
    b = store.create("Älex Öberg")
    assert a != b and a.isascii() and set(a) <= set("abcdefghijklmnopqrstuvwxyz0123456789-")
    assert ("Älex Öberg") in [l for _, l in store.list()]


def test_create_rejects_blank_label(store):
    with pytest.raises(ValueError):
        store.create("   ")


def test_path_rejects_unknown_ids_and_traversal(store):
    for bad in ("../x", "nope", ""):
        with pytest.raises(KeyError):
            store.path(bad)
        with pytest.raises(KeyError):
            store.load(bad)


def test_delete_removes_file_but_never_the_last_profile(tmp_path, store):
    pid = store.create("Tristan")
    store.save(pid, Profile(first_name="T"))
    store.delete(pid)
    assert pid not in [i for i, _ in store.list()] and not (tmp_path / "profiles" / f"{pid}.json").exists()
    with pytest.raises(ValueError):
        store.delete("me")


def test_profiles_dir_is_private(tmp_path, store):
    assert stat.S_IMODE((tmp_path / "profiles").stat().st_mode) == 0o700


def test_ui_create_select_and_edit_separate_profiles(tmp_path):
    client, app = make_client(tmp_path)
    client.post("profile", data={"first_name": "Me1"})
    r = client.post("profiles/new", data={"label": "Tristan"})
    assert r.status_code == 302
    html = client.get("profile").get_data(as_text=True)
    assert "Tristan" in html and 'value="Me1"' not in html  # new profile is active and empty
    client.post("profile", data={"first_name": "Tris"})
    pid = next(i for i, l in profile_store(tmp_path).list() if l == "Tristan")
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
    pid = next(i for i, l in profile_store(tmp_path).list() if l == "Alex")
    client.post(f"profiles/{pid}/delete")
    assert ">Alex</option>" not in client.get("profile").get_data(as_text=True)


def test_new_profile_ids_do_not_contain_the_name(tmp_path, store):
    pid = store.create("Tristan Virtanen")
    assert "tristan" not in pid and store.has(pid)
    store.save(pid, Profile(first_name="Tristan"))
    assert not any("tristan" in p.name.lower() for p in (tmp_path / "profiles").iterdir())
