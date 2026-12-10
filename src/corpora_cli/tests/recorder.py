"""A stand-in executable that records how it was called.

The launch tests point the CLI at it in place of the terminal app, so they pin
the launch contract (arguments, environment, exit codes) without building it.
"""

from pathlib import Path

RECORDER = """#!/bin/sh
{
  printf 'argv:'; for a in "$@"; do printf '\\t%s' "$a"; done; printf '\\n'
  printf 'cwd_env:%s\\n' "$CORPORA_TUI_CWD"
  printf 'cwd:%s\\n' "$PWD"
  printf 'path_head:%s\\n' "${PATH%%:*}"
} >> "$FAKE_TOOL_LOG"
exit "${FAKE_TOOL_EXIT:-0}"
"""


def tool(path: Path) -> Path:
    """Install the recorder at ``path``."""
    path.write_text(RECORDER, encoding="utf-8")
    path.chmod(0o700)
    return path


def calls(path: Path) -> dict[str, str]:
    """What the recorder logged for its last call."""
    return dict(line.split(":", 1) for line in path.read_text().splitlines())


def clean_environment(tmp_path: Path, monkeypatch) -> Path:
    """Point the recorder at a fresh log and drop inherited tool settings."""
    import os

    path = tmp_path / "tool.log"
    monkeypatch.setenv("FAKE_TOOL_LOG", str(path))
    for name in [n for n in os.environ if n.startswith("CORPORA_")]:
        monkeypatch.delenv(name)
    return path
