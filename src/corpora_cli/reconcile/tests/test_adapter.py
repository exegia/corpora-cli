"""Exercise optional dependency handling even in public clones."""

import sys

import pytest

from corpora_cli import cli


@pytest.mark.parametrize("command", ["schema", "reconcile"])
def test_absent_core_only_blocks_comparison(monkeypatch, tmp_path, capsys, command):
    monkeypatch.setitem(sys.modules, "corpora_reconcile", None)
    document = tmp_path / "sample.md"
    document.write_text("# Example")
    args = [str(document)] if command == "schema" else [str(tmp_path), "--schema", str(document)]
    with pytest.raises(SystemExit, match="2"):
        cli.main([command, *args])
    captured = capsys.readouterr()
    assert not captured.out
    assert "source-reconcile" in captured.err
    assert cli.main([command, "--help"]) == 0
