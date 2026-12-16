"""Build one local archive under the sidecar-owned staging directory.

Runs under Core's Python. Plain text and Markdown go through Core's two operations,
`corpus_validate.convert.to_tei` then `build`. EPUB, PDF and TEI go through their
converters, then Core's `corpus_validate.build` steps describe, check and pack the
dataset. This worker forwards their progress and adds the CLI's own feature check.
"""

import contextlib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

FORMATS = {".txt": "plain", ".md": "markdown", ".pdf": "pdf", ".epub": "epub", ".xml": "tei"}
FIX = {
    "plain": "Save a nonempty UTF-8 text file and select it again.",
    "markdown": "Save a nonempty UTF-8 Markdown file and select it again.",
    "tei": "Correct the reported XML and use the TEI P5 namespace on TEI or teiCorpus.",
    "pdf": "Check the OCR language data and use a legible scan or a text-layer PDF.",
    "epub": "Correct the reported EPUB member, re-export the book and select it again.",
}
PHASES = ["validating", "validating", "converting", "validating_corpus", "finalizing"]
# Core's to_tei phases, as the sidecar's: reading the source checks it; the rest converts.
TO_TEI_PHASES = {
    "reading": "validating",
    "detecting": "validating",
    "building_tei": "converting",
    "segmenting": "converting",
    "finalizing": "converting",  # The TEI folder is written; the archive is still to come.
}
ARCHIVE = Path("finished.corpus")


class Job:
    def __init__(self):
        self.fix = "Select a readable source file and retry."

    def emit(self, **event):
        print(json.dumps(event), file=sys.__stdout__, flush=True)

    def update(self, step, line):
        """Report progress for step 0 received, 1 source check, 2 conversion,
        3 corpus validation and 4 finalizing."""
        phase = PHASES[step]
        self.emit(type="progress", phase=phase, message=line[:1200])

    def run(self, original):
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
        self.update(0, f"Received {name} ({source.stat().st_size:,} bytes).")
        self.update(1, "Checking the source.")
        if not source.stat().st_size:
            raise ValueError("The selected file is empty.")
        if fmt == "tei":
            with source.open("rb") as xml:
                root = next(ElementTree.iterparse(xml, events=("start",)))[1]
                if root.tag not in (
                    "{http://www.tei-c.org/ns/1.0}TEI",
                    "{http://www.tei-c.org/ns/1.0}teiCorpus",
                ):
                    raise ValueError(
                        "The document element must be TEI or teiCorpus in the TEI namespace."
                    )
        if fmt == "pdf":
            with source.open("rb") as pdf:
                if b"%PDF-" not in pdf.read(1024):
                    self.fix = "Export a PDF from the original document and choose that file."
                    raise ValueError("The file has no PDF header.")
        if fmt in ("plain", "markdown"):
            self.build_text(source, fmt)
            return
        bundle = Path("bundle").absolute()
        self.convert_source(source, fmt, bundle)
        roots = list(bundle.rglob("otype.tf"))
        if len(roots) != 1:
            raise ValueError("Expected one converted Text-Fabric dataset.")
        root = roots[0].parent
        self.describe_extraction(root)
        self.fix = "Review the Core validation reasons and regenerate the bundle."
        self.validate_corpus(root, fmt)
        self.finalize(source, fmt, bundle, root)

    def report(self, event):
        """Report one Core event; a passed archive check is also a diagnostic."""
        if event.check:
            self.emit(
                type="diagnostic", severity="info", code="validation_check", message=event.check
            )
        phase = TO_TEI_PHASES[event.phase] if event.operation == "to_tei" else event.phase
        self.emit(type="progress", phase=phase, message=event.message[:1200])

    def forward(self, events):
        for event in events:
            self.report(event)

    def describe_extraction(self, root):
        """Name every node type and feature the converter wrote (step 2)."""
        from corpus_validate.build import describe_dataset

        self.forward(describe_dataset(root))

    def validate_corpus(self, root, fmt):
        """Load the dataset in Context-Fabric and check each node type and feature (step 3)."""
        from corpus_validate.build import check_dataset

        self.forward(check_dataset(root))
        self.check_features(root, fmt)

    def build_text(self, source, fmt):
        """Plain text and Markdown: Core's TEI folder, then Core's verified archive."""
        from corpus_validate.convert import build, to_tei

        with source.open(encoding="utf-8", newline="") as stream:
            if any("\x00" in line for line in stream):
                raise ValueError("The selected text contains a NUL character.")
        tei = to_tei(
            source, Path("tei-workspace").absolute(), source_format=fmt, progress=self.report
        )
        self.fix = "Review the Core validation reasons and convert the source again."
        build(Path(tei["tei_folder"]), ARCHIVE.absolute(), progress=self.report)
        features = Path("archive-dataset").absolute()
        features.mkdir()
        with zipfile.ZipFile(ARCHIVE) as archive:
            for name in archive.namelist():
                if Path(name).parent == Path("corpora") and name.endswith(".tf"):
                    (features / Path(name).name).write_bytes(archive.read(name))
        # Core's build has already packed and verified the archive, so this check
        # reports as part of finalizing.
        self.check_features(features, fmt, step=4)

    def convert_source(self, source, fmt, bundle):
        env = os.environ.copy()
        if fmt == "epub":
            checker = env.get("CORPORA_EPUB_CHECK_BIN")
            converter = env.get("CORPORA_EPUB_TO_TF_BIN")
            segmenter = env.get("CORPORA_SEGMENT")
            if not checker or not converter or not segmenter:
                self.fix = (
                    "Install corpora-epub-check, epub-to-tf and corpora-segment "
                    "and restart the sidecar."
                )
                raise FileNotFoundError("The EPUB converter, checker or segmenter is missing.")
            args = [
                env["CORPORA_CLI_PYTHON"],
                "-m",
                "corpora_cli.conversion.worker",
                "--source",
                str(source),
                "--output",
                str(bundle),
                "--checker",
                checker,
                "--converter",
                converter,
                "--segmenter",
                segmenter,
                "--max-slots",
                str(sys.maxsize),
            ]
        else:
            args = [env["CORPORA_CLI_BIN"], "convert", str(source), "-f", fmt, "-o", str(bundle)]
            if fmt == "pdf":
                # Core's 200-page default bounds shared services. A local conversion
                # is the user's own machine, so lift it as EPUB lifts --max-slots.
                args += ["--", "--max-pages", str(sys.maxsize)]
        if fmt != "epub":
            self.update(2, f"Running the Core {fmt.upper()} converter.")
        tail = ""
        with subprocess.Popen(
            args,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        ) as process:
            for line in process.stdout:
                line = line.strip()
                if not line:
                    continue
                tail = line[-1000:]
                if fmt == "epub":
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("type") == "progress":
                        self.update(1 if event["phase"] == "validating" else 2, event["message"])
                    elif event.get("type") == "diagnostic":
                        self.emit(**event)
                    elif event.get("type") == "worker_result" and event.get("outcome") == "failed":
                        tail = event["message"]
                else:
                    self.update(2, tail)
            code = process.wait()
        if code:
            report = bundle / "conversion-report.json"
            if fmt == "pdf" and report.is_file():
                data = json.loads(report.read_text())
                hints = data.get("gate", {}).get("diagnosis", [])
                if hints:
                    self.fix = " ".join(hints)[:1200]
                raise ValueError(f"PDF conversion {data.get('status', 'failed')}. {tail}")
            if any(
                word in tail.lower()
                for word in ("install", "unavailable", "not found", "not on path")
            ):
                self.fix = (
                    "Install the Core tools for this format and make them available to the CLI."
                )
            raise ValueError(tail or f"Core conversion exited with code {code}.")

    def finalize(self, source, fmt, bundle, root):
        """Pack the validated dataset and verify the packed archive (step 4)."""
        from corpus_validate.build import pack_archive

        manifest, history = self.describe_archive(source, fmt, bundle, root)
        self.forward(pack_archive(root, ARCHIVE, manifest, history))

    def describe_archive(self, source, fmt, bundle, root):
        """The archive's `CorpusManifest` and `CorpusHistoryEntry` list.

        The converters build the dataset with tei-to-tf, whose manifest beside the
        dataset names the document type. EPUB and PDF keep their TEI as
        `document.tei.xml`; a TEI source is its own TEI.
        """
        from importlib.metadata import PackageNotFoundError, version

        from tei_to_tf.doctype import lookup

        dataset = json.loads((root.parent / "manifest.json").read_text(encoding="utf-8"))
        kind = dataset["document_type"]
        tei = source if fmt == "tei" else bundle / "document.tei.xml"
        tei_sha256 = sha256(tei)
        tools = {}
        for name in ("corpora-to-tei", "corpora-tei-to-tf", "corpora-corpus-validate"):
            try:
                tools[name] = version(name)
            except PackageNotFoundError:
                tools[name] = "unknown"
        manifest = {
            "format": "corpus",
            "name": source.stem,
            "document_type": kind["id"],
            "document_type_version": kind["version"],
            "slot_type": lookup(kind["id"], kind["version"]).slot,
            "language": None,
            "licence": None,
            "source_format": fmt,
            "source_sha256": sha256(source),
            "tei_sha256": tei_sha256,
            "tools": tools,
        }
        history = [
            {
                "action": "built",
                "at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "tei_sha256": tei_sha256,
                "tei_edited": False,
            }
        ]
        return manifest, history

    def check_features(self, root, fmt, step=3):
        """Check the Context-Fabric schema of the converted dataset (step 3 by default)."""
        self.fix = (
            "Check the reported feature and regenerate the dataset with the source converter."
        )
        dataset = Path("archive-features").absolute()
        dataset.mkdir()
        for path in sorted(root.glob("*.tf")):
            shutil.copyfile(path, dataset / path.name)
        report = Path("feature-report").absolute()
        cli = os.environ["CORPORA_CLI_BIN"]
        if fmt == "tei":
            args = [cli, "validate", str(dataset), "--tei-report", str(report), "--json"]
            self.update(step, "Checking the Context-Fabric schema and TEI feature coverage.")
        else:
            args = [cli, "explore", str(dataset), "--report", "inventory", "-o", str(report)]
            self.update(step, "Checking the Context-Fabric schema and indexing dataset features.")
        result = subprocess.run(args, capture_output=True, text=True, errors="replace")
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
            step,
            f"Context-Fabric schema validated successfully. {features:,} features "
            f"across {types:,} node types.",
        )
        self.emit(
            type="diagnostic", severity="info", code="validation_check", message="doc4cf_inventory"
        )
        if fmt == "tei":
            self.emit(
                type="diagnostic", severity="info", code="validation_check", message="doc4cf_tei"
            )


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


if __name__ == "__main__":
    job = Job()
    try:
        with contextlib.redirect_stdout(sys.stderr):
            job.run(Path(sys.argv[1]))
        job.emit(type="worker_result", outcome="succeeded")
    except Exception as exc:
        if isinstance(exc, ImportError):
            job.fix = "Use a Core installation that provides corpus_validate.convert."
        job.emit(type="diagnostic", severity="error", code="suggested_fix", message=job.fix)
        job.emit(
            type="worker_result", outcome="failed", message=str(exc)[:1600] or type(exc).__name__
        )
        sys.exit(1)
