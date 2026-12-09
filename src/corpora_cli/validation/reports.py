"""Export inventory, reference and validation artifacts through Core's report worker."""

import sys
from pathlib import Path

from corpora_cli.conversion.runner import run_converter
from corpora_cli.core_archive import CoreUnavailableError
from corpora_cli.core_tools import discover_doc4cf


def generate(operation: str, source: Path, output: Path, extra: list[str]) -> int:
    tool = discover_doc4cf()
    if tool is None:
        raise CoreUnavailableError("Install corpora-doc4cf or set CORPORA_DOC4CF_BIN")
    tf = source / "tf" if (source / "tf" / "otype.tf").is_file() else source
    return run_converter(
        [tool, operation, tf, output, *extra], lambda line: print(line, file=sys.stderr)
    )
