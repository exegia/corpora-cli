"""Discover and install the official Core validator into a private, per-user environment."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from corpora_cli.core_tools import find_executable

_REVISION = "da4d6a12bc57aa7660cf5502d1bc47eda650d43c"  # corpora-core v1.0.1
_SOURCE = (
    f"corpora-corpus-validate @ https://github.com/exegia/corpora-core/archive/{_REVISION}.tar.gz"
    "#subdirectory=packages/corpus-validate"
)


def validator_path() -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "corpora" / "tools" / "validator" / "bin" / "corpora-validate"


def discover_validator() -> Path | None:
    """Return core's ``corpora-validate`` command when it can run."""
    command = find_executable("CORPORA_VALIDATE_BIN", "corpora-validate")
    if command or os.environ.get("CORPORA_VALIDATE_BIN"):
        return command
    managed = validator_path()
    return managed if managed.is_file() and os.access(managed, os.X_OK) else None


def install() -> None:
    if discover_validator():
        return
    if os.environ.get("CORPORA_VALIDATE_BIN"):
        raise ValueError("Correct or unset CORPORA_VALIDATE_BIN before installing the validator.")
    link = validator_path().parents[1]
    link.parent.mkdir(parents=True, exist_ok=True)
    env = Path(tempfile.mkdtemp(prefix="validator-", dir=link.parent)).resolve()
    try:
        python = str(env / "bin/python")
        if uv := shutil.which("uv"):
            commands = [
                [uv, "venv", "--python", sys.executable, str(env)],
                [uv, "pip", "install", "--python", python, _SOURCE],
            ]
        else:
            commands = [
                [sys.executable, "-m", "venv", str(env)],
                [python, "-m", "pip", "install", "--no-input", _SOURCE],
            ]
        for command in [*commands, [str(env / "bin/corpora-validate"), "--help"]]:
            result = subprocess.run(command, capture_output=True, text=True, timeout=600)
            if result.returncode:
                raise ValueError(
                    (result.stderr or result.stdout).strip()[-2000:] or "Install failed"
                )
        try:
            link.symlink_to(env, target_is_directory=True)
        except FileExistsError:
            if not discover_validator():
                raise ValueError(f"Cannot activate validator at {link}") from None
    finally:
        if link.resolve() != env:
            shutil.rmtree(env)
