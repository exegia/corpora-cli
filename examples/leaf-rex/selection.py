"""Bind Core's two QA frames to the same validated XHTML element identities."""

import hashlib
import html
import json
import shutil
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from xml.parsers import expat
from zipfile import ZipFile

XHTML = "http://www.w3.org/1999/xhtml"
ET.register_namespace("", XHTML)
PASSIVE = set(
    """html head title body div span main section article header footer nav aside p h1 h2
h3 h4 h5 h6 em strong b i u s sup sub code pre blockquote ol ul li dl dt dd table caption
colgroup col thead tbody tfoot tr th td figure figcaption img br hr a ruby rt rp small
abbr q cite time mark details summary address audio video source track style link""".split()
)
ATTRS = set("id class style title lang dir alt width height rowspan colspan scope controls".split())
MEDIA = set(
    (
        """.css .png .jpg .jpeg .gif .webp .avif .svg .woff .woff2 .ttf .otf
    .mp3 .mp4 .ogg .webm .vtt"""
    ).split()
)


def checked_bytes(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Export checksum differs: {path.name}")
    return data


def local_url(value):
    parsed = urlsplit(value)
    return not (parsed.scheme or parsed.netloc or value.startswith("/") or "\\" in value)


def passive_xhtml(raw, locations):
    # Walk parsed elements in XML start-event order. Expat reports byte offsets, even for UTF-8.
    offsets = []
    parser = expat.ParserCreate()
    parser.StartElementHandler = lambda tag, attrs: offsets.append(parser.CurrentByteIndex)
    parser.Parse(raw, True)
    root = ET.fromstring(raw)
    for el, offset in zip(root.iter(), offsets, strict=True):
        tag = el.tag.rsplit("}", 1)[-1]
        attrs = dict(el.attrib)
        el.attrib.clear()
        namespace = el.tag.split("}")[0].removeprefix("{")
        if namespace == "http://www.w3.org/2000/svg" and tag in {
            "svg",
            "g",
            "path",
            "circle",
            "ellipse",
            "rect",
            "line",
            "polygon",
            "polyline",
            "text",
            "tspan",
            "title",
            "desc",
            "image",
            "defs",
            "linearGradient",
            "stop",
        }:
            for k, v in attrs.items():
                if k in {
                    "viewBox",
                    "width",
                    "height",
                    "x",
                    "y",
                    "x1",
                    "x2",
                    "y1",
                    "y2",
                    "cx",
                    "cy",
                    "rx",
                    "ry",
                    "r",
                    "d",
                    "points",
                    "transform",
                    "fill",
                    "stroke",
                    "stroke-width",
                    "style",
                    "class",
                    "id",
                    "offset",
                    "stop-color",
                }:
                    el.set(k, v)
                elif k.rsplit("}", 1)[-1] == "href" and local_url(v):
                    el.set(k, v)
        elif namespace == "http://www.w3.org/1998/Math/MathML" and tag.startswith("m"):
            el.attrib.update({k: v for k, v in attrs.items() if k in ATTRS})
        elif el.tag != f"{{{XHTML}}}{tag}" or tag not in PASSIVE:
            el.tag = f"{{{XHTML}}}span"
        else:
            el.attrib.update({k: v for k, v in attrs.items() if k in ATTRS})
            for key in ("src", "poster"):
                if key in attrs and local_url(attrs[key]):
                    el.set(key, attrs[key])
            if tag == "link" and attrs.get("rel", "").lower() == "stylesheet":
                href = attrs.get("href", "")
                if href and local_url(href):
                    el.attrib.update(rel="stylesheet", href=href)
        if offset in locations:
            node, expected = locations[offset]
            if tag != expected:
                raise ValueError(f"Validated source tag mismatch at byte {offset}")
            el.set("data-corpora-node", str(node))
    if set(locations).difference(offsets):
        raise ValueError("A Core source offset is absent from the validated XHTML")
    return ET.tostring(root, encoding="utf-8")


def safe_path(directory, member):
    path = (directory / member).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("EPUB member outside preview directory")
    return path


def qa_identity(bundle, qa):
    # Bind the trusted Core renderer output to the exact export used to build it.
    files = [qa / "index.html", *sorted((qa / "tf-rendered").glob("*.html"))]
    return {
        "export": hashlib.sha256((bundle / "checksums.json").read_bytes()).hexdigest(),
        "pages": {
            str(path.relative_to(qa)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in files
        },
    }


def prepare_selection(bundle, qa, directory):
    receipt = qa / "corpora-export.json"
    if not receipt.is_file() or json.loads(receipt.read_text()) != qa_identity(bundle, qa):
        raise ValueError("QA pages do not match the recorded Core export")

    checks = (bundle / "checksums.json").read_bytes()
    sums = json.loads(checks)
    manifest = json.loads(checked_bytes(bundle / "manifest.json", sums["manifest.json"]))
    export = hashlib.sha256(checks).hexdigest()
    assets = Path(__file__).parent
    version = hashlib.sha256(
        b"".join(
            (assets / name).read_bytes() for name in ("selection.py", "selection.js", "preview.py")
        )
    ).hexdigest()[:12]
    target = directory / f"selection-{version}-{export}"
    validated = manifest["validated_source"]
    archive = safe_path(bundle, validated["file"])
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != validated["sha256"]:
            raise ValueError("Validated EPUB does not match the export")
    if target.is_dir():
        return target
    repaired = validated["file"] != manifest["source"]["file"]
    with TemporaryDirectory(dir=directory) as temp:
        output = Path(temp) / "preview"
        output.mkdir()
        # Only passive local resources are reachable in the preview. Never serve archived scripts.
        for path in qa.rglob("*"):
            if path.is_file() and path.suffix.lower() in MEDIA:
                dest = output / path.relative_to(qa)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        tree = {}
        by_member = defaultdict(dict)
        ids = manifest["graph"]["node_ids"]
        documents = []
        for folder, kind in (("documents", "document"), ("notes", "note")):
            for ordinal, ident in enumerate(manifest[folder], 1):
                name = f"{folder}/{ordinal:04}.json"
                doc = json.loads(checked_bytes(bundle / name, sums[name]))
                key = f"{kind}:{ident}"
                scope = ids[key]
                if kind == "document":
                    documents.append(doc["member"])
                children = defaultdict(list)
                for e in doc["elements"]:
                    node = ids[f"{key}:{e['key']}"]
                    parent = ids[f"{key}:{e['parent']}"] if e["parent"] else scope
                    children[parent].append((e["reading_start"], e["source_byte"], node))
                    tree[node] = {
                        "tag": e["tag"],
                        "byte": e["source_byte"],
                        "member": doc["member"],
                        "children": [],
                    }
                    by_member[doc["member"]][e["source_byte"]] = (node, e["tag"])
                tree[scope] = {"member": doc["member"], "children": []}
                for parent, items in children.items():
                    tree[parent]["children"] = [node for _, _, node in sorted(items)]
        with (
            ZipFile(archive) as validated_zip,
            ZipFile(bundle / "sources/original.epub") as original,
        ):
            for ordinal, member in enumerate(documents, 1):
                for view in ("validated", "source") if repaired else ("source",):
                    dest = safe_path(output / view, member)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    is_original = repaired and view == "source"
                    raw = (original if is_original else validated_zip).read(member)
                    try:
                        result = passive_xhtml(raw, {} if is_original else by_member[member])
                    except (expat.ExpatError, ET.ParseError):
                        if not is_original:
                            raise
                        result = (
                            f'<html xmlns="{XHTML}"><body><pre>'
                            + html.escape(raw.decode("utf8", "replace"))
                            + "</pre></body></html>"
                        ).encode()
                    dest.write_bytes(result)
                tf = f"tf-rendered/{ordinal:04}.html"
                dest = output / tf
                dest.parent.mkdir(exist_ok=True)
                shutil.copyfile(qa / tf, dest)
        page = (qa / "index.html").read_text()
        if page.count('sandbox=""') != 2:
            raise ValueError("Unsupported Core QA iframe layout")
        page = page.replace('sandbox=""', 'sandbox="allow-same-origin allow-scripts"')
        data = json.dumps(
            {"export": export, "tree": tree, "documents": documents, "repaired": repaired},
            ensure_ascii=True,
        ).replace("<", "\\u003c")
        script = Path(__file__).with_name("selection.js").read_text()
        addition = (
            f'<script id="locations" type="application/json">{data}</script>'
            f"<script>{script}</script>"
        )
        (output / "index.html").write_text(page.replace("</html>", addition + "</html>"))
        output.rename(target)
    return target
