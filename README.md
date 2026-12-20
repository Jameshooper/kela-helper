# kela-helper

Kela helper prepares Finnish Kela benefit forms. It runs as a Home Assistant add-on (`addon/`, see
`addon/README.md`), and a small integration (`custom_components/kela`) puts it in the sidebar and on
the iPhone home screen, the same way the Koti app does.

## Kela in the sidebar and on the home screen

1. Install the add-on first and start it: Settings, Add-ons, Add-on store, menu (⋮), Repositories, add
   `https://github.com/jameshooper/kela-helper`, then install "Kela Helper" (more in `addon/README.md`).
2. The add-on installs the integration (`custom_components/kela`) into Home Assistant's config folder when it starts,
   and updates it whenever a newer add-on carries a newer version. Kela helper's Home page then says to restart
   Home Assistant. To manage the integration yourself instead (HACS, or copying `custom_components/kela` into
   `/config/custom_components/`), turn off **install_integration** on the add-on's Configuration tab. The add-on never
   replaces an equal or newer copy, a folder that is not this integration, or a link.
3. Restart Home Assistant, then Settings, Devices & services, Add integration, **Kela helper**. The add-on is
   found for you (its slug ends in `kela_helper`: `local_kela_helper` for a copy in `/addons`, a short code then
   `_kela_helper` for one from the store). If you change add-on, set it again under the integration's Configure.
4. A **Kela** page appears in the sidebar for admins (Home Assistant only lets admins open add-on pages).
   On the add-on's Info tab, turn off **Show in sidebar** so only one Kela entry remains.
5. iPhone: open `https://<your Home Assistant address>/kela_static/app.html` in Safari, tap Share, then
   Add to Home Screen. The icon opens straight on the Kela page, also after Home Assistant asks you to sign in.

Kela helper's own PIN still guards the pages: it is what unlocks the encrypted data.

## Development

- Add-on tests: `python -m venv .venv && .venv/bin/pip install -e '.[test]' && .venv/bin/pytest -q`
- Integration tests: `python3.13 -m venv .venv-ha && .venv-ha/bin/pip install -r requirements_test_ha.txt && cd tests_ha && ../.venv-ha/bin/pytest -q`
- Rebuild the add-on folder after changing `kelahelper/`: `bash addon/build.sh dist/kela_helper`. `dist/kela_helper` is what
  the add-on store installs, and a test fails when it is out of date. The add-on's settings live in `addon/addon-config.yaml`
  (not `config.yaml`, so the store sees only one add-on).
- Bump `custom_components/kela/manifest.json`'s version with each change to the integration, so phones load the new script
  and the add-on knows to update the installed copy. Rebuild `dist/kela_helper` too: it carries the integration.
