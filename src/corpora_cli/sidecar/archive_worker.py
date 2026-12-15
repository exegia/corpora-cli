"""Build one local archive under the sidecar-owned staging directory.

Runs under Core's Python. Describing the dataset, checking it in Context-Fabric and
packing and verifying the archive are Core's `corpus_validate.build` steps; this
worker forwards their progress and adds the CLI's own feature check.
"""

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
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
        bundle = Path("bundle").absolute()
        if fmt in ("plain", "markdown"):
            self.make_text(source, bundle)
        else:
            self.convert_source(source, fmt, bundle)
        roots = list(bundle.rglob("otype.tf"))
        if len(roots) != 1:
            raise ValueError("Expected one converted Text-Fabric dataset.")
        root = roots[0].parent
        self.describe_extraction(root)
        self.fix = "Review the Core validation reasons and regenerate the bundle."
        self.validate_corpus(root, fmt)
        self.finalize(source, fmt, bundle, root)

    def forward(self, events):
        """Report Core's build events; a passed archive check is also a diagnostic."""
        for event in events:
            if event.check:
                self.emit(
                    type="diagnostic", severity="info", code="validation_check", message=event.check
                )
            self.emit(type="progress", phase=event.phase, message=event.message[:1200])

    def describe_extraction(self, root):
        """Name every node type and feature the converter wrote (step 2)."""
        from corpus_validate.build import describe_dataset

        self.forward(describe_dataset(root))

    def validate_corpus(self, root, fmt):
        """Load the dataset in Context-Fabric and check each node type and feature (step 3)."""
        from corpus_validate.build import check_dataset

        self.forward(check_dataset(root))
        self.check_features(root, fmt)

    def make_text(self, source, bundle):
        from tf.fabric import Fabric

        with source.open(encoding="utf-8", newline="") as stream:
            lines = list(stream)
        if any("\x00" in line for line in lines):
            raise ValueError("The selected text contains a NUL character.")
        self.update(2, "Writing UTF-8 text in source order, preserving line endings and markup.")
        bundle.mkdir()
        text = dict(enumerate(lines, 1))
        doc = len(lines) + 1
        types = dict.fromkeys(text, "line")
        types[doc] = "document"
        if not Fabric(locations=str(bundle), silent="deep").save(
            nodeFeatures={"otype": types, "text": text, "document": {doc: source.stem}},
            edgeFeatures={"oslots": {doc: set(text)}},
            metaData={
                "otype": {"valueType": "str"},
                "text": {"valueType": "str"},
                "document": {"valueType": "str"},
                "oslots": {"valueType": "str"},
                "otext": {
                    "fmt:text-orig-full": "{text}",
                    "sectionTypes": "document",
                    "sectionFeatures": "document",
                },
            },
        ):
            raise ValueError("Text-Fabric could not write the document.")

    def convert_source(self, source, fmt, bundle):
        env = os.environ.copy()
        if fmt == "epub":
            checker = env.get("CORPORA_EPUB_CHECK_BIN")
            converter = env.get("CORPORA_EPUB_TO_TF_BIN")
            if not checker or not converter:
                self.fix = "Install corpora-epub-check and epub-to-tf and restart the sidecar."
                raise FileNotFoundError("The EPUB converter or checker is missing.")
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

        self.forward(pack_archive(source, fmt, bundle, root, Path("finished.corpus")))

    def check_features(self, root, fmt):
        """Check the Context-Fabric schema of the converted dataset (step 3)."""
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
            self.update(3, "Checking the Context-Fabric schema and TEI feature coverage.")
        else:
            args = [cli, "explore", str(dataset), "--report", "inventory", "-o", str(report)]
            self.update(3, "Checking the Context-Fabric schema and indexing dataset features.")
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
            3,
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


if __name__ == "__main__":
    job = Job()
    try:
        with contextlib.redirect_stdout(sys.stderr):
            job.run(Path(sys.argv[1]))
        job.emit(type="worker_result", outcome="succeeded")
    except Exception as exc:
        if isinstance(exc, ImportError):
            job.fix = "Use a Core validator installation supporting validate_local_archive."
        job.emit(type="diagnostic", severity="error", code="suggested_fix", message=job.fix)
        job.emit(
            type="worker_result", outcome="failed", message=str(exc)[:1600] or type(exc).__name__
        )
        sys.exit(1)
