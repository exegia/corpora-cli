"""Run the offline TEI feature coverage check and read its verdict."""

import json
from pathlib import Path
from typing import Any

from corpora_cli.validation import reports
from corpora_cli.validation.core import CoreFailureError, CoreRequestError


def coverage_report(source: Path, output: Path) -> tuple[int, dict[str, Any]]:
    if not source.is_dir():
        raise CoreRequestError(
            "TEI coverage requires a TF directory or converted bundle.", "bad_options"
        )
    if output.exists():
        raise CoreRequestError("Choose a new TEI report directory.", "bad_options")
    code = reports.generate("validate-tei", source, output, [])
    if code == 2:
        raise CoreRequestError("Core refused the TEI report request.", "bad_options")
    try:
        verdict = json.loads((output / "verdict.json").read_text())
    except (OSError, ValueError) as error:
        raise CoreFailureError("Core did not produce a readable TEI verdict.") from error
    if (
        not isinstance(verdict, dict)
        or type(verdict.get("passed")) is not bool
        or code != (0 if verdict["passed"] else 1)
    ):
        raise CoreFailureError("Core returned an inconsistent TEI verdict.")
    return code, verdict
