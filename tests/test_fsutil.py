import os
import stat
from pathlib import Path

import pytest

from kelahelper.fsutil import write_private
from kelahelper.profile import Profile
from kelahelper.profiles import ProfileStore
from kelahelper.vault import Sealer


def test_write_private_is_owner_only_and_leaves_no_temp_files(tmp_path: Path):
    f = tmp_path / "x.json"
    write_private(f, b"hello")
    assert f.read_bytes() == b"hello" and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_failed_replace_keeps_old_file_and_cleans_temp(tmp_path: Path, monkeypatch):
    f = tmp_path / "x.json"
    write_private(f, b"old")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        write_private(f, b"new")
    assert f.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_save_profile_is_atomic(tmp_path: Path, monkeypatch):
    sealer = Sealer(bytes(32))
    store = ProfileStore(tmp_path, lambda: sealer)
    store.save("me", Profile(first_name="Old"))
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        store.save("me", Profile(first_name="New"))
    assert store.load("me").first_name == "Old"
