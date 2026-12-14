"""Core is a private submodule: the public package must neither need nor ship it."""

import configparser
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_submodule_is_pinned_over_https_at_the_agreed_path() -> None:
    modules = configparser.ConfigParser()
    modules.read(ROOT / ".gitmodules", encoding="utf-8")
    section = modules['submodule "crates/corpora-core"']
    assert section["path"] == "crates/corpora-core"
    # HTTPS, so CI can authenticate with an App token and no SSH key is assumed.
    assert section["url"] == "https://github.com/exegia/corpora-core.git"
    assert section["branch"] == "main"


def test_source_distribution_never_ships_core_source() -> None:
    sdist = _pyproject()["tool"]["hatch"]["build"]["targets"]["sdist"]
    assert "/crates" in sdist["exclude"]


def test_wheel_is_built_from_the_cli_package_only() -> None:
    wheel = _pyproject()["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["packages"] == ["src/corpora_cli"]


def test_test_and_lint_runs_stay_out_of_the_submodule() -> None:
    tool = _pyproject()["tool"]
    assert "crates" in tool["pytest"]["ini_options"]["norecursedirs"]
    assert "crates" in tool["ruff"]["extend-exclude"]
