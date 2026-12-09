"""Launch the Ratatui POC, OpenTUI baseline, and optional Rex panes.

The Python package carries renderer sources. Cargo builds the native renderer
on first use; Bun runs the OpenTUI baseline. Rex is discovered separately.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path

from corpora_cli.conversion.formats import EXTENSION_FORMATS
from corpora_cli.core_tools import find_executable

PACKAGE_DIR = Path(__file__).resolve().parent
TUI_SOURCE = PACKAGE_DIR / "tui"
REX_SCRIPTS = PACKAGE_DIR / "rex"

# Variables a Rex pane does not inherit from this process (it starts from the
# Rex server's environment), so they are passed on the command line.
_FORWARDED_PREFIX = "CORPORA_"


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


def _version() -> str:
    try:
        return metadata.version("corpora-cli")
    except metadata.PackageNotFoundError:
        return "dev"


def tui_workdir() -> Path:
    """Writable cache for the staged OpenTUI app and its native dependencies."""
    base = os.environ.get("CORPORA_TUI_DIR")
    if base:
        return Path(base).expanduser()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "corpora" / f"tui-{_version()}"


def stage_tui(bun: Path) -> Path:
    """Install a complete app atomically; concurrent launches can share the winner."""
    sources = [
        TUI_SOURCE / name
        for name in (
            "App.tsx",
            "main.tsx",
            "package.json",
            "bun.lock",
            "bunfig.toml",
            "tsconfig.json",
        )
    ]
    sources.extend((TUI_SOURCE / "src").rglob("*"))
    files = {
        path.relative_to(TUI_SOURCE): path.read_bytes()
        for path in sources
        if path.is_file() and ".test." not in path.name
    }
    digest = hashlib.sha256(f"{sys.platform}-{platform.machine()}".encode())
    for name, data in sorted(files.items()):
        digest.update(os.fsencode(name) + b"\0" + hashlib.sha256(data).digest())
    base = tui_workdir().resolve()
    target = base / digest.hexdigest()[:24]
    if target.is_dir():
        return target
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as staging:
        app = Path(staging) / "app"
        for name, data in files.items():
            destination = app / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        subprocess.run(
            [str(bun), "install", "--frozen-lockfile", "--production"],
            cwd=app,
            stdout=sys.stderr,
            check=True,
        )
        try:
            app.rename(target)
        except OSError as exc:
            if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) or not target.is_dir():
                raise
    return target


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


def run_ratatui() -> int:
    """Build the locked Rust POC once per source revision, or run an explicit binary."""
    env = tui_environment()
    if os.environ.get("CORPORA_RATATUI_BIN"):
        binary = find_executable("CORPORA_RATATUI_BIN", "corpora-ratatui")
        if binary is None:
            raise ToolMissingError("CORPORA_RATATUI_BIN must point to an executable.")
    else:
        crate = PACKAGE_DIR / "ratatui"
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
        binary = target / "bin" / ("corpora-ratatui.exe" if os.name == "nt" else "corpora-ratatui")
        if not binary.is_file():
            cargo = shutil.which("cargo")
            if not cargo:
                raise ToolMissingError(
                    "the Ratatui POC needs Cargo for its first build, or set CORPORA_RATATUI_BIN."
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


def run_tui(renderer: str = "ratatui") -> int:
    """Run the terminal app in this terminal and return its exit status."""
    if renderer == "ratatui":
        return run_ratatui()
    bun = find_executable("CORPORA_BUN_BIN", "bun")
    if bun is None:
        raise ToolMissingError(
            "the OpenTUI terminal app needs Bun (https://bun.sh): install `bun` on PATH "
            "or set CORPORA_BUN_BIN."
        )
    try:
        app = stage_tui(bun)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    return subprocess.call([str(bun), "run", "start"], cwd=app, env=tui_environment())


def _rex() -> Path:
    rex = find_executable("CORPORA_REX_BIN", "rex")
    if rex is None:
        raise ToolMissingError(
            "this command drives Rex (https://www.superlogical.com/rex): `rex` is not on PATH."
        )
    if not (os.environ.get("REX_BLOCK") or os.environ.get("REX_SESSION")):
        raise ToolMissingError(
            "not inside a Rex session: run this from a Rex terminal, or set REX_SESSION."
        )
    return rex


def _forwarded_environment() -> list[str]:
    return [
        f"{name}={value}"
        for name, value in sorted(os.environ.items())
        if name.startswith(_FORWARDED_PREFIX) and value
    ]


def pane_argv(arguments: list[str]) -> list[str]:
    """The command a Rex pane runs for ``corpora <arguments>``."""
    forwarded = _forwarded_environment()
    command = [str(corpora_command()), *arguments]
    return ["/usr/bin/env", *forwarded, *command] if forwarded else command


def _rex_do(script: str, arguments: dict[str, object]) -> int:
    rex = _rex()
    argv = [str(rex), "do", str(REX_SCRIPTS / script), "--args", json.dumps(arguments)]
    # The script prints one JSON object; it is this command's stdout.
    return subprocess.call(argv)  # noqa: S603 - resolved paths


def run_in_pane(
    arguments: list[str],
    *,
    where: str = "below",
    label: str | None = None,
    wait: bool = True,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> int:
    """Run ``corpora <arguments>`` in a new Rex pane; return its exit status."""
    payload: dict[str, object] = {
        "argv": pane_argv(arguments),
        "where": where,
        "label": label or f"corpora {arguments[0]}",
        "cwd": str(cwd or Path.cwd()),
        "wait": wait,
    }
    if timeout is not None:
        payload["timeout"] = timeout
    return _rex_do("run.lua", payload)


def open_workspace(cwd: Path | None = None) -> int:
    """Open a Rex tab with the terminal app beside a shell."""
    return _rex_do(
        "workspace.lua",
        {"tui": pane_argv(["tui"]), "cwd": str(cwd or Path.cwd())},
    )
