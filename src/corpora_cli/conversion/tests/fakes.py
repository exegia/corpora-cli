"""Stand-ins for the corpora-core EPUB commands, shared with the sidecar tests.

Each honours a marker in the source bytes to pick its behaviour and appends its
argv to ``FAKE_TOOL_LOG`` when that variable is set.
"""

CHECKER = """
import json, pathlib, signal, sys, time, zipfile
import os
from xml.etree import ElementTree
if os.environ.get("FAKE_TOOL_LOG"):
    with open(os.environ["FAKE_TOOL_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps([pathlib.Path(sys.argv[0]).name, *sys.argv[2:]]) + "\\n")
source_path = pathlib.Path(sys.argv[1])
source = source_path.read_bytes()
if source.startswith(b"slow"):
    time.sleep(30)
if source.startswith(b"ignore"):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    source_path.with_suffix(".ready").write_text("ready")
    time.sleep(30)
if source.startswith(b"stubborn"):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    source_path.with_suffix(".pid").write_text(str(os.getpid()))
    source_path.with_suffix(".ready").write_text("ready")
    time.sleep(30)
invalid = source.startswith(b"invalid")
findings = []
if invalid:
    findings.append({"member": "OEBPS/chapter.xhtml", "report": {"diagnostics": [{
        "code": "EPUB_XML",
        "message": "Malformed XHTML",
        "blocking": True,
        "locations": [{"start": {"line": 3, "column": 2}}],
    }]}})
# Like core: encryption.xml listing only obfuscated fonts is a warning; anything
# else in it is encrypted content and blocks.
if zipfile.is_zipfile(source_path):
    with zipfile.ZipFile(source_path) as archive:
        manifest = archive.read("META-INF/encryption.xml") \\
            if "META-INF/encryption.xml" in archive.namelist() else None
    if manifest is not None:
        xmlenc = "{http://www.w3.org/2001/04/xmlenc#}"
        fonts = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
        entries = [
            (
                data.find(f".//{xmlenc}EncryptionMethod").get("Algorithm"),
                [ref.get("URI") for ref in data.iter(f"{xmlenc}CipherReference")],
            )
            for data in ElementTree.fromstring(manifest).iter(f"{xmlenc}EncryptedData")
        ]
        fonts_only = bool(entries) and all(
            algorithm in fonts and uris
            and all(uri.lower().endswith((".ttf", ".otf", ".woff", ".woff2")) for uri in uris)
            for algorithm, uris in entries
        )
        invalid = invalid or not fonts_only
        findings.append({"member": "META-INF/encryption.xml", "report": {"diagnostics": [{
            "code": "EPUB_FONT_OBFUSCATION",
            "message": "Embedded fonts are obfuscated; conversion does not use them",
            "blocking": False,
            "locations": [],
        } if fonts_only else {
            "code": "EPUB_ENCRYPTED",
            "message": "Encrypted EPUB resources are unsupported",
            "blocking": True,
            "locations": [],
        }]}})
report = {
    "findings": findings,
    "documents": [] if invalid else [{"id": "chapter"}],
}
print(json.dumps(report))
sys.exit(1 if invalid else 0)
"""

CONVERTER = """
import hashlib, json, pathlib, sys
import os
if os.environ.get("FAKE_TOOL_LOG"):
    with open(os.environ["FAKE_TOOL_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps([pathlib.Path(sys.argv[0]).name, *sys.argv[2:]]) + "\\n")
source, output = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
data = source.read_bytes()
if data.startswith(b"fail-convert"):
    sys.exit(1)
output.mkdir()
(output / "tei-to-tf" / "tf").mkdir(parents=True)
(output / "tei-to-tf" / "tf" / "otype.tf").write_text("node\t1\\n", encoding="utf-8")
(output / "sources").mkdir()
(output / "sources" / "original.epub").write_bytes(data)
(output / "manifest.json").write_text(json.dumps({
    "format": "corpora-epub-to-tf/3",
    "source": {
        "sha256": hashlib.sha256(data).hexdigest(),
        "file": "sources/original.epub",
    },
}), encoding="utf-8")
print(json.dumps({"output": str(output)}))
"""
