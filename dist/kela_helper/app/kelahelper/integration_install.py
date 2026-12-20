"""Install or update the Kela integration in Home Assistant's config folder.

The add-on carries a copy of `custom_components/kela`. Each time the add-on starts, run.sh runs
this as root, before the web app starts as its own unprivileged user:

    python -m kelahelper.integration_install <bundled kela folder> <custom_components folder> <data dir>

- If the integration is missing, it is installed.
- If an older version is there (from the add-on, HACS or a hand copy), it is replaced.
- An equal or newer version, a folder that is not this integration, or a symlink is left alone.
- The add-on option `install_integration: false` turns all of this off.

What happened is written to `<data dir>/integration.json`, so the Home page can say that Home
Assistant needs a restart. Nothing here may stop the add-on from starting: every error is
reported and the add-on carries on.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

DOMAIN = "kela"
STATUS = "integration.json"


def _version(folder: Path) -> tuple[int, ...] | None:
    """The integration's version as numbers, or None if the folder is not this integration."""
    try:
        m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if m.get("domain") != DOMAIN:
            return None
        return tuple(int(p) for p in str(m["version"]).split("."))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _enabled(data_dir: Path) -> bool:
    try:
        return json.loads((data_dir / "options.json").read_text(encoding="utf-8")).get("install_integration", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


def _copy(src: Path, dest: Path) -> None:
    """Copy the integration: files 0644 and folders 0755, as Home Assistant's own files are; no caches."""
    shutil.copytree(src, dest, symlinks=False, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for root, dirs, files in os.walk(dest):
        # Integration code, readable like the rest of the config folder; it holds no secrets.
        os.chmod(root, 0o755)  # nosec B103
        for f in files:
            os.chmod(os.path.join(root, f), 0o644)


def install(src: Path, custom_components: Path) -> tuple[str, str]:
    """Install or update; returns (what happened, version). The swap is two renames, so Home
    Assistant never sees a half-copied integration."""
    new = _version(src)
    if new is None:
        return "error", "the add-on's own copy of the integration is unreadable"
    shown = ".".join(map(str, new))
    if custom_components.is_symlink() or not custom_components.parent.is_dir():
        return "skipped", "Home Assistant's config folder is not available"
    custom_components.mkdir(mode=0o755, exist_ok=True)
    dest = custom_components / DOMAIN
    if dest.is_symlink():
        return "skipped", f"{dest} is a link; left alone"
    action = "installed"
    if dest.exists():
        old = _version(dest)
        if old is None:
            return "skipped", f"{dest} is not this integration; left alone"
        if old >= new:
            return "current", ".".join(map(str, old))
        action = "updated"
    tmp = custom_components / f".{DOMAIN}.new"
    gone = custom_components / f".{DOMAIN}.old"
    for leftover in (tmp, gone):
        if leftover.exists() and not leftover.is_symlink():
            shutil.rmtree(leftover)
    _copy(src, tmp)
    if dest.exists():
        dest.rename(gone)
    tmp.rename(dest)
    shutil.rmtree(gone, ignore_errors=True)
    return action, shown


def main(argv: list[str]) -> int:
    src, custom_components, data_dir = (Path(a) for a in argv[1:4])
    if not _enabled(data_dir):
        print("Kela integration: not installed (add-on option install_integration is off)")
        return 0
    try:
        action, detail = install(src, custom_components)
    except OSError as e:
        action, detail = "error", f"{type(e).__name__}: {e.strerror or e}"
    print(f"Kela integration: {action} ({detail})")
    if action in ("installed", "updated"):
        status = data_dir / STATUS
        tmp = status.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"action": action, "version": detail, "at": int(time.time())}, f)
        os.replace(tmp, status)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as e:  # never stop the add-on from starting
        print(f"Kela integration: error ({type(e).__name__})")
        sys.exit(0)
