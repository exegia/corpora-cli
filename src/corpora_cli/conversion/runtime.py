"""Discover Core tools for EPUB, TEI and PDF conversion."""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from corpora_cli.tools import find_executable

# Default character-slot bound for local EPUB jobs. corpora-core has no fixed
# ceiling, so callers may raise it; the core's 500 MiB byte limits still apply.
# Jobs run on the user's own machine, so this is above the core's 1,000,000 default.
DEFAULT_MAX_SLOTS = 8_000_000


@dataclass(frozen=True)
class EpubRuntime:
    checker: Path
    converter: Path


def _atomic_publish_supported() -> bool:
    libc = ctypes.CDLL(None)
    if sys.platform == "darwin":
        return hasattr(libc, "renameatx_np")
    if sys.platform.startswith("linux"):
        return hasattr(libc, "renameat2")
    return False


def discover_epub_runtime() -> EpubRuntime | None:
    """Return tools only when both the core validator and exporter can run."""
    if os.name != "posix" or not _atomic_publish_supported():
        return None
    checker = find_executable("CORPORA_EPUB_CHECK_BIN", "corpora-epub-check")
    converter = find_executable("CORPORA_EPUB_TO_TF_BIN", "epub-to-tf")
    if checker is None or converter is None:
        return None
    return EpubRuntime(checker=checker, converter=converter)


@dataclass(frozen=True)
class PdfRuntime:
    converter: Path
    # None means the caller names the tool itself (`--extractor`, `--segmenter`).
    extractor: Path | None
    segmenter: Path | None


def discover_tei_converter() -> Path | None:
    """Return the core ``tei-to-tf`` command when it can run."""
    return find_executable("CORPORA_TEI_TO_TF_BIN", "tei-to-tf")


def discover_segmenter() -> Path | None:
    """Return the core ``corpora-segment`` command, which adds words to TEI."""
    return find_executable("CORPORA_SEGMENT_BIN", "corpora-segment")


def discover_pdf_runtime(
    *, extractor_supplied: bool = False, segmenter_supplied: bool = False
) -> PdfRuntime | None:
    """Return the core PDF tools only when the conversion can actually start.

    ``pdf-to-tf`` needs the Rust ``corpora-pdf-extract`` and ``corpora-segment``
    binaries. Each must be discoverable unless the caller passes its own
    ``--extractor`` or ``--segmenter``.
    """
    converter = find_executable("CORPORA_PDF_TO_TF_BIN", "pdf-to-tf")
    if converter is None:
        return None
    extractor = segmenter = None
    if not extractor_supplied:
        extractor = find_executable("CORPORA_PDF_EXTRACT_BIN", "corpora-pdf-extract")
        if extractor is None:
            return None
    if not segmenter_supplied:
        segmenter = discover_segmenter()
        if segmenter is None:
            return None
    return PdfRuntime(converter=converter, extractor=extractor, segmenter=segmenter)
