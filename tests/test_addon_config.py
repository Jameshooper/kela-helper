import subprocess
from pathlib import Path

import yaml

ADDON = Path("addon")


def config() -> dict:
    return yaml.safe_load((ADDON / "addon-config.yaml").read_text(encoding="utf-8"))


def test_config_enables_ingress_on_8099():
    c = config()
    assert c["ingress"] is True and c["ingress_port"] == 8099


def test_direct_port_disabled_by_default():
    assert config()["ports"] == {"8099/tcp": None}


def test_config_supports_aarch64_and_amd64():
    assert {"aarch64", "amd64"} <= set(config()["arch"])


def test_sidebar_entry_is_admin_only():
    c = config()
    assert c["panel_admin"] is True and c["panel_title"] == "Kela"


def test_run_script_sets_data_dir_to_slash_data_and_starts_server():
    run = (ADDON / "run.sh").read_text(encoding="utf-8")
    assert "KELA_DATA_DIR=/data" in run and "gunicorn" in run and "8099" in run


def test_build_assembles_self_contained_addon_folder(tmp_path: Path):
    out = tmp_path / "kela_helper"
    subprocess.run(["bash", str(ADDON / "build.sh"), str(out)], check=True)
    for rel in ["config.yaml", "Dockerfile", "run.sh", "app/kelahelper/app.py",
                "app/kelahelper/templates/base.html", "app/kelahelper/static/manifest.webmanifest",
                "app/kelahelper/data/playbooks/travel_taxi.yaml", "app/pyproject.toml", "requirements.lock",
                "app/kelahelper/static/app.js"]:
        assert (out / rel).exists(), rel
    names = {p.name for p in out.rglob("*")}
    assert not names & {"tests", ".venv", "__pycache__", "profile.json", "pin.json"}


def test_version_041_ships_cryptography_and_tzdata():
    import tomllib
    assert config()["version"] == "0.4.2"
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert {"cryptography", "tzdata"} <= set(project["dependencies"]) and project["version"] == "0.4.2"


def test_image_is_pinned_hashed_and_runs_unprivileged():
    docker = (ADDON / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim@sha256:" in docker and "--require-hashes" in docker and "--no-deps /app" in docker
    lock = (ADDON / "requirements.lock").read_text(encoding="utf-8")
    pinned = [line for line in lock.splitlines() if line and not line.startswith((" ", "#"))]
    assert pinned and all("==" in line for line in pinned)
    assert lock.count("--hash=sha256:") >= len(pinned)
    run = (ADDON / "run.sh").read_text(encoding="utf-8")
    assert "setpriv --reuid=kela" in run and "KELA_REQUIRE_RAM_TMP=1" in run and "KELA_REQUIRE_INGRESS_SETUP=1" in run


def test_backups_skip_cached_and_filled_forms():
    assert {"forms/*", "filled/*"} <= set(config()["backup_exclude"])


def test_temp_files_go_to_ram():
    # uploads over 500 KB are spooled to a temp file; keep those (and SQLite's temp) off the disk
    run = (ADDON / "run.sh").read_text(encoding="utf-8")
    assert "export TMPDIR=/dev/shm" in run
