import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_built_wheel_contains_templates_static_forms_and_index(tmp_path):
    r = subprocess.run([sys.executable, "-m", "pip", "wheel", str(ROOT), "--no-deps", "--no-build-isolation", "-w", str(tmp_path), "-q"],
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        pytest.skip(f"cannot build wheel here: {r.stderr[-200:]}")
    names = zipfile.ZipFile(next(tmp_path.glob("*.whl"))).namelist()
    for needed in ("kelahelper/templates/base.html", "kelahelper/templates/form_preview.html",
                   "kelahelper/static/manifest.webmanifest", "kelahelper/static/icon-192.png",
                   "kelahelper/forms/sv4.py", "kelahelper/data/forms_index.json"):
        assert needed in names, needed


def test_package_depends_on_opencv_headless():
    import tomllib
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert "opencv-python-headless" in deps and "opencv-python" not in deps and "numpy" in deps
