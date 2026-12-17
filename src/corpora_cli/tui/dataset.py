"""Present Core's EPUB bundle: its TF hierarchy, node view and TEI markup.

A ``corpora-epub-to-tf/3`` bundle holds ``document.tei.xml`` and the
``tei-to-tf`` dataset built from it. Every TF node's ``source_path`` feature is
the ``lxml`` ``getpath`` of the TEI element it came from, which links the tree,
the node detail and the passive web preview to the same TEI elements.
"""

from __future__ import annotations

import html
import json
import posixpath
import re
import sys
from collections import defaultdict
from pathlib import Path
from xml.parsers import expat

from corpora_cli.validation import core

FORMAT = "corpora-epub-to-tf/3"
PAGE_SIZE = 48
PREVIEW_LENGTH = 4000
LABEL_LENGTH = 60


def tf_value(raw: str) -> str:
    """Undo Text-Fabric's escaping of tabs, newlines and backslashes."""
    return "\\".join(part.replace("\\t", "\t").replace("\\n", "\n") for part in raw.split("\\\\"))


def tf_nodes(spec: str) -> list[int]:
    nodes = []
    for part in spec.split(","):
        low, _, high = part.partition("-")
        first, last = int(low), int(high or low)
        nodes.extend(range(min(first, last), max(first, last) + 1))
    return nodes


def read_tf(path: Path) -> dict[int, str] | dict[int, list[int]]:
    """Read a plain ``.tf`` node feature (node to value) or ``oslots``-like edge."""
    data: dict = {}
    with path.open(encoding="utf-8") as handle:
        kind = handle.readline().strip()
        if kind not in {"@node", "@edge"}:
            raise ValueError(f"{path.name} is not a Text-Fabric node or edge feature")
        for line in handle:
            if not line.rstrip("\n"):
                break
            if line.strip() == "@edgeValues":
                raise ValueError(f"{path.name}: edge values are not supported here")
        implicit = 1
        for line in handle:
            fields = line.rstrip("\n").split("\t")
            if len(fields) == 2:
                nodes, value = tf_nodes(fields[0]), fields[1]
            else:
                nodes, value = [implicit], fields[0]
            implicit = max(nodes) + 1
            for node in nodes:
                data[node] = tf_nodes(value) if kind == "@edge" else tf_value(value)
    return data


class TeiIndex:
    """Elements of a TEI document: byte span, parent and ``lxml`` ``getpath``."""

    def __init__(self, markup: bytes):
        self.markup = markup
        self.starts: list[int] = []
        self.ends: dict[int, int] = {}
        self.parents: list[int] = []
        self.locals: list[str] = []
        keys: list[tuple[str, str | None]] = []
        names: list[str] = []
        parser = expat.ParserCreate(namespace_separator=" ")
        parser.namespace_prefixes = True
        start_tag = re.compile(rb"""<(?:[^>'"]|"[^"]*"|'[^']*')*>""")
        stack: list[tuple[int, int, bool]] = []

        def start(name, _attrs):
            begin = parser.CurrentByteIndex
            # Ignore quoted '>' when checking whether this start tag closes itself.
            token = start_tag.match(markup, begin)
            parts = name.split(" ")
            if len(parts) == 3:
                keys.append((parts[1], parts[2]))
                names.append(f"{parts[2]}:{parts[1]}")
            elif len(parts) == 2:
                keys.append(("*", None))
                names.append("*")
            else:
                keys.append((parts[0], ""))
                names.append(parts[0])
            self.locals.append(parts[1] if len(parts) > 1 else parts[0])
            self.parents.append(stack[-1][0] if stack else -1)
            self.starts.append(begin)
            stack.append(
                (len(self.starts) - 1, begin, token is not None and token[0].endswith(b"/>"))
            )

        def end(_name):
            _index, begin, self_closing = stack.pop()
            pos = parser.CurrentByteIndex
            # Expat points after a self-closing tag, or at the matching closing tag.
            if not self_closing:
                pos = markup.index(b">", pos) + 1
            self.ends[begin] = pos

        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.Parse(markup, True)
        self.paths = self._paths(keys, names)
        self.by_path = {path: index for index, path in enumerate(self.paths)}

    def _paths(self, keys, names) -> list[str]:
        """Follow libxml2's ``xmlGetNodePath``, as `tei-to-tf` records it."""
        groups: dict[int, list[int]] = defaultdict(list)
        for index, parent in enumerate(self.parents):
            groups[parent].append(index)
        paths = [""] * len(self.parents)
        # Parents start before their children, so their paths are ready first.
        for parent in sorted(groups):
            children = groups[parent]
            base = paths[parent] if parent >= 0 else ""
            totals: dict = defaultdict(int)
            for child in children:
                if keys[child] != ("*", None):
                    totals[keys[child]] += 1
            seen: dict = defaultdict(int)
            for position, child in enumerate(children, 1):
                if keys[child] == ("*", None):
                    index, total = position, len(children)
                else:
                    seen[keys[child]] += 1
                    index, total = seen[keys[child]], totals[keys[child]]
                name = names[child]
                paths[child] = f"{base}/{name}[{index}]" if total > 1 else f"{base}/{name}"
        return paths

    def fragment(self, index: int) -> bytes:
        start = self.starts[index]
        return self.markup[start : self.ends[start]]

    def divisions_above(self, index: int) -> int:
        depth, parent = 0, self.parents[index]
        while parent >= 0:
            depth += self.locals[parent] == "div"
            parent = self.parents[parent]
        return depth


HI = {
    "italic": "em",
    "bold": "strong",
    "code": "code",
    "sup": "sup",
    "sub": "sub",
    "small": "small",
    "underline": "u",
    "strikethrough": "s",
    "highlight": "mark",
}
SIMPLE = {
    "p": "p",
    "quote": "blockquote",
    "item": "li",
    "table": "table",
    "row": "tr",
    "cell": "td",
    "lg": "div",
    "l": "div",
    "figure": "figure",
    "titlePage": "header",
}
# Elements with no reading text of their own, or whose content is not shown.
HIDDEN = {
    "pb",
    "milestone",
    "graphic",
    "gap",
    "figDesc",
    "teiHeader",
    "facsimile",
    "script",
    "style",
}
# Words and clauses keep only their text, so a selection names its sentence.
UNWRAPPED = {"w", "cl"}


def render_passive(tei: TeiIndex, index: int, nodes: dict[int, int]) -> str:
    """Render one TEI element as passive HTML with ``data-tf-node`` markers.

    Only fixed tag names, ``data-tf-node`` integers and escaped text are
    written: TEI attributes, URLs, scripts and styles never reach the webview.
    """
    parser = expat.ParserCreate()
    output: list[str] = []
    stack: list[str | None] = []
    position = index

    def start(name, attrs):
        nonlocal position
        record, position = position, position + 1
        local = name.rsplit(":", 1)[-1]
        if (stack and stack[-1] is None) or local in HIDDEN:
            stack.append(None)
            return
        if local == "lb":
            output.append("<br>")
        if local in {"lb", *UNWRAPPED}:
            stack.append("")
            return
        if local == "div":
            tag = "section"
        elif local == "head":
            tag = f"h{min(tei.divisions_above(record) + 1, 6)}"
        elif local == "list":
            tag = "ol" if attrs.get("rend") == "numbered" else "ul"
        elif local == "hi":
            tag = HI.get(attrs.get("rend", ""), "span")
        elif local == "ab":
            tag = "pre" if attrs.get("type") == "code" else "p"
        else:
            tag = SIMPLE.get(local, "span")
        node = nodes.get(record)
        marker = f' data-tf-node="{int(node)}"' if node is not None else ""
        output.append(f"<{tag}{marker}>")
        stack.append(tag)

    def end(_name):
        tag = stack.pop()
        if tag:
            output.append(f"</{tag}>")

    def characters(text):
        if stack and stack[-1] is not None:
            output.append(html.escape(text))

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.Parse(tei.fragment(index), True)
    return "".join(output)


def bundle_file(bundle: Path, relative: str) -> Path:
    normal = posixpath.normpath(relative)
    if relative.startswith("/") or normal == ".." or normal.startswith("../"):
        raise ValueError(f"Unsafe bundle path: {relative}")
    return bundle / normal


def shorten(text: str, length: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


class ExportedPages:
    def __init__(self, bundle: Path, manifest: dict, archive: Path):
        self.archive = archive
        outputs = manifest["outputs"]
        self.tei_name = outputs["tei"]
        tf = bundle_file(bundle, outputs["tf"])
        self.tei = TeiIndex(bundle_file(bundle, self.tei_name).read_bytes())
        self.types: dict[int, str] = read_tf(tf / "otype.tf")  # type: ignore[assignment]
        self.slots: dict[int, list[int]] = read_tf(tf / "oslots.tf")  # type: ignore[assignment]
        self.slot_type = self.types.get(1, "")
        optional = {}
        for name in ("text", "before", "after", "label"):
            path = tf / f"{name}.tf"
            optional[name] = read_tf(path) if path.is_file() else {}
        self.text, self.before, self.after, self.label = (
            optional[name] for name in ("text", "before", "after", "label")
        )
        paths = read_tf(tf / "source_path.tf")
        # Element record -> TF node, and back.
        self.nodes: dict[int, int] = {}
        for node, path in sorted(paths.items()):
            element = self.tei.by_path.get(path)  # type: ignore[arg-type]
            if element is not None:
                self.nodes.setdefault(element, node)
        self.elements = {node: element for element, node in self.nodes.items()}
        self.children: dict[int, list[int]] = defaultdict(list)
        self.parent: dict[int, int] = {}
        owner: list[int] = []
        for element, parent in enumerate(self.tei.parents):
            above = owner[parent] if parent >= 0 else 0
            node = self.nodes.get(element)
            if node is not None:
                self.children[above].append(node)
                self.parent[node] = above
            owner.append(node if node is not None else above)
        # Nodes without a TEI element (generated sections) open from the top.
        for node in sorted(self.types):
            if node not in self.parent and self.types[node] != self.slot_type:
                self.children[0].append(node)
                self.parent[node] = 0
        self.labels: dict[int, str] = {}

    def node_text(self, node: int, limit: int = PREVIEW_LENGTH) -> str:
        slots = [node] if self.types.get(node) == self.slot_type else self.slots.get(node, ())
        parts: list[str] = []
        size = 0
        for slot in slots:
            piece = self.before.get(slot, "") + self.text.get(slot, "") + self.after.get(slot, "")
            parts.append(piece)
            size += len(piece)
            if size >= limit:
                break
        return "".join(parts)[:limit]

    def label_of(self, node: int) -> str:
        if node not in self.labels:
            parts = [self.types.get(node, "node")]
            label = " ".join(str(self.label.get(node, "")).split())
            if label:
                parts.append(label)
            if not label or label.isdigit():
                snippet = shorten(self.node_text(node, LABEL_LENGTH * 2), LABEL_LENGTH)
                if snippet:
                    parts.append(("· " if label else "") + snippet)
            self.labels[node] = " ".join(parts)
        return self.labels[node]

    def web_preview(self, node):
        """Render the top-level division holding ``node`` as passive HTML."""
        top = node
        while self.parent.get(top, 0):
            top = self.parent[top]
        element = self.elements.get(top)
        if element is None:
            raise ValueError("Select a node from the TEI text to open WebKit.")
        return {"html": render_passive(self.tei, element, self.nodes), "title": self.label_of(top)}

    def detail(self, node):
        warning = ""
        try:
            data = core.read(self.archive, "node", node=node)
            features = {"otype": data["otype"], **data["features"]}
        except core.CoreUnavailableError as error:
            features = {}
            warning = str(error)
        element = self.elements.get(node)
        markup = self.tei.fragment(element) if element is not None else None
        return {
            "id": node,
            "origin": f"TEI {self.tei_name}" if markup is not None else "Core node text",
            "html": markup.decode("utf-8", errors="replace")[:PREVIEW_LENGTH] if markup else None,
            "text": self.node_text(node),
            "features": features,
            "featureWarning": warning,
        }

    def page(self, parent, offset):
        children = self.children.get(parent, ())
        end = offset + PAGE_SIZE
        page = {
            "rows": [
                {"id": n, "label": f"{self.label_of(n)} #{n}", "branch": bool(self.children.get(n))}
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
    if manifest.get("format") != FORMAT:
        print(json.dumps({"rows": [], "more": None, "sectionBrowser": True}), flush=True)
        return
    with core.staged(bundle_file(path, manifest["outputs"]["tf"])) as staged:
        pages = ExportedPages(path, manifest, staged.path)
        for line in sys.stdin:
            request = json.loads(line)
            if request.get("webPreview"):
                try:
                    reply = pages.web_preview(request["node"])
                except (OSError, ValueError, KeyError, expat.ExpatError) as error:
                    reply = {"error": str(error)}
            else:
                reply = pages.page(request["node"], request.get("offset", 0))
            print(json.dumps(reply), flush=True)
