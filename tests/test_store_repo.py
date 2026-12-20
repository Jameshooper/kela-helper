"""The repository installs from Home Assistant's add-on store (Settings, Add-ons, Repositories)."""
import filecmp
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def tracked() -> list[Path]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [Path(p) for p in out.splitlines()]


def store_configs() -> list[Path]:
    """What the Supervisor takes for add-ons: any config.yaml/yml/json, at any depth, outside hidden folders."""
    return [p for p in tracked()
            if p.stem == "config" and p.suffix in {".yaml", ".yml", ".json"}
            and not any(part.startswith(".") for part in p.parts)]


def test_repository_file_names_this_repo():
    repo = yaml.safe_load((ROOT / "repository.yaml").read_text(encoding="utf-8"))
    assert repo["name"] and repo["url"] == "https://github.com/jameshooper/kela-helper"


def test_store_sees_exactly_one_add_on_the_buildable_one():
    assert store_configs() == [Path("dist/kela_helper/config.yaml")]
    c = yaml.safe_load((ROOT / "dist/kela_helper/config.yaml").read_text(encoding="utf-8"))
    assert c["slug"] == "kela_helper" and (ROOT / "dist/kela_helper/Dockerfile").exists()


def test_store_folder_matches_a_fresh_build(tmp_path: Path):
    out = tmp_path / "kela_helper"
    subprocess.run(["bash", str(ROOT / "addon/build.sh"), str(out)], check=True)
    built = {p.relative_to(out) for p in out.rglob("*") if p.is_file()}
    shipped = {p.relative_to("dist/kela_helper") for p in tracked() if p.parts[:2] == ("dist", "kela_helper")}
    assert built == shipped
    _, mismatch, errors = filecmp.cmpfiles(out, ROOT / "dist/kela_helper", [str(p) for p in built], shallow=False)
    assert mismatch == [] and errors == []
