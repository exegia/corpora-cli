"""Build one local archive under the sidecar-owned staging directory."""

import contextlib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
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


class Job:
    def __init__(self):
        self.fix = "Select a readable source file and retry."

    def emit(self, **event):
        print(json.dumps(event), file=sys.__stdout__, flush=True)

    def update(self, step, line):
        phase = ["validating", "validating", "converting", "finalizing"][step]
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
        self.fix = "Review the Core validation reasons and regenerate the bundle."
        self.update(3, "Compiling the Context-Fabric cache.")
        self.package(source, fmt, bundle)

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

    def package(self, source, fmt, bundle):
        from cfabric import Fabric
        from corpus_validate import validate_local_archive

        roots = list(bundle.rglob("otype.tf"))
        if len(roots) != 1:
            raise ValueError("Expected one converted Text-Fabric dataset.")
        root = roots[0].parent
        if not Fabric(locations=str(root), silent="deep").loadAll(silent="deep"):
            raise ValueError("Context-Fabric could not compile the converted dataset.")
        caches = list((root / ".cfr").rglob("*.cfr"))
        if len(caches) != 1:
            raise ValueError("Expected one compiled Context-Fabric cache.")
        files = [
            (path, "corpora/" + path.relative_to(root).as_posix())
            for path in [*root.glob("*.tf"), *caches]
        ]
        files.append((source, "source/" + source.name))
        # Retain the converter's provenance, source maps and quality reports outside the TF root.
        for path in bundle.rglob("*"):
            if (
                not path.is_file()
                or path.suffix == ".tf"
                or any(part.startswith(".") for part in path.relative_to(bundle).parts)
            ):
                continue
            member = (
                "corpora/" + path.relative_to(root).as_posix()
                if path.is_relative_to(root)
                else "conversion/" + path.relative_to(bundle).as_posix()
            )
            files.append((path, member))
        with source.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        archive = Path("finished.corpus")
        self.update(3, f"Packing {len(files):,} files into the archive.")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
            for count, (path, member) in enumerate(files, 1):
                out.write(path, member)
                if count % max(1, len(files) // 10) == 0 or count == len(files):
                    self.update(3, f"Packed {count:,} of {len(files):,} files.")
            out.writestr(
                "manifest.yml",
                json.dumps(
                    {
                        "format": "corpus",
                        "name": source.stem,
                        "source_format": fmt,
                        "source_sha256": digest,
                        "version": "1.0",
                    }
                ),
            )
            out.writestr("toc.yml", json.dumps({"documents": [{"name": source.stem}]}))
        self.update(3, "Reopening the finished archive in Text-Fabric and Context-Fabric.")
        verdict = validate_local_archive(archive)
        checks = verdict.get("checks", {})
        required = (
            "text_fabric_load",
            "context_fabric_load",
            "cfm_mmap_reload",
            "stats_match",
            "samples_match",
            "shipped_cfm_load",
            "shipped_cfm_match",
        )
        if verdict.get("valid") is not True or any(checks.get(key) is not True for key in required):
            raise ValueError(
                "; ".join(verdict.get("reasons", [])) or "The archive failed Core validation."
            )
        for key in required:
            self.emit(type="diagnostic", severity="info", code="validation_check", message=key)
        self.update(
            3, "Both loaders opened the archive. The shipped cache matches a fresh compilation."
        )
        self.check_features(archive, fmt)

    def check_features(self, archive, fmt):
        self.fix = (
            "Check the reported feature and regenerate the dataset with the source converter."
        )
        self.update(3, "Reading the finished archive’s features for schema validation.")
        dataset = Path("archive-features").absolute()
        dataset.mkdir()
        with zipfile.ZipFile(archive) as packed:
            for info in packed.infolist():
                member = Path(info.filename)
                if member.parent == Path("corpora") and member.suffix == ".tf":
                    with packed.open(info) as reader, (dataset / member.name).open("xb") as writer:
                        shutil.copyfileobj(reader, writer)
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
