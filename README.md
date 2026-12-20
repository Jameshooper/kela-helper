# kela-helper

Kela helper prepares Finnish Kela benefit forms. It runs as a Home Assistant add-on (`addon/`, see
`addon/README.md`), and a small integration (`custom_components/kela`) puts it in the sidebar and on
the iPhone home screen, the same way the Koti app does.

## Kela in the sidebar and on the home screen

1. Install the add-on first (`addon/README.md`) and start it.
2. Install the integration, in one of two ways:
   - **HACS:** HACS, menu, Custom repositories, add this repository as an *Integration*, then download "Kela helper".
   - **By hand:** copy `custom_components/kela` into `/config/custom_components/` (Samba or SSH add-on).
3. Restart Home Assistant, then Settings, Devices & services, Add integration, **Kela helper**. The add-on is
   found for you (its slug ends in `kela_helper`, for example `local_kela_helper`).
4. A **Kela** page appears in the sidebar for admins (Home Assistant only lets admins open add-on pages).
   On the add-on's Info tab, turn off **Show in sidebar** so only one Kela entry remains.
5. iPhone: open `https://<your Home Assistant address>/kela_static/app.html` in Safari, tap Share, then
   Add to Home Screen. The icon opens straight on the Kela page, also after Home Assistant asks you to sign in.

Kela helper's own PIN still guards the pages: it is what unlocks the encrypted data.

## Development

- Add-on tests: `python -m venv .venv && .venv/bin/pip install -e '.[test]' && .venv/bin/pytest -q`
- Integration tests: `python3.13 -m venv .venv-ha && .venv-ha/bin/pip install -r requirements_test_ha.txt && cd tests_ha && ../.venv-ha/bin/pytest -q`
- Rebuild the add-on folder after changing `kelahelper/`: `bash addon/build.sh dist/kela_helper`
- Bump `custom_components/kela/manifest.json`'s version with each change to the integration, so phones load the new script.
