"""The references commands without the corpora-ref core installed."""

import sys

import pytest

from corpora_cli import cli


def test_missing_core_has_actionable_error(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(sys.modules, "corpora_ref", None)
    with pytest.raises(SystemExit) as exc:
        cli.main(["references", "check", str(tmp_path / "missing.json")])
    assert exc.value.code == 2
    assert "corpora-ref" in capsys.readouterr().err


def test_help_does_not_require_core(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "corpora_ref", None)
    assert cli.main(["references", "--help"]) == 0
    assert "retrieve" in capsys.readouterr().out
