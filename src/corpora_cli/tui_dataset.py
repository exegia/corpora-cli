"""Present Core's exported EPUB hierarchy, node view, and retained XHTML."""

from __future__ import annotations

import html
import json
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.parsers import expat

from corpora_cli import core_archive

PAGE_SIZE = 48
PREVIEW_LENGTH = 4000


def source_fragments(markup: bytes):
    """Index original markup boundaries by Core's exported source-byte location."""
    parser = expat.ParserCreate()
    start_tag = re.compile(rb"""<(?:[^>'"]|"[^"]*"|'[^']*')*>""")
    stack = []
    ends = {}

    def start(_tag, _attrs):
        begin = parser.CurrentByteIndex
        # Ignore quoted '>' when checking whether this start tag closes itself.
        token = start_tag.match(markup, begin)
        stack.append((begin, token is not None and token[0].endswith(b"/>")))

    def end(_tag):
        begin, self_closing = stack.pop()
        pos = parser.CurrentByteIndex
        # Expat points after a self-closing tag, or at the matching closing tag.
        if not self_closing:
            pos = markup.index(b">", pos) + 1
        ends[begin] = pos

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(markup, True)
    return ends


class ExportedPages:
    def __init__(self, bundle: Path, manifest: dict, archive: Path):
        self.archive = archive
        repaired = manifest["source"]["file"] != manifest["validated_source"]["file"]
        self.source = bundle / "sources" / ("repaired.epub" if repaired else "original.epub")
        self.origin = "Repaired EPUB XHTML" if repaired else "Original EPUB XHTML"
        self.children = defaultdict(list)
        self.labels = {}
        self.locations = {}
        self.reading = {}
        self.excerpts = {}
        self.member = None
        self.markup = b""
        self.ends = {}
        ids = manifest["graph"]["node_ids"]
        for folder, kind in (
            ("documents", "document"),
            ("nonlinear", "nonlinear"),
            ("notes", "note"),
        ):
            for ordinal, name in enumerate(manifest[folder], 1):
                doc = json.loads((bundle / folder / f"{ordinal:04}.json").read_text("utf-8"))
                key = f"{kind}:{name}"
                root = ids[key]
                self.reading[root] = doc["reading_text"]
                self.excerpts[root] = (root, 0, len(doc["reading_text"]))
                self.children[0].append(root)
                self.labels[root] = f"{kind} {doc['member']} #{root}"
                self.locations[root] = (doc["member"], None, kind != "note")
                for element in doc["elements"]:
                    node = ids[f"{key}:{element['key']}"]
                    parent = ids[f"{key}:{element['parent']}"] if element["parent"] else root
                    self.children[parent].append(node)
                    label = element.get("semantic_label")
                    self.labels[node] = " ".join(filter(None, (element["tag"], label, f"#{node}")))
                    self.locations[node] = (doc["member"], element["source_byte"], False)
                    self.excerpts[node] = (root, element["reading_start"], element["reading_end"])

    def web_preview(self, node):
        """Render passive chapter markup keyed by Core's retained source positions."""
        root, _, _ = self.excerpts[node]
        member = self.locations[root][0]
        if not self.locations[root][2]:
            raise ValueError("Select an EPUB chapter to open WebKit.")
        positions = {self.locations[n][1]: n for n, (r, _, _) in self.excerpts.items() if r == root}
        with zipfile.ZipFile(self.source) as archive:
            raw = archive.read(member)
        # Emit only reading markup. Source scripts, URLs, attributes and styles
        # never reach the webview or its native message handler.
        parser = expat.ParserCreate(namespace_separator=" ")
        output = []
        stack = []
        passive = set(
            "p div span h1 h2 h3 h4 h5 h6 em strong b i u sup sub blockquote "
            "section article ol ul li br pre code table tbody tr td th".split()
        )

        def start(name, _attrs):
            tag = name.rsplit(" ", 1)[-1]
            mapped = positions.get(parser.CurrentByteIndex)
            visible = tag == "body" or (stack and stack[-1] is not None)
            if not visible or tag in {"script", "style", "svg", "math", "iframe", "object"}:
                stack.append(None)
                return
            tag = tag if tag in passive else "div" if tag == "body" else "span"
            marker = f' data-tf-node="{int(mapped)}"' if mapped is not None else ""
            output.append(f"<{tag}{marker}>")
            stack.append(tag)

        def end(_name):
            tag = stack.pop()
            if tag and tag != "br":
                output.append(f"</{tag}>")

        def characters(text):
            if stack and stack[-1] is not None:
                output.append(html.escape(text))

        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.CharacterDataHandler = characters
        parser.Parse(raw, True)
        return {"html": "".join(output), "title": member}

    def detail(self, node):
        warning = ""
        try:
            data = core_archive.read(self.archive, "node", node=node)
            features = {"otype": data["otype"], **data["features"]}
        except core_archive.CoreUnavailableError as error:
            features = {}
            warning = str(error)
        root, start, end = self.excerpts[node]
        member, position, whole_page = self.locations[node]
        markup = None
        if self.source.is_file():
            if member != self.member:
                with zipfile.ZipFile(self.source) as archive:
                    raw = archive.read(member)
                self.ends = source_fragments(raw)
                self.member, self.markup = member, raw
            if whole_page:
                markup = self.markup
            elif position in self.ends:
                markup = self.markup[position : self.ends[position]]
        return {
            "id": node,
            "origin": self.origin if markup is not None else "Core node text",
            "html": markup.decode("utf-8", errors="replace")[:PREVIEW_LENGTH] if markup else None,
            "text": self.reading[root][start : min(end, start + PREVIEW_LENGTH)],
            "features": features,
            "featureWarning": warning,
        }

    def page(self, parent, offset):
        children = self.children.get(parent, ())
        end = offset + PAGE_SIZE
        page = {
            "rows": [
                {"id": n, "label": self.labels[n], "branch": bool(self.children.get(n))}
                for n in children[offset:end]
            ],
            "more": end if end < len(children) else None,
        }
        if parent:
            page["detail"] = self.detail(parent)
        return page


def serve(path: Path):
    manifest_path = path / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.is_file() else {}
    if manifest.get("format") != "corpora-epub-to-tf/2":
        print(json.dumps({"rows": [], "more": None, "sectionBrowser": True}), flush=True)
        return
    with core_archive.staged(path) as staged:
        pages = ExportedPages(path, manifest, staged.path)
        for line in sys.stdin:
            request = json.loads(line)
            if request.get("webPreview"):
                try:
                    reply = pages.web_preview(request["node"])
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    expat.ExpatError,
                    zipfile.BadZipFile,
                ) as error:
                    reply = {"error": str(error)}
            else:
                reply = pages.page(request["node"], request.get("offset", 0))
            print(json.dumps(reply), flush=True)
