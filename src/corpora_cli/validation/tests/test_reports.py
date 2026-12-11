"""`corpora explore` and `corpora graph` against a stand-in report worker.

Core's ``corpora-report-worker`` is not installed with this CLI. The tests name
a script through ``CORPORA_REPORT_WORKER_BIN`` that records its argv, so they pin
how the worker is found and what it is asked.
"""

import json
from pathlib import Path

import pytest

from corpora_cli import cli

WORKER = """
import json, pathlib, sys
pathlib.Path(sys.argv[0]).with_suffix(".argv").write_text(json.dumps(sys.argv[1:]))
"""


@pytest.fixture
def dataset(tmp_path) -> Path:
    tf = tmp_path / "dataset" / "tf"
    tf.mkdir(parents=True)
    (tf / "otype.tf").write_text("@node\n", encoding="utf-8")
    return tf.parent


@pytest.fixture
def worker(tmp_path, monkeypatch) -> Path:
    """Install a stand-in report worker; return the file its argv is recorded in."""
    script = tmp_path / "corpora-report-worker"
    script.write_text(f"#!/usr/bin/env python3\n{WORKER}", encoding="utf-8")
    script.chmod(0o700)
    monkeypatch.setenv("CORPORA_REPORT_WORKER_BIN", str(script))
    return script.with_suffix(".argv")


@pytest.mark.parametrize(
    ("command", "operation"),
    [
        (["explore"], "inventory"),
        (["explore", "--report", "markdown"], "markdown"),
        (["graph"], "site"),
    ],
)
def test_runs_the_worker_named_by_the_environment(
    command, operation, dataset, worker, tmp_path, capsys
):
    output = tmp_path / "report"

    assert cli.main([*command, str(dataset), "--output", str(output)]) == 0

    assert json.loads(worker.read_text()) == [operation, str(dataset / "tf"), str(output)]
    assert capsys.readouterr().out.strip() == str(output)


@pytest.mark.parametrize("command", ["explore", "graph"])
def test_missing_worker_exits_2_and_names_the_variable(
    command, dataset, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("CORPORA_REPORT_WORKER_BIN", "/nonexistent/corpora-report-worker")

    assert cli.main([command, str(dataset), "--output", str(tmp_path / "report")]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "corpora-report-worker" in captured.err
    assert "CORPORA_REPORT_WORKER_BIN" in captured.err
