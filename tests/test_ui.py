import re

from conftest import make_client

PAGES = ["/", "forms", "forms?q=matkakorvaus", "forms?q=seepra", "profile", "scan", "mcp-token", "travel"]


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
        assert "<script src=" not in html and 'rel="stylesheet"' not in html, p


def test_home_shows_four_task_tiles(tmp_path):
    client, _ = make_client(tmp_path)
    html = client.get("/").get_data(as_text=True)
    tiles = re.findall(r'<a class="tile" href="([^"]+)"', html)
    assert tiles == ["forms", "scan", "profile", "mcp-token"]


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
    assert groups == ["Name and ID", "Contact", "Bank"]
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
