"""`corpora tui`: launching the Ratatui app."""

import json
from pathlib import Path

import pytest

from corpora_cli import cli
from corpora_cli.tests.recorder import calls, clean_environment, tool
from corpora_cli.tools import corpora_command
from corpora_cli.tui import launcher


@pytest.fixture
def log(tmp_path, monkeypatch) -> Path:
    return clean_environment(tmp_path, monkeypatch)


class TestTui:
    def test_the_app_is_started_with_this_cli_first_on_path(self, log, tmp_path, monkeypatch):
        monkeypatch.setenv("CORPORA_RATATUI_BIN", str(tool(tmp_path / "corpora-tui")))
        monkeypatch.chdir(tmp_path)
        assert cli.main(["tui"]) == 0
        recorded = calls(log)
        assert Path(recorded["cwd_env"]).resolve() == tmp_path.resolve()
        assert recorded["path_head"] == str(corpora_command().parent)

    def test_file_browser_lists_supported_regular_sources(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        names = sorted(f"Read{suffix.upper()}" for suffix in cli.EXTENSION_FORMATS)
        for name in names:
            (tmp_path / name).write_bytes(b"123")
        (tmp_path / "private.txt").touch()
        (tmp_path / "folder.xml").mkdir()
        assert json.loads(launcher.tui_environment()["CORPORA_TUI_SOURCES"]) == [
            {"name": name, "size": 3} for name in names
        ]

    def test_picker_lists_nested_sources_and_folders(self, tmp_path, capsys):
        folder = tmp_path / "My Books"
        folder.mkdir()
        (folder / "Volumes").mkdir()
        (folder / "a.EPUB").touch()
        (folder / "notes.txt").touch()
        assert cli.main(["tui-list-sources", "--", str(folder)]) == 0
        assert json.loads(capsys.readouterr().out) == {
            "directory": str(folder.resolve()),
            "parent": str(tmp_path.resolve()),
            "entries": [{"name": "Volumes", "folder": True}, {"name": "a.EPUB", "folder": False}],
        }
        (folder / "edition.ZIP").touch()
        (folder / "book.corpus").touch()
        assert cli.main(["tui-list-sources", "--corpora", "--", str(folder)]) == 0
        entries = json.loads(capsys.readouterr().out)["entries"]
        assert [entry["name"] for entry in entries] == ["Volumes", "book.corpus", "edition.ZIP"]
        assert cli.main(["tui-list-sources", "--", str(folder / "missing")]) == 2

    def test_the_apps_exit_status_is_the_commands(self, log, tmp_path, monkeypatch):
        monkeypatch.setenv("CORPORA_RATATUI_BIN", str(tool(tmp_path / "corpora-tui")))
        monkeypatch.setenv("FAKE_TOOL_EXIT", "3")

        assert cli.main(["tui"]) == 3

    def test_a_configured_binary_that_cannot_run_exits_2(self, log, monkeypatch, capsys):
        monkeypatch.setenv("CORPORA_RATATUI_BIN", "/nonexistent/corpora-tui")

        assert cli.main(["tui"]) == 2

        assert "CORPORA_RATATUI_BIN" in capsys.readouterr().err

    def test_without_cargo_it_exits_2_and_says_what_to_install(
        self, log, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.setenv("CORPORA_TUI_DIR", str(tmp_path / "cache"))
        monkeypatch.setenv("PATH", str(tmp_path))

        assert cli.main(["tui"]) == 2

        assert "Cargo" in capsys.readouterr().err

    def test_the_renderer_option_is_gone_with_opentui(self, log, capsys):
        with pytest.raises(SystemExit) as excinfo:
            cli.main(["tui", "--renderer", "opentui"])

        assert excinfo.value.code == 2
        assert "No such option: --renderer" in capsys.readouterr().err

    def test_the_crate_the_launcher_builds_ships_in_the_package(self):
        assert (launcher.TUI_SOURCE / "Cargo.toml").is_file()
        assert (launcher.TUI_SOURCE / "Cargo.lock").is_file()
        assert (launcher.TUI_SOURCE / "src" / "main.rs").is_file()
