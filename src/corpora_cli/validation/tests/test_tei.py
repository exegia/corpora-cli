"""`corpora validate --tei-report`: the verdict is the JSON output and the exit code."""

import json

import pytest

from corpora_cli import cli


@pytest.mark.parametrize("passed", [True, False])
def test_tei_report_json_and_exit_code(tmp_path, monkeypatch, capsys, passed):
    output = tmp_path / "coverage"

    def worker(operation, source, directory, extra):
        assert (operation, source, directory, extra) == ("validate-tei", tmp_path, output, [])
        directory.mkdir()
        (directory / "verdict.json").write_text(json.dumps({"passed": passed}))
        return int(not passed)

    monkeypatch.setattr(cli.reports, "generate", worker)
    args = ["validate", str(tmp_path), "--tei-report", str(output), "--json"]
    assert cli.main(args) == int(not passed)
    assert json.loads(capsys.readouterr().out) == {"passed": passed}
