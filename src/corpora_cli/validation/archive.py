"""Validate corpus archives and converted bundles with Core."""

from pathlib import Path
from typing import Any

from corpora_cli.validation.core import CoreUnavailableError, run_json, staged
from corpora_cli.validation.runtime import discover_validator


def validate(target: Path) -> dict[str, Any]:
    """Validate an archive or bundle directory with core and return its verdict."""
    validator = discover_validator()
    if validator is None:
        raise CoreUnavailableError("The validation tool (corpora-validate) is not installed.")
    with staged(target) as archive:
        return run_json([validator, archive.path, "--name", archive.name], "corpora-validate")
