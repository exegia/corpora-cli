"""Run one of Core's conversion operations under the sidecar-owned staging directory.

Runs under Core's Python. Every format takes Core's one route, `corpus_validate.convert`:
`detect` proposes a document type, `to_tei` writes TEI and validates it, and `build` makes
the `.corpus` from valid TEI only. This worker receives the source, forwards Core's
progress and findings, and adds the CLI's own feature check.
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

FORMATS = {
    ".txt": "plain",
    ".md": "markdown",
    ".markdown": "markdown",
    ".pdf": "pdf",
    ".epub": "epub",
    ".xml": "tei",
    ".tei": "tei",
}
FIX = {
    "plain": "Save a nonempty UTF-8 text file and select it again.",
    "markdown": "Save a nonempty UTF-8 Markdown file and select it again.",
    "tei": "Correct the reported XML and use the TEI P5 namespace on TEI or teiCorpus.",
    "pdf": "Check the OCR language data and use a legible scan or a text-layer PDF.",
    "epub": "Correct the reported EPUB member, re-export the book and select it again.",
}
# Core's phases before the build, as the sidecar's: reading the source checks it; the
# rest converts, and the archive is still to come when Core has written the TEI folder.
TEI_PHASES = {
    "reading": "validating",
    "detecting": "validating",
    "building_tei": "converting",
    "segmenting": "converting",
    "finalizing": "converting",
}
ARCHIVE = Path("finished.corpus")
# `source_to_tei` publishes this folder: Core's TEI folder (text.xml, a file for each
# chapter or book of a long text in parts/, report.json, detection.json), the input of
# Core's `build` and of `tei_to_corpus`.
TEI_FOLDER = "tei-output"


class RefusedError(ValueError):
    """A request the worker declines, with a code the client can act on."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Console(io.TextIOBase):
    """Collect Python's separate writes for a single print into one diagnostic."""

    def __init__(self, on_line):
        self.on_line = on_line
        self.pending = ""

    def writable(self):
        return True

    def write(self, text):
        lines = (self.pending + text).split("\n")
        self.pending = lines.pop()
        for line in lines:
            self.on_line(line.removesuffix("\r"))
        return len(text)

    def flush(self):
        if self.pending:
            line, self.pending = self.pending, ""
            self.on_line(line)


class Job:
    def __init__(self):
        self.fix = "Select a readable source file and retry."
        # What only the terminal event carries, such as `detect`'s result.
        self.result = {}
        self.reported = set()

    def emit(self, **event):
        print(json.dumps(event), file=sys.__stdout__, flush=True)

    def console(self, line):
        self.emit(type="diagnostic", severity="info", code="console", message=line)

    def update(self, phase, line):
        self.emit(type="progress", phase=phase, message=line[:1200])

    def report(self, event):
        """Report one Core event; a passed archive check is also a diagnostic."""
        if event.check:
            self.emit(
                type="diagnostic", severity="info", code="validation_check", message=event.check
            )
        self.update(
            event.phase if event.operation == "build" else TEI_PHASES[event.phase], event.message
        )

    def emit_finding(self, finding):
        """One Core finding as a diagnostic the app can group.

        A build repeats what made the TEI invalid, so a finding is reported once.
        """
        severity = finding.get("severity")
        event = {
            "type": "diagnostic",
            "severity": severity if severity in ("info", "warning", "error") else "warning",
            "code": str(finding.get("code") or "finding")[:120],
            "message": str(finding.get("message") or "")[:1200],
            "stage": str(finding.get("stage") or "tei")[:60],
        }
        for key in ("page", "line"):
            if isinstance(finding.get(key), int):
                event[key] = finding[key]
        for key in ("suggestion", "member"):
            if finding.get(key):
                event[key] = str(finding[key])[:1200]
        if (frame := json.dumps(event, sort_keys=True)) not in self.reported:
            self.reported.add(frame)
            self.emit(**event)

    @contextlib.contextmanager
    def core(self, code):
        """Report what Core found before it refused; `code` then names the refusal."""
        from corpus_validate.convert import ConversionError

        try:
            yield
        except ConversionError as error:
            findings = getattr(error, "findings", None) or []
            for finding in findings:
                self.emit_finding(finding)
            if findings:
                raise RefusedError(code, str(error)) from error
            raise

    def receive(self, original):
        """Copy the source into the staging directory and find its format."""
        name = original.name
        if Path(name).name != name or "\\" in name or Path(name).suffix.lower() not in FORMATS:
            raise ValueError("Choose .txt, .md, .pdf, .epub, or TEI .xml.")
        fmt = FORMATS[Path(name).suffix.lower()]
        self.fix = FIX[fmt]
        sources = Path("source")
        sources.mkdir()
        source = (sources / name).absolute()
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(original, flags), "rb") as reader, source.open("xb") as writer:
            before = os.fstat(reader.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Choose a regular source file.")
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            after = os.fstat(reader.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("The source changed while being read. Select it again.")
        self.update("validating", f"Received {name} ({source.stat().st_size:,} bytes).")
        if not source.stat().st_size:
            raise ValueError("The selected file is empty.")
        if fmt in ("plain", "markdown"):
            with source.open(encoding="utf-8", newline="") as stream:
                if any("\x00" in line for line in stream):
                    raise ValueError("The selected text contains a NUL character.")
        return source, fmt

    def run_detect(self, original):
        """`detect`: propose the document type and write nothing."""
        source, fmt = self.receive(original)
        from corpus_validate.convert import detect

        # Only a PDF is refused with findings here: each page that is not legible.
        with self.core("legibility_gate"):
            self.result["detection"] = detect(
                source, source_format=fmt, progress=self.report, **kept_reading(fmt)
            )

    def to_tei(self, original, document_type):
        """Core's TEI folder for a source, as `ToTeiResult`, with its findings reported."""
        source, fmt = self.receive(original)
        from corpus_validate.convert import to_tei

        with self.core("legibility_gate"):
            result = to_tei(
                source,
                Path("tei-workspace").absolute(),
                document_type=document_type,
                source_format=fmt,
                progress=self.report,
                **kept_reading(fmt),
            )
        for finding in result["report"]["findings"]:
            self.emit_finding(finding)
        return result

    def run_tei(self, original, document_type=None):
        """`source_to_tei`: write Core's TEI folder for the reader to review."""
        result = self.to_tei(original, document_type)
        os.rename(result["tei_folder"], TEI_FOLDER)
        detection, summary = result["detection"], result["report"]
        self.emit(
            type="diagnostic",
            severity="info",
            code="tei_ready",
            message=json.dumps(
                {
                    "title": summary["title"],
                    "document_type": summary["document_type"],
                    "tei_sha256": summary["tei_sha256"],
                    "source_format": summary["source"]["format"],
                    "findings": len(summary["findings"]),
                    "detection": {
                        key: detection[key]
                        for key in (
                            "document_type",
                            "confidence",
                            "auto_selected",
                            "confirmed_by_user",
                        )
                    }
                    | {"candidates": detection["candidates"][:4]},
                }
            ),
        )
        self.update("finalizing", "Wrote the TEI folder for review.")

    def run(self, original, document_type=None):
        """`source_to_corpus`: one source to a verified archive, without a review."""
        result = self.to_tei(original, document_type)
        self.fix = "Review the reported findings and convert the source again."
        self.build(Path(result["tei_folder"]))

    def run_build(self, text_path, expected_sha256=None):
        """`tei_to_corpus`: Core's `build` on a reviewed TEI folder.

        A client names the TEI it validated, by Core's fingerprint of the whole text, and
        only that is built. `corpora edit build` has no such step: it builds the folder
        as it is, and Core validates it.
        """
        folder = Path(text_path).parent
        if Path(text_path).name != "text.xml":
            raise ValueError("Choose the text.xml of a TEI folder.")
        self.update("validating", f"Received the TEI folder {folder.name}.")
        staged = Path("tei").absolute()
        staged.mkdir()
        for name in ("text.xml", "report.json", "detection.json"):
            if (folder / name).is_file():
                shutil.copyfile(folder / name, staged / name)
        if (folder / "parts").is_dir():
            # Links stay links, and Core refuses them: the text must be in the folder.
            shutil.copytree(folder / "parts", staged / "parts", symlinks=True, ignore=not_tei)
        if expected_sha256 is not None:
            self.update("validating", "Checking that this TEI is the one you validated.")
        self.fix = "Restore the files of the TEI folder, or convert the source again."
        with self.core("tei_not_valid"):
            found = fingerprint(staged)
        if expected_sha256 is not None and found != expected_sha256:
            self.fix = "Review the TEI again and validate it before building the corpus."
            raise RefusedError(
                "tei_not_validated",
                "The TEI changed after it was validated; validate this version first.",
            )
        self.fix = "Review the Core validation reasons and correct the TEI."
        self.build(staged)

    def build(self, tei_folder):
        """Core's verified archive from a TEI folder, then the CLI's check of its features."""
        from corpus_validate.convert import build

        with self.core("tei_not_valid"):
            build(tei_folder, ARCHIVE.absolute(), progress=self.report)
        dataset = Path("archive-dataset").absolute()
        dataset.mkdir()
        with zipfile.ZipFile(ARCHIVE) as archive:
            for name in archive.namelist():
                if Path(name).parent == Path("corpora") and name.endswith(".tf"):
                    (dataset / Path(name).name).write_bytes(archive.read(name))
        self.check_features(dataset)

    def check_features(self, dataset):
        """Check the dataset's Context-Fabric schema and TEI feature coverage.

        Core has already packed and verified the archive, so this is part of finalizing.
        """
        self.fix = (
            "Check the reported feature and regenerate the dataset with the source converter."
        )
        report = Path("feature-report").absolute()
        cli = os.environ["CORPORA_CLI_BIN"]
        self.update("finalizing", "Checking the Context-Fabric schema and TEI feature coverage.")
        result = subprocess.run(
            [cli, "validate", str(dataset), "--tei-report", str(report), "--json"],
            capture_output=True,
            text=True,
            errors="replace",
        )
        if result.returncode:
            details = (result.stderr.strip() or result.stdout.strip())[-1000:]
            verdict = report / "verdict.json"
            if verdict.is_file():
                details = json.dumps(json.loads(verdict.read_text())["findings"])[:1000]
            if "CORPORA_REPORT_WORKER_BIN" in details:
                self.fix = (
                    "Install corpora-report-worker or set CORPORA_REPORT_WORKER_BIN "
                    "and restart the app."
                )
            raise ValueError(f"Context-Fabric feature validation failed. {details}")
        inventory = json.loads((report / "inventory.json").read_text())
        features = len(inventory["features"])
        types = len(inventory["structure"]["node_types_in_corpus_order"])
        self.update(
            "finalizing",
            f"Context-Fabric schema validated successfully. {features:,} features "
            f"across {types:,} node types.",
        )
        for check in ("doc4cf_inventory", "doc4cf_tei"):
            self.emit(type="diagnostic", severity="info", code="validation_check", message=check)


def not_tei(_, names):
    """What is not a part of the text, such as the files Finder adds."""
    return [name for name in names if name.startswith(".") or not name.endswith(".xml")]


def fingerprint(folder):
    """Core's fingerprint of a TEI folder: the SHA-256 of its whole text, files joined."""
    try:
        from corpus_validate.parts import read_folder
    except ImportError:  # a Core that writes the whole text in text.xml
        if (folder / "parts").is_dir():
            raise ValueError("Update Core to build a TEI folder with parts.") from None
        return sha256(folder / "text.xml")
    return read_folder(folder).sha256


def kept_reading(fmt):
    """Where Core keeps what it reads of a PDF: the sidecar's folder, shared by its jobs.

    Reading a scan takes seconds a page, and a reader who confirms the type that `detect`
    proposed would otherwise wait for it twice.
    """
    cache = os.environ.get("CORPORA_SIDECAR_CACHE")
    return {"cache": Path(cache)} if cache and fmt == "pdf" else {}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


if __name__ == "__main__":
    job = Job()
    try:
        # archive_worker.py OPERATION PATH [DOCUMENT_TYPE | EXPECTED_TEI_SHA256]
        operation, path, *rest = sys.argv[1:]
        run = {
            "detect": job.run_detect,
            "source_to_tei": job.run_tei,
            "source_to_corpus": job.run,
            "tei_to_corpus": job.run_build,
        }[operation]
        with (
            Console(job.console) as stdout,
            Console(job.console) as stderr,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            run(Path(path), *rest)
        job.emit(type="worker_result", outcome="succeeded", **job.result)
    except Exception as exc:
        if isinstance(exc, ImportError):
            job.fix = "Use a Core installation that provides corpus_validate.convert."
        job.emit(type="diagnostic", severity="error", code="suggested_fix", message=job.fix)
        result = {"message": str(exc)[:1600] or type(exc).__name__}
        if isinstance(exc, RefusedError):
            result["code"] = exc.code
        job.emit(type="worker_result", outcome="failed", **result)
        sys.exit(1)
