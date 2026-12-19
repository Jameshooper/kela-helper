import stat
from pathlib import Path

from kelahelper.profile import Profile, load_profile, save_profile


def test_roundtrip_preserves_nordic_chars(tmp_path: Path):
    p = Profile(first_name="Äijä", last_name="Öberg-Åström", email="ä@ö.fi")
    f = tmp_path / "profile.json"
    save_profile(p, f)
    assert load_profile(f) == p


def test_save_sets_owner_only_permissions(tmp_path: Path):
    f = tmp_path / "profile.json"
    save_profile(Profile(first_name="A"), f)
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_load_missing_file_returns_empty_profile(tmp_path: Path):
    assert load_profile(tmp_path / "nope.json") == Profile()
