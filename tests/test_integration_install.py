"""The add-on installs and updates the Kela integration in Home Assistant's config folder."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import yaml

from kelahelper.integration_install import STATUS, install, main
from conftest import make_client

BUNDLED = Path("custom_components/kela")


def fake(folder: Path, version: str, domain: str = "kela") -> Path:
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"domain": domain, "version": version}), encoding="utf-8")
    (folder / "marker").write_text("old", encoding="utf-8")
    return folder


def bundled_version() -> str:
    return json.loads((BUNDLED / "manifest.json").read_text(encoding="utf-8"))["version"]


def config_dir(tmp_path: Path) -> Path:
    (tmp_path / "homeassistant").mkdir()
    return tmp_path / "homeassistant" / "custom_components"


def test_installs_when_missing(tmp_path):
    cc = config_dir(tmp_path)
    assert install(BUNDLED, cc) == ("installed", bundled_version())
    assert (cc / "kela" / "www" / "app-launch.js").read_bytes() == (BUNDLED / "www" / "app-launch.js").read_bytes()
    assert not list((cc / "kela").rglob("__pycache__"))
    assert sorted(p.name for p in cc.iterdir()) == ["kela"]  # no temporary folders left behind
    for p in (cc / "kela").rglob("*"):
        assert stat.S_IMODE(p.stat().st_mode) == (0o755 if p.is_dir() else 0o644), p


def test_updates_an_older_copy(tmp_path):
    cc = config_dir(tmp_path)
    fake(cc / "kela", "0.1.9")
    assert install(BUNDLED, cc) == ("updated", bundled_version())
    assert not (cc / "kela" / "marker").exists() and sorted(p.name for p in cc.iterdir()) == ["kela"]


def test_leaves_equal_or_newer_copy_alone(tmp_path):
    cc = config_dir(tmp_path)
    fake(cc / "kela", "99.0.0")
    assert install(BUNDLED, cc) == ("current", "99.0.0")
    assert (cc / "kela" / "marker").exists()


def test_leaves_a_foreign_folder_or_link_alone(tmp_path):
    cc = config_dir(tmp_path)
    fake(cc / "kela", "0.0.1", domain="something_else")
    assert install(BUNDLED, cc)[0] == "skipped" and (cc / "kela" / "marker").exists()
    other = fake(tmp_path / "elsewhere", "0.0.1")
    (cc / "kela").rename(tmp_path / "moved")
    os.symlink(other, cc / "kela")
    assert install(BUNDLED, cc)[0] == "skipped" and (other / "marker").exists()


def test_skips_without_the_config_folder(tmp_path):
    assert install(BUNDLED, tmp_path / "missing" / "custom_components")[0] == "skipped"


def test_main_writes_status_only_on_change_and_honours_the_option(tmp_path, capsys):
    cc = config_dir(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    main(["x", str(BUNDLED), str(cc), str(data)])
    status = json.loads((data / STATUS).read_text(encoding="utf-8"))
    assert status["action"] == "installed" and stat.S_IMODE((data / STATUS).stat().st_mode) == 0o600
    (data / STATUS).unlink()
    main(["x", str(BUNDLED), str(cc), str(data)])  # already current: nothing to tell
    assert not (data / STATUS).exists()
    (cc / "kela" / "manifest.json").write_text(json.dumps({"domain": "kela", "version": "0.0.1"}), encoding="utf-8")
    (data / "options.json").write_text(json.dumps({"install_integration": False}), encoding="utf-8")
    main(["x", str(BUNDLED), str(cc), str(data)])
    assert not (data / STATUS).exists() and "option install_integration is off" in capsys.readouterr().out


def test_never_stops_the_addon(tmp_path):
    r = subprocess.run([sys.executable, "-m", "kelahelper.integration_install", str(tmp_path / "nope"),
                        str(tmp_path / "cc"), str(tmp_path / "data")], capture_output=True, text=True)
    assert r.returncode == 0 and "Kela integration:" in r.stdout


def test_home_shows_restart_notice_until_dismissed(tmp_path):
    client, _ = make_client(tmp_path)
    data = tmp_path / "data"
    (data / STATUS).write_text(json.dumps({"action": "updated", "version": "0.2.1", "at": 1}), encoding="utf-8")
    page = client.get("/").get_data(as_text=True)
    assert "updated the Kela integration to 0.2.1" in page and "Restart Home Assistant" in page
    r = client.post("integration-notice/dismiss")
    assert r.status_code == 302 and not (data / STATUS).exists()
    assert "Kela integration" not in client.get("/").get_data(as_text=True)


def test_notice_ignores_odd_status(tmp_path):
    client, _ = make_client(tmp_path)
    (tmp_path / "data" / STATUS).write_text(json.dumps({"action": "installed", "version": "<b>x</b>"}), encoding="utf-8")
    page = client.get("/").get_data(as_text=True)
    assert "installed the Kela integration in Home Assistant" in page and "<b>x</b>" not in page
    (tmp_path / "data" / STATUS).write_text("not json", encoding="utf-8")
    assert "Kela integration" not in client.get("/").get_data(as_text=True)


def test_addon_maps_config_and_installs_before_dropping_root():
    c = yaml.safe_load(Path("addon/addon-config.yaml").read_text(encoding="utf-8"))
    assert {"type": "homeassistant_config", "read_only": False} in c["map"]
    assert c["options"] == {"install_integration": True} and c["schema"] == {"install_integration": "bool"}
    run = Path("addon/run.sh").read_text(encoding="utf-8")
    assert run.index("kelahelper.integration_install") < run.index("setpriv")
    assert "COPY integration/ /integration/" in Path("addon/Dockerfile").read_text(encoding="utf-8")


def test_build_bundles_the_integration(tmp_path):
    out = tmp_path / "kela_helper"
    subprocess.run(["bash", "addon/build.sh", str(out)], check=True)
    assert (out / "integration/kela/manifest.json").read_bytes() == (BUNDLED / "manifest.json").read_bytes()
    assert not list(out.rglob("__pycache__"))
