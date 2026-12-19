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
