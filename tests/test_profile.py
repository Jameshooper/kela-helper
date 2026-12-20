from kelahelper.profile import Profile, profile_from_json, profile_to_json


def test_roundtrip_preserves_nordic_chars():
    p = Profile(first_name="Äijä", last_name="Öberg-Åström", email="ä@ö.fi")
    assert profile_from_json(profile_to_json(p)) == p


def test_unknown_keys_are_ignored():
    assert profile_from_json(b'{"first_name": "A", "shoe": 42}') == Profile(first_name="A")
