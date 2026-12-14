"""Tool discovery inside a runtime bundle (scripts/build-runtime.sh)."""

import sys

import pytest

from corpora_cli import tools
from corpora_cli.validation.core import discover_core_python


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """A bundle laid out like the real one, with this interpreter's prefix inside it."""
    root = tmp_path / "corpora-runtime-macos-aarch64"
    (root / "python" / "bin").mkdir(parents=True)
    (root / "bin").mkdir()
    (root / "runtime.json").write_text('{"protocol": 1}')
    for name in ("corpora", "epub-to-tf", "corpora-report-worker"):
        launcher = root / "bin" / name
        launcher.write_text("#!/bin/sh\n")
        launcher.chmod(0o755)
    python = root / "python" / "bin" / "python3.13"
    python.write_text("")
    python.chmod(0o755)
    monkeypatch.setattr(sys, "prefix", str(root / "python"))
    monkeypatch.setattr(sys, "executable", str(python))
    for name in ("CORPORA_EPUB_TO_TF_BIN", "CORPORA_REPORT_WORKER_BIN", "CORPORA_CORE_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    return root.resolve()


def test_a_bundle_supplies_its_own_tools(bundle):
    assert tools.bundle_root() == bundle
    assert (
        tools.find_executable("CORPORA_EPUB_TO_TF_BIN", "epub-to-tf") == bundle / "bin/epub-to-tf"
    )
    assert tools.corpora_command() == bundle / "bin/corpora"
    assert discover_core_python() == bundle / "python/bin/python3.13"


def test_a_variable_still_overrides_the_bundle(bundle, tmp_path, monkeypatch):
    own = tmp_path / "epub-to-tf"
    own.write_text("#!/bin/sh\n")
    own.chmod(0o755)
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(own))

    assert tools.find_executable("CORPORA_EPUB_TO_TF_BIN", "epub-to-tf") == own.resolve()


def test_a_tool_the_bundle_lacks_falls_back_to_path(bundle, monkeypatch):
    monkeypatch.setenv("PATH", "")

    assert tools.bundled_tool("pdf-to-tf") is None
    assert tools.find_executable("CORPORA_PDF_TO_TF_BIN", "pdf-to-tf") is None


def test_an_ordinary_install_has_no_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))

    assert tools.bundle_root() is None
    assert tools.bundled_tool("corpora") is None
