"""Launch the Ratatui terminal app.

This directory is the app's Rust crate as well as this Python package. Cargo
builds the crate on first use; the launcher then runs the built executable.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from corpora_cli.conversion.formats import EXTENSION_FORMATS
from corpora_cli.tools import ToolMissingError, corpora_command, find_executable

TUI_SOURCE = Path(__file__).resolve().parent


def _version() -> str:
    try:
        return metadata.version("corpora-cli")
    except metadata.PackageNotFoundError:
        return "dev"


def tui_workdir() -> Path:
    """Writable cache for the terminal app's built executable."""
    base = os.environ.get("CORPORA_TUI_DIR")
    if base:
        return Path(base).expanduser()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "corpora" / f"tui-{_version()}"


def browse_sources(directory: Path, *, corpora: bool = False) -> dict:
    """List one directory for the terminal picker without traversing its children."""
    extensions = {".zip", ".corpus"} if corpora else EXTENSION_FORMATS
    directory = directory.resolve(strict=True)
    entries = []
    with os.scandir(directory) as children:
        for child in children:
            try:
                folder = child.is_dir()
                if folder or (Path(child.name).suffix.lower() in extensions and child.is_file()):
                    entries.append({"name": child.name, "folder": folder})
            except OSError:
                continue
    entries.sort(key=lambda entry: (not entry["folder"], entry["name"].casefold(), entry["name"]))
    return {"directory": str(directory), "parent": str(directory.parent), "entries": entries}


def tui_environment() -> dict[str, str]:
    """The app's environment: this `corpora` first on PATH, and where it was started."""
    env = dict(os.environ)
    env["PATH"] = f"{corpora_command().parent}{os.pathsep}{env.get('PATH', '')}"
    env["CORPORA_TUI_VERSION"] = _version()
    env["CORPORA_TUI_CWD"] = str(Path.cwd())
    # Only the launch directory's supported sources are offered as shortcuts.
    # Paths outside this list remain available through the manual source field.
    sources = []
    try:
        with os.scandir() as entries:
            for entry in entries:
                if Path(entry.name).suffix.lower() in EXTENSION_FORMATS and entry.is_file():
                    sources.append({"name": entry.name, "size": entry.stat().st_size})
                    if len(sources) == 100:
                        break
    except OSError:
        pass
    env["CORPORA_TUI_SOURCES"] = json.dumps(sorted(sources, key=lambda item: item["name"]))
    return env


def run_tui() -> int:
    """Run the terminal app in this terminal and return its exit status.

    The locked Rust crate is built once per source revision, unless
    ``CORPORA_RATATUI_BIN`` names an executable to run instead.
    """
    env = tui_environment()
    if os.environ.get("CORPORA_RATATUI_BIN"):
        binary = find_executable("CORPORA_RATATUI_BIN", "corpora-tui")
        if binary is None:
            raise ToolMissingError("CORPORA_RATATUI_BIN must point to an executable.")
    else:
        crate = TUI_SOURCE
        digest = hashlib.sha256(f"{sys.platform}-{platform.machine()}".encode())
        for path in sorted(
            [
                crate / "Cargo.toml",
                crate / "Cargo.lock",
                *(p for p in (crate / "src").rglob("*") if p.is_file()),
            ]
        ):
            digest.update(path.relative_to(crate).as_posix().encode() + b"\0" + path.read_bytes())
        target = tui_workdir().resolve() / "ratatui" / digest.hexdigest()[:24]
        binary = target / "bin" / ("corpora-tui.exe" if os.name == "nt" else "corpora-tui")
        if not binary.is_file():
            cargo = shutil.which("cargo")
            if not cargo:
                raise ToolMissingError(
                    "the terminal app needs Cargo for its first build, or set CORPORA_RATATUI_BIN."
                )
            result = subprocess.run(
                [
                    cargo,
                    "install",
                    "--path",
                    ".",
                    "--locked",
                    "--target",
                    "host-tuple",
                    "--root",
                    str(target),
                    "--target-dir",
                    str(target / "build"),
                ],
                cwd=crate,
                stdout=sys.stderr,
            )
            if result.returncode:
                return result.returncode
    return subprocess.call([str(binary)], env=env)
