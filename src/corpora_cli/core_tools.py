"""Locate separately installed Core tools."""

import os
import shutil
from pathlib import Path


def find_executable(env_name: str, command_name: str) -> Path | None:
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


def discover_doc4cf() -> Path | None:
    """Resolve the separately installed, isolated Doc4CF worker."""
    return find_executable("CORPORA_DOC4CF_BIN", "corpora-doc4cf")
