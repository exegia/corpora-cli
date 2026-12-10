"""Locate the separately installed tools the commands drive, and this `corpora` itself.

Core's converters and validator and the Cargo-built terminal app are all optional:
each is named by a ``CORPORA_*_BIN`` variable or found on ``PATH``.
"""

import os
import shutil
import sys
from pathlib import Path


class ToolMissingError(Exception):
    """An optional tool this command drives is not installed or not usable."""


def corpora_command() -> Path:
    """Return the `corpora` executable this process was started as."""
    candidate = Path(sys.argv[0])
    if candidate.name == "corpora" and candidate.is_file():
        return candidate.resolve()
    beside = Path(sys.executable).parent / "corpora"
    if beside.is_file():
        return beside
    found = shutil.which("corpora")
    if found:
        return Path(found)
    raise ToolMissingError("the corpora command is not on PATH.")


def find_executable(env_name: str, command_name: str) -> Path | None:
    """Resolve a tool from its environment variable, else ``PATH``; None if it cannot run."""
    configured = os.environ.get(env_name)
    candidate = Path(configured).expanduser() if configured else None
    if candidate is None:
        discovered = shutil.which(command_name)
        candidate = Path(discovered) if discovered else None
    if candidate is None:
        return None
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        return None
    return resolved
