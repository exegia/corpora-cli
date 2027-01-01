"""Convert real files with a bundle's sidecar, and read each archive back.

    smoke_runtime.py CORPORA WORK_DIR [--pdf]

Nothing here is a stand-in: Core detects the type, writes and validates the TEI, and
builds the .corpus.
"""

import itertools
import json
import subprocess
import sys
import zipfile
from pathlib import Path

corpora, work = sys.argv[1], Path(sys.argv[2])
numbers = itertools.count(1)
XHTML = "http://www.w3.org/1999/xhtml"


def epub(path):
    chapters = {
        "one": "<h1>Chapter 1</h1><p>It was a quiet morning. The road was empty.</p>",
        "two": "<h1>Chapter 2</h1><p>The evening was louder. Nobody slept.</p>",
    }
    items = "".join(
        f'<item id="{name}" href="{name}.xhtml" media-type="application/xhtml+xml"/>'
        for name in chapters
    )
    spine = "".join(f'<itemref idref="{name}"/>' for name in chapters)
    links = "".join(
        f'<li><a href="{name}.xhtml">Chapter {number}</a></li>'
        for number, name in enumerate(chapters, 1)
    )
    page = (
        f'<html xmlns="{XHTML}" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">'
        "<head><title>Two Days</title></head><body>{}</body></html>"
    )
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        book.writestr(
            "META-INF/container.xml",
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="book.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        book.writestr(
            "book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<dc:identifier id="id">urn:smoke:two-days</dc:identifier>'
            "<dc:title>Two Days</dc:title><dc:language>en</dc:language>"
            '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
            '<manifest><item id="nav" href="nav.xhtml" properties="nav" '
            f'media-type="application/xhtml+xml"/>{items}</manifest>'
            f"<spine>{spine}</spine></package>",
        )
        book.writestr("nav.xhtml", page.format(f'<nav epub:type="toc"><ol>{links}</ol></nav>'))
        for name, body in chapters.items():
            book.writestr(f"{name}.xhtml", page.format(body))


def tei(path):
    path.write_text(
        '<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc>'
        "<titleStmt><title>A Note</title></titleStmt>"
        "<publicationStmt><p>Unpublished</p></publicationStmt>"
        "<sourceDesc><p>Written for this check</p></sourceDesc></fileDesc></teiHeader>"
        "<text><body><div><head>Weather</head><p>Rain fell. The roof held.</p></div>"
        "</body></text></TEI>",
        encoding="utf-8",
    )


def pdf(path):
    lines = ["A Short Report", "The bridge opened in June.", "Traffic doubled within a year."]
    text = "BT /F1 24 Tf 72 700 Td 40 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    data, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n".encode()
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    data += (
        f"xref\n0 {size}\n0000000000 65535 f \n{table}trailer\n<< /Size {size} /Root 1 0 R >>\n"
        f"startxref\n{len(data)}\n%%EOF\n"
    ).encode()
    path.write_bytes(data)


sidecar = subprocess.Popen(
    [corpora, "sidecar", "--protocol", "1"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    text=True,
)


def send(message):
    sidecar.stdin.write(json.dumps({"protocol": 1, **message}) + "\n")
    sidecar.stdin.flush()


def receive():
    line = sidecar.stdout.readline()
    if not line:
        sys.exit("smoke: the sidecar closed early")
    return json.loads(line)


def run(operation, source, output=None, **options):
    """Run one job to its terminal event; return that, and the phases and pages it reported."""
    request = {
        "type": "start",
        "request_id": f"job-{next(numbers)}",
        "operation": operation,
        "input": {"path": str(source)},
        "options": options,
    }
    if output is not None:
        request["output"] = {"path": str(output)}
    send(request)
    phases, pages, problems = set(), [], []
    while (event := receive())["type"] != "finished":
        if event["type"] == "error":
            sys.exit(f"smoke: {operation} refused {source.name}: {event}")
        if event["type"] == "progress":
            phases.add(event["phase"])
            if event["message"].startswith("Reading page "):
                pages.append(event["message"])
        elif event.get("severity") == "error":
            problems.append(event)
    if event["outcome"] != "succeeded" or problems:
        sys.exit(f"smoke: {operation} failed on {source.name}: {event} {problems}")
    return event, phases, pages


def finish(operation, source, output, **options):
    """Run one job that is expected to fail; return its terminal event."""
    send(
        {
            "type": "start",
            "request_id": f"job-{next(numbers)}",
            "operation": operation,
            "input": {"path": str(source)},
            "output": {"path": str(output)},
            "options": options,
        }
    )
    while (event := receive())["type"] != "finished":
        if event["type"] == "error":
            sys.exit(f"smoke: {operation} did not start: {event}")
    return event


def read(archive):
    send(
        {
            "type": "query",
            "request_id": f"query-{next(numbers)}",
            "corpus": {"path": str(archive)},
            "query": {"op": "overview"},
        }
    )
    answer = receive()
    if answer.get("type") != "query_result" or not answer["result"]["types"]:
        sys.exit(f"smoke: query failed on {archive.name}: {answer}")
    return answer["result"]["nodes"]


sources = [work / "notes.md", work / "book.epub", work / "letter.xml"]
epub(sources[1])
tei(sources[2])
if "--pdf" in sys.argv[3:]:
    sources.append(work / "report.pdf")
    pdf(sources[3])

assert receive()["type"] == "ready"
for source in sources:
    detected, _, pages = run("detect", source)
    kind = detected["detection"]["document_type"]
    if pages != (["Reading page 1 of 1."] if source.suffix == ".pdf" else []):
        sys.exit(f"smoke: detect reported these pages of {source.name}: {pages}")
    direct = work / f"{source.stem}-direct.corpus"
    _, phases, pages = run("source_to_corpus", source, direct)
    if pages:
        sys.exit(f"smoke: {source.name} was read again after detect")
    missing = {"validating", "converting", "validating_corpus", "finalizing"} - phases
    if missing:
        sys.exit(f"smoke: phases never reported for {source.name}: {sorted(missing)}")
    folder, reviewed = work / f"{source.stem}-tei", work / f"{source.stem}-reviewed.corpus"
    run("source_to_tei", source, folder, document_type=kind)
    text = folder / "text.xml"
    validated = json.loads((folder / "report.json").read_text())["tei_sha256"]
    run("tei_to_corpus", text, reviewed, expected_tei_sha256=validated)
    nodes = read(direct), read(reviewed)
    if nodes[0] != nodes[1]:
        sys.exit(f"smoke: the two routes differ on {source.name}: {nodes} nodes")
    print(f"smoke: {source.name} is a {kind}; both routes give {nodes[0]} nodes")

# An edited chapter is not the text that was validated, and `corpora edit build` takes it.
folder = work / "book-tei"
chapter = next(
    path
    for path in [folder / "text.xml", *folder.glob("parts/*.xml")]
    if "quiet" in path.read_text(encoding="utf-8")
)
chapter.write_text(chapter.read_text(encoding="utf-8").replace("quiet", "windy"), encoding="utf-8")
event = finish(
    "tei_to_corpus",
    folder / "text.xml",
    work / "stale.corpus",
    expected_tei_sha256=json.loads((folder / "report.json").read_text())["tei_sha256"],
)
if event["outcome"] != "failed" or event["error"]["code"] != "tei_not_validated":
    sys.exit(f"smoke: a changed TEI was not refused: {event}")
edited = work / "book-edited.corpus"
subprocess.run([corpora, "edit", "build", str(folder), "-o", str(edited)], check=True)
if not read(edited):
    sys.exit("smoke: the edited book has no nodes")
print(f"smoke: {chapter.relative_to(folder)} was edited and the book built again")

# Core builds from valid TEI only.
invalid = work / "invalid.xml"
invalid.write_text((work / "letter.xml").read_text().replace("<p>Rain", "<bogus/><p>Rain"))
event = finish("source_to_corpus", invalid, work / "invalid.corpus")
if event["outcome"] != "failed" or event["error"]["code"] != "tei_not_valid":
    sys.exit(f"smoke: invalid TEI was not refused: {event}")
print("smoke: invalid TEI is refused")
sidecar.stdin.close()
sidecar.wait(timeout=30)
