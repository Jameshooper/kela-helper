import re

from conftest import app_store, make_client, pid_of, profile_store, sealer_for

PAGES = ["/", "forms", "forms?q=matkakorvaus", "forms?q=seepra", "profile", "scan", "photos", "mcp-token", "travel"]


def test_every_page_has_exactly_one_h1(tmp_path):
    client, _ = make_client(tmp_path)
    for p in PAGES:
        html = client.get(p).get_data(as_text=True)
        assert len(re.findall(r"<h1[\s>]", html)) == 1, p


def test_nav_has_home_forms_profile_and_marks_current(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms").get_data(as_text=True)
    nav = re.search(r'<nav class="nav".*?</nav>', html, re.S).group(0)
    for href in ('href="./"', 'href="forms"', 'href="profile"'):
        assert href in nav
    assert re.search(r'href="forms"[^>]*aria-current="page"', nav)
    assert "travel" not in nav


def test_no_absolute_links_and_no_outside_assets(tmp_path):
    client, _ = make_client(tmp_path)
    for p in PAGES:
        html = client.get(p).get_data(as_text=True)
        assert not re.search(r'(href|action|src)="/', html), p
        own = ["photos.js"] if p == "photos" else []
        assert sorted(re.findall(r'<script src="static/([^"]+)" defer>', html)) == ["app.js", *own], p
        assert len(re.findall(r'<script', html)) == 1 + len(own), p
        assert 'rel="stylesheet"' not in html and " on" + "change=" not in html and " on" + "submit=" not in html, p


def test_home_shows_its_task_tiles(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("/").get_data(as_text=True)
    tiles = re.findall(r'<a class="tile" href="([^"]+)"', html)
    assert tiles == ["forms", "photos", "scan", "profile", "mcp-token"]


def test_search_results_are_rows_with_code_badges(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms?q=matkakorvaus").get_data(as_text=True)
    assert re.search(r'<a class="row" href="forms/SV4\?lang=fi">\s*<span class="badge">SV4</span>', html)
    assert 'class="seg"' in html


def test_no_match_message_is_a_note(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms?q=seepra").get_data(as_text=True)
    assert re.search(r'class="note"[^>]*>\s*<p>No match', html)


def test_links_on_a_form_page_climb_back_to_the_app_root(tmp_path):
    # forms/SV4 is one folder deep: relative links must start with ../ to reach Home, Forms, Profile.
    from test_forms_routes import fetcher
    client, _ = make_client(tmp_path, fetch=fetcher([]))
    html = client.get("forms/SV4").get_data(as_text=True)
    nav = re.search(r'<nav class="nav".*?</nav>', html, re.S).group(0)
    assert re.findall(r'href="([^"]+)"', nav) == ["../", "../forms", "../profile"]
    assert 'href="../manifest.webmanifest"' in html and 'href="../static/icon-192.png"' in html


def test_profile_fields_grouped_and_save_is_sticky(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("profile").get_data(as_text=True)
    groups = re.findall(r'class="group-title">([^<]+)<', html)
    assert groups == ["Name and ID", "Contact", "Bank", "Applications"]
    assert re.search(r'class="sticky-actions">\s*<button[^>]*class="btn btn-primary"', html)


def test_each_page_has_one_primary_action(tmp_path):
    client, _ = make_client(tmp_path)
    for p in ["scan", "mcp-token", "travel"]:
        html = client.get(p).get_data(as_text=True)
        assert html.count("btn btn-primary") == 1, p


def test_pin_pages_keep_errors_visible_in_new_style(tmp_path):
    client, _ = make_client(tmp_path, unlocked=False)
    html = client.post("unlock", data={"pin": "000000"}).get_data(as_text=True)
    assert 'class="warn"' in html and "Wrong PIN" in html and "btn btn-primary" in html


def test_profile_page_with_two_profiles_selects_and_deletes_the_active_one(tmp_path):
    from kelahelper.profiles import ProfileStore
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Alex"})
    pid = next(i for i, l in profile_store(tmp_path).list() if l == "Alex")
    client.post("profiles/select", data={"id": pid})
    html = client.get("profile").get_data(as_text=True)
    assert f'<option value="{pid}" selected>Alex</option>' in html
    assert f'action="profiles/{pid}/delete"' in html


def test_fill_error_page_links_back_to_search_from_its_depth(tmp_path):
    def broken(url, dest):
        raise OSError("timed out")
    client, _ = make_client(tmp_path, fetch=broken)
    r = client.post("forms/SV4/fill", data={"lang": "fi"})
    html = r.get_data(as_text=True)
    assert r.status_code == 502
    assert 'href="../../forms"' in html and 'href="../forms"' not in html


def test_current_menu_label_uses_the_readable_link_colour(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("forms").get_data(as_text=True)
    assert ".nav a[aria-current=page]{color:var(--link)}" in html


def test_home_has_person_picker_with_active_selected(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    html = client.get("/").get_data(as_text=True)
    assert 'action="profiles/select"' in html
    assert f'<option value="{pid_of(tmp_path, "Anna")}" selected' in html


def test_select_from_home_returns_home(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    r = client.post("profiles/select", data={"id": "me", "next": ""})
    assert r.headers["Location"] in ("../", "./")


def test_select_ignores_unknown_next(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post("profiles/select", data={"id": "me", "next": "https://evil.example"})
    assert r.headers["Location"].endswith("profile")


def test_application_page_links_climb_to_root(tmp_path):
    from kelahelper.applications import ApplicationStore, Field
    client, _ = make_client(tmp_path)
    d = tmp_path / "data"
    i = app_store(tmp_path).add(
        "me", "SV4", "", "fi", "", [Field("TX 1", "x", "text", 1, "v")], "2026-12-19T10:00:00")
    html = client.get(f"applications/{i}").get_data(as_text=True)
    assert 'href="../profile"' in html and 'href="../forms"' in html


def test_no_page_takes_focus_on_load(tmp_path):
    # In the Home Assistant iPhone app the pages run in a frame; a field that takes focus on load
    # makes iOS keep scrolling the page out of view, so it flashes and goes blank.
    client, _ = make_client(tmp_path)
    for p in PAGES:
        assert "autofocus" not in client.get(p).get_data(as_text=True), p
    from pathlib import Path
    for t in (Path(__file__).parent.parent / "kelahelper" / "templates").glob("*.html"):
        assert "autofocus" not in t.read_text(encoding="utf-8"), t.name
