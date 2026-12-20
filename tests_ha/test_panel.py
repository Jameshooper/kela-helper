"""The sidebar page: what it is given, and what its script may ask Home Assistant for."""
from __future__ import annotations

import json
import re
from pathlib import Path

from custom_components.kela import panel
from custom_components.kela.const import CONF_ADDON

WWW = Path(panel.__file__).parent / "www"


async def setup(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_panel_registered_admin_only(hass, entry, frontend):
    add, _, add_js, _ = frontend
    await setup(hass, entry)
    kw = add.await_args.kwargs
    assert kw["frontend_url_path"] == "kela" and kw["webcomponent_name"] == "kela-panel"
    assert kw["module_url"].startswith("/kela_static/kela-panel.js?v=") and kw["require_admin"] is True
    assert kw["config"] == {"addon": "local_kela_helper"} and kw["sidebar_icon"] == "mdi:file-document-edit"
    assert kw["sidebar_title"] == "Kela"
    assert add_js.call_args.args[1].startswith("/kela_static/app-launch.js?v=")


async def test_options_choose_another_addon_and_bad_slugs_fall_back(hass, entry, frontend):
    add, *_ = frontend
    hass.config_entries.async_update_entry(entry, options={CONF_ADDON: "abc123_kela_helper"})
    await setup(hass, entry)
    assert add.await_args.kwargs["config"] == {"addon": "abc123_kela_helper"}
    hass.config_entries.async_update_entry(entry, options={CONF_ADDON: "x;y"})
    await hass.async_block_till_done()
    assert add.await_args.kwargs["config"] == {"addon": "local_kela_helper"}


async def test_unload_removes_panel_and_launcher(hass, entry, frontend):
    _, remove, _, remove_js = frontend
    await setup(hass, entry)
    hass.data["frontend_panels"]["kela"] = object()
    assert await hass.config_entries.async_unload(entry.entry_id)
    remove.assert_called_with(hass, "kela")
    assert remove_js.called


async def test_no_panel_without_front_end(hass, entry):
    await setup(hass, entry)  # bare Home Assistant: nothing to register, nothing breaks


def test_script_only_asks_supervisor_for_the_addon():
    js = (WWW / "kela-panel.js").read_text(encoding="utf-8")
    assert set(re.findall(r'type:\s*"([a-z_/]+)"', js)) == {"supervisor/api"}
    endpoints = set(re.findall(r'sup\(\s*[`"]([^`"]+)[`"]', js))
    assert endpoints == {"/addons/${slug}/info", "/ingress/session", "/ingress/validate_session"}
    assert "SameSite=Strict" in js and ";Secure" in js and "path=/api/hassio_ingress/" in js
    assert 'startsWith("/api/hassio_ingress/")' in js and "is_admin" in js
    assert "setInterval" in js and "60000" in js and "clearInterval" in js


def test_launch_script_uses_kela_marker_and_page():
    js = (WWW / "app-launch.js").read_text(encoding="utf-8")
    assert '"/kela"' in js and '"kela-app"' in js and "koti" not in js.lower()


def test_home_screen_page_and_manifest():
    html = (WWW / "app.html").read_text(encoding="utf-8")
    assert 'localStorage.setItem("kela-app", "1")' in html and 'location.replace("/kela")' in html
    assert 'href="/kela_static/app.webmanifest"' in html and "Add to Home Screen" in html
    m = json.loads((WWW / "app.webmanifest").read_text(encoding="utf-8"))
    assert m["start_url"] == "/kela_static/app.html" and m["display"] == "standalone"
    for icon in m["icons"]:
        assert (WWW / icon["src"].rsplit("/", 1)[1]).is_file()
