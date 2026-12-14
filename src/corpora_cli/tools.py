"""Locate the separately installed tools the commands drive, and this `corpora` itself.

Core's converters and validator and the Cargo-built terminal app are all optional:
each is named by a ``CORPORA_*_BIN`` variable, else taken from the runtime bundle this
CLI runs from, else found on ``PATH``.
"""

import os
import shutil
import sys
from pathlib import Path


class ToolMissingError(Exception):
    """An optional tool this command drives is not installed or not usable."""


#: The file that marks a runtime bundle's root (beside its ``python/`` and ``bin/``).
RUNTIME_MANIFEST = "runtime.json"


def bundle_root() -> Path | None:
    """Return the runtime bundle this interpreter belongs to, or None.

    A bundle (``scripts/build-runtime.sh``) holds ``runtime.json``, the embedded
    CPython in ``python/`` and every tool's launcher in ``bin/``.
    """
    prefix = Path(sys.prefix).resolve()
    root = prefix.parent
    if prefix.name == "python" and (root / RUNTIME_MANIFEST).is_file():
        return root
    return None


def bundled_tool(command_name: str) -> Path | None:
    """Return ``bin/<command_name>`` from the runtime bundle, when there is one."""
    root = bundle_root()
    candidate = root / "bin" / command_name if root else None
    if candidate and candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def corpora_command() -> Path:
    """Return the `corpora` executable this process was started as."""
    if bundled := bundled_tool("corpora"):
        return bundled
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
    """Resolve a tool from its environment variable, else the bundle, else ``PATH``.

    Returns None if it cannot run.
    """
    configured = os.environ.get(env_name)
    candidate = Path(configured).expanduser() if configured else bundled_tool(command_name)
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
