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
# `source_to_tei` publishes this folder: Core's TEI folder (text.xml, report.json,
# detection.json), the input of Core's `build` and of `tei_to_corpus`.
TEI_FOLDER = "tei-output"
TEI_NS = "http://www.tei-c.org/ns/1.0"


class RefusedError(ValueError):
    """A request the worker declines, with a code the client can act on."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _describe(detection):
    kind = detection.get("document_type")
    confidence = detection.get("confidence")
    if detection.get("confirmed_by_user"):
        return f"Using the chosen type `{kind}`."
    if detection.get("auto_selected") and confidence is not None:
        return f"Detected `{kind}` (confidence {confidence:.2f})."
    if confidence is not None:
        return f"No type is clear (confidence {confidence:.2f}); proposing `{kind}`."
    return f"Proposing `{kind}`."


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
        """`source_to_corpus`: one source straight to a verified archive."""
        source, fmt = self.receive(original)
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

    def receive(self, original):
        """Copy the source into the staging directory and check its format (steps 0 and 1)."""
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
        return source, fmt

    def run_tei(self, original):
        """`source_to_tei`: write Core's TEI folder for the reader to review.

        Plain text and Markdown go through Core's `to_tei`. A PDF or EPUB goes
        through its converter, which keeps its TEI as `document.tei.xml`; a TEI
        source is its own TEI. Either way the folder holds `text.xml` (segmented),
        `report.json` and `detection.json`, the layout Core's `build` reads.
        """
        source, fmt = self.receive(original)
        folder = Path(TEI_FOLDER).absolute()
        if fmt in ("plain", "markdown"):
            self.text_to_tei(source, fmt, folder)
        else:
            self.wrap_tei(source, fmt, folder)
        summary = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        detection = json.loads((folder / "detection.json").read_text(encoding="utf-8"))
        self.emit(
            type="diagnostic",
            severity="info",
            code="tei_ready",
            message=json.dumps(
                {
                    "title": summary.get("title"),
                    "document_type": summary.get("document_type"),
                    "tei_sha256": summary.get("tei_sha256"),
                    "source_format": fmt,
                    "findings": len(summary.get("findings") or []),
                    "detection": {
                        key: detection.get(key)
                        for key in ("document_type", "confidence", "auto_selected", "basis")
                    }
                    | {"candidates": (detection.get("candidates") or [])[:4]},
                }
            ),
        )
        self.update(4, "Wrote the TEI folder for review.")

    def text_to_tei(self, source, fmt, folder):
        from corpus_validate.convert import to_tei

        with source.open(encoding="utf-8", newline="") as stream:
            if any("\x00" in line for line in stream):
                raise ValueError("The selected text contains a NUL character.")
        result = to_tei(
            source, Path("tei-workspace").absolute(), source_format=fmt, progress=self.report
        )
        detection = result["detection"]
        self.emit(
            type="diagnostic",
            severity="info",
            code="document_type",
            message=_describe(detection),
        )
        self.update(3, "Checking the TEI.")
        for finding in result["report"].get("findings") or []:
            self.emit_finding(finding)
        os.rename(result["tei_folder"], folder)

    def wrap_tei(self, source, fmt, folder):
        """The TEI of a PDF, an EPUB or a TEI source, as Core's TEI folder."""
        findings = []
        kind = None
        if fmt == "tei":
            text = source.read_bytes()
        else:
            bundle = Path("bundle").absolute()
            self.convert_source(source, fmt, bundle, findings=findings)
            tei = bundle / "document.tei.xml"
            if not tei.is_file():
                raise ValueError(f"The {fmt.upper()} converter kept no TEI.")
            text = tei.read_bytes()
            manifests = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in bundle.rglob("manifest.json")
            ]
            kinds = [
                m["document_type"]
                for m in manifests
                if isinstance(m, dict) and isinstance(m.get("document_type"), dict)
            ]
            kind = kinds[0].get("id") if kinds else None
        self.fix = "Correct the reported XML and use the TEI P5 namespace on TEI or teiCorpus."
        root = ElementTree.fromstring(text)
        if root.tag not in (f"{{{TEI_NS}}}TEI", f"{{{TEI_NS}}}teiCorpus"):
            raise ValueError("The document element must be TEI or teiCorpus in the TEI namespace.")
        if root.find(f".//{{{TEI_NS}}}w") is None:
            from corpus_validate.convert import default_segmenter

            self.update(2, "Adding words, sentences and clauses with corpora-segment.")
            text = default_segmenter()(text)
        self.update(3, "Checking the TEI.")
        documents = self.check_tei(text)
        basis = f"{fmt}_converter" if kind else "tei_header"
        if kind is None:
            kind, declared = self.declared_type(documents)
            basis = "tei_header" if declared else "core_default"
        title = root.findtext(f"{{{TEI_NS}}}teiHeader//{{{TEI_NS}}}titleStmt/{{{TEI_NS}}}title")
        data = source.read_bytes()
        summary = {
            "source": {
                "name": source.name,
                "format": fmt,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            },
            "title": " ".join(title.split()) if title and title.strip() else None,
            "language": root.get("{http://www.w3.org/XML/1998/namespace}lang"),
            "tei_sha256": hashlib.sha256(text).hexdigest(),
            "document_type": kind,
            "divisions": [],
            "findings": findings,
        }
        detection = {
            "document_type": kind,
            "confidence": None,
            "auto_selected": True,
            "confirmed_by_user": False,
            "candidates": [],
            "basis": basis,
        }
        messages = {
            "tei_header": f"The TEI header declares `{kind}`.",
            "core_default": f"The TEI declares no document type; using `{kind}`.",
        }
        self.emit(
            type="diagnostic",
            severity="info",
            code="document_type",
            message=messages.get(basis, f"The {fmt.upper()} converter chose `{kind}`.")
            if kind
            else "No document type is declared; the build will choose one.",
        )
        work = Path("tei-folder.partial").absolute()
        work.mkdir()
        (work / "text.xml").write_bytes(text)
        (work / "report.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        (work / "detection.json").write_text(json.dumps(detection, indent=1), encoding="utf-8")
        os.rename(work, folder)

    def check_tei(self, text):
        """Parse the TEI as the build will, so a TEI the build rejects fails here."""
        from tei_to_tf import Policy
        from tei_to_tf.model import ConversionError, Source
        from tei_to_tf.parse import parse

        try:
            documents, details = parse(Source("text.xml", "text.xml", text), Policy())
        except ConversionError as error:
            raise ValueError(f"The TEI cannot be converted: {error}") from error
        if not any(document.text.strip() for document in documents):
            raise ValueError("The TEI has no reading text; headers alone are not corpus text.")
        self.update(3, f"The TEI parses as {details.get('classification', 'tei')}.")
        return documents

    @staticmethod
    def declared_type(documents):
        """The type the build will use, and whether the TEI declares it."""
        declared = any(
            document.metadata.get("document_type")
            for document in documents
            if document.text.strip()
        )
        try:
            from tei_to_tf import Policy
            from tei_to_tf.convert import resolve_type

            return resolve_type(documents, Policy()).id, declared
        except Exception:  # noqa: BLE001 - the build resolves the type again and reports it
            return None, declared

    def emit_finding(self, finding, stage="tei"):
        """One converter or builder finding as a diagnostic the app can group."""
        if not isinstance(finding, dict):
            finding = {"message": str(finding)}
        event = {
            "type": "diagnostic",
            "severity": finding.get("severity")
            if finding.get("severity") in ("info", "warning", "error")
            else "warning",
            "code": str(finding.get("code") or "finding")[:120],
            "message": str(finding.get("message") or finding.get("detail") or "")[:1200],
            "stage": str(finding.get("stage") or stage)[:60],
        }
        if isinstance(finding.get("page"), int):
            event["page"] = finding["page"]
        if finding.get("suggestion"):
            event["suggestion"] = str(finding["suggestion"])[:1200]
        self.emit(**event)

    def run_build(self, text_path, expected_sha256):
        """`tei_to_corpus`: Core's `build` on a reviewed TEI folder, only for the TEI
        the reader validated."""
        folder = Path(text_path).parent
        if Path(text_path).name != "text.xml":
            raise ValueError("Choose the text.xml of a TEI folder.")
        self.update(0, f"Received the TEI folder {folder.name}.")
        staged = Path("tei").absolute()
        staged.mkdir()
        for name in ("text.xml", "report.json", "detection.json"):
            if (folder / name).is_file():
                shutil.copyfile(folder / name, staged / name)
        self.update(1, "Checking that this TEI is the one you validated.")
        actual = sha256(staged / "text.xml")
        if actual != expected_sha256:
            self.fix = "Review the TEI again and validate it before building the corpus."
            raise RefusedError(
                "tei_not_validated",
                "The TEI changed after it was validated; validate this version first.",
            )
        from corpus_validate.convert import build

        self.fix = "Review the Core validation reasons and correct the TEI."
        build(staged, ARCHIVE.absolute(), progress=self.report)
        features = Path("archive-dataset").absolute()
        features.mkdir()
        with zipfile.ZipFile(ARCHIVE) as archive:
            for name in archive.namelist():
                if Path(name).parent == Path("corpora") and name.endswith(".tf"):
                    (features / Path(name).name).write_bytes(archive.read(name))
        self.check_features(features, "tei", step=4)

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

    def convert_source(self, source, fmt, bundle, findings=None):
        """Run the Core converter for an EPUB, PDF or TEI source into `bundle` (step 2).

        With `findings`, a PDF's legibility gate and every report issue are also
        reported as diagnostics and collected there, whether or not the gate passed.
        """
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
        report = bundle / "conversion-report.json"
        if findings is not None and fmt == "pdf" and report.is_file():
            self.forward_pdf_report(json.loads(report.read_text()), findings)
        if code:
            if fmt == "pdf" and report.is_file():
                data = json.loads(report.read_text())
                hints = data.get("gate", {}).get("diagnosis", [])
                if findings is not None and data.get("status") == "gated":
                    # Each weak page already carries its own suggestion.
                    self.fix = (
                        "Provide a better-quality PDF: a clean scan at 300 dpi or more, or a PDF "
                        "with a text layer. The issues list the pages that failed."
                    )
                    raise RefusedError(
                        "legibility_gate",
                        f"The PDF is not legible enough to convert: {data['gate']['score']:.2%}, "
                        f"below the {data['gate']['min_score']:.0%} legibility gate. No TEI was "
                        "written; provide a better-quality PDF.",
                    )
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

    def forward_pdf_report(self, data, findings):
        """The PDF legibility gate, its weak pages and its issues, as diagnostics."""
        gate = data.get("gate") or {}
        score, bar = gate.get("score"), gate.get("min_score")
        if isinstance(score, (int, float)) and isinstance(bar, (int, float)):
            passed = bool(gate.get("passed"))
            self.emit(
                type="diagnostic",
                severity="info" if passed else "error",
                code="legibility_gate",
                message=f"Legibility {score:.2%}: {'passed' if passed else 'below'} the "
                f"{bar:.0%} gate over {data.get('pages', 0):,} pages.",
                stage="legibility",
                **(
                    {}
                    if passed
                    else {"suggestion": "Provide a better-quality PDF, or fix the pages below."}
                ),
            )
            hints = {}
            for hint in gate.get("diagnosis") or []:
                words = str(hint).split()
                if len(words) > 1 and words[0] == "Page" and words[1].rstrip(":").isdigit():
                    hints[int(words[1].rstrip(":"))] = str(hint)
            for page in gate.get("pages") or []:
                number, value = page.get("page"), page.get("score")
                if not isinstance(number, int) or not isinstance(value, (int, float)):
                    continue
                if value > bar:
                    continue
                finding = {
                    "code": "page_legibility",
                    "severity": "warning",
                    "stage": "legibility",
                    "page": number,
                    "message": f"Page {number}: {value:.0%} from "
                    f"{str(page.get('method', 'text')).replace('_', ' ')}.",
                    "suggestion": hints.get(number)
                    or "Compare the page image with its text; rescan it if it is unclear.",
                }
                findings.append(finding)
                self.emit_finding(finding)
        for issue in data.get("issues") or []:
            finding = {
                key: issue.get(key)
                for key in ("code", "severity", "stage", "page", "message", "suggestion")
            }
            findings.append(finding)
            self.emit_finding(finding, stage="extraction")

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
        # archive_worker.py SOURCE [corpus | tei | build EXPECTED_TEI_SHA256]
        mode = sys.argv[2] if len(sys.argv) > 2 else "corpus"
        with contextlib.redirect_stdout(sys.stderr):
            if mode == "tei":
                job.run_tei(Path(sys.argv[1]))
            elif mode == "build":
                job.run_build(Path(sys.argv[1]), sys.argv[3])
            else:
                job.run(Path(sys.argv[1]))
        job.emit(type="worker_result", outcome="succeeded")
    except Exception as exc:
        if isinstance(exc, ImportError):
            job.fix = "Use a Core installation that provides corpus_validate.convert."
        job.emit(type="diagnostic", severity="error", code="suggested_fix", message=job.fix)
        result = {"message": str(exc)[:1600] or type(exc).__name__}
        if isinstance(exc, RefusedError):
            result["code"] = exc.code
        job.emit(type="worker_result", outcome="failed", **result)
        sys.exit(1)
