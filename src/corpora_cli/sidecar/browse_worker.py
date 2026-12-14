"""Answer questions about one `.corpus` archive at a time, under Core's Python.

The sidecar starts this once and keeps it running. Each stdin line is a request,
`{"corpus": "/abs/book.corpus", "query": {"op": ...}}`; each stdout line is the answer,
`{"result": {...}}` or `{"error": {"code": ..., "message": ...}}`. The last archive stays
loaded, so moving between its sections, nodes and features answers at once.
"""

import contextlib
import hashlib
import json
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

LIST_LIMIT = 200
TEXT_SLOTS = 20_000
TEXT_CHARS = 200_000
VALUE_CHARS = 2_000
PREVIEW_CHARS = 80
KEEP_EXTRACTED = 3


class QueryError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def extract(archive, cache):
    """Unpack the archive's dataset once per archive version; reuse it afterwards."""
    info = archive.stat()
    key = f"{archive}\0{info.st_size}\0{info.st_mtime_ns}".encode()
    target = cache / hashlib.sha256(key).hexdigest()[:24]
    if (target / ".complete").is_file():
        target.touch()
        return target
    cache.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".extract-", dir=cache))
    try:
        with zipfile.ZipFile(archive) as packed:
            for member in packed.infolist():
                name = PurePosixPath(member.filename)
                if member.is_dir() or (
                    name.parts[:1] != ("corpora",) and str(name) != "manifest.yml"
                ):
                    continue
                if (
                    name.is_absolute()
                    or ".." in name.parts
                    or stat.S_ISLNK(member.external_attr >> 16)
                ):
                    raise QueryError("invalid_archive", f"Unsafe archive member: {member.filename}")
                path = stage.joinpath(*name.parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                with packed.open(member) as reader, path.open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
        if not (stage / "corpora" / "otype.tf").is_file():
            raise QueryError("invalid_archive", "The archive holds no Text-Fabric dataset.")
        (stage / ".complete").touch()
        shutil.rmtree(target, ignore_errors=True)
        stage.rename(target)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    older = sorted(
        (path for path in cache.iterdir() if path.is_dir() and not path.name.startswith(".")),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for path in older[KEEP_EXTRACTED:]:
        shutil.rmtree(path, ignore_errors=True)
    return target


def plain(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    return text if len(text) <= VALUE_CHARS else text[:VALUE_CHARS] + "…"


def page(query):
    offset = query.get("offset", 0)
    limit = query.get("limit", LIST_LIMIT)
    if (
        type(offset) is not int
        or type(limit) is not int
        or offset < 0
        or not 0 < limit <= LIST_LIMIT
    ):
        raise QueryError("invalid_query", f"offset must be ≥ 0 and limit 1 to {LIST_LIMIT}.")
    return offset, limit


class Corpus:
    def __init__(self, archive, cache):
        from cfabric import Fabric

        root = extract(archive, cache)
        manifest = root / "manifest.yml"
        self.manifest = json.loads(manifest.read_text()) if manifest.is_file() else {}
        with contextlib.redirect_stdout(sys.stderr):
            api = Fabric(locations=str(root / "corpora"), silent="deep").loadAll(silent="deep")
        if not api:
            raise QueryError("load_failed", "Context-Fabric could not load the archive.")
        self.api = api
        self.slot = api.F.otype.slotType
        self.sections = list(api.T.sectionTypes or [])
        types = [kind for kind in api.F.otype.all if kind != self.slot]
        # Without sections, the largest structure (first in Text-Fabric order) leads.
        self.levels = self.sections or types[:1] or [self.slot]

    def check_node(self, value):
        top = self.api.F.otype.maxNode
        if type(value) is not int or not 1 <= value <= top:
            raise QueryError("invalid_query", f"Node must be an integer from 1 to {top}.")
        return value

    def slots(self, node):
        return (node,) if self.api.F.otype.v(node) == self.slot else self.api.E.oslots.s(node)

    def preview(self, node):
        text = " ".join(self.api.T.text(list(self.slots(node)[: PREVIEW_CHARS * 2])).split())
        return text[:PREVIEW_CHARS] + ("…" if len(text) > PREVIEW_CHARS else "")

    def label(self, node):
        kind = self.api.F.otype.v(node)
        if kind in self.sections:
            heading = self.api.T.sectionFromNode(node)
            if heading:
                return str(heading[-1])
        return f"{kind} {node}"

    def item(self, node):
        return {
            "node": node,
            "type": self.api.F.otype.v(node),
            "label": self.label(node),
            "preview": self.preview(node),
        }

    def items(self, nodes, query):
        offset, limit = page(query)
        return {
            "items": [self.item(node) for node in nodes[offset : offset + limit]],
            "total": len(nodes),
            "offset": offset,
        }

    def overview(self, _query):
        api = self.api
        otype = api.F.otype
        types = [
            {
                "name": kind,
                "count": len(otype.s(kind)),
                "slot": kind == self.slot,
                "section": kind in self.sections,
            }
            for kind in otype.all
        ]
        features = []
        for name in api.Fall():
            if name == "otype":
                continue
            feature = api.Fs(name)
            meta = feature.meta or {}
            features.append(
                {
                    "name": name,
                    "kind": "node",
                    "value_type": meta.get("valueType", "str"),
                    "description": plain(meta.get("description", "")),
                    "count": sum(1 for _ in feature.items()),
                }
            )
        for name in api.Eall():
            if name == "oslots":
                continue
            edge = api.Es(name)
            meta = edge.meta or {}
            features.append(
                {
                    "name": name,
                    "kind": "edge",
                    "value_type": meta.get("valueType", "") if edge.doValues else "",
                    "description": plain(meta.get("description", "")),
                    "count": sum(1 for _ in edge.items()),
                }
            )
        return {
            "name": self.manifest.get("name", ""),
            "source_format": self.manifest.get("source_format", ""),
            "slot_type": self.slot,
            "slots": otype.maxSlot,
            "nodes": otype.maxNode,
            "types": types,
            "levels": self.levels,
            "sections": self.sections,
            "formats": dict(api.T.formats),
            "features": features,
        }

    def children(self, query):
        """The next level down: top sections without a parent, then each level's parts."""
        otype = self.api.F.otype
        parent = query.get("parent")
        if parent is None:
            return self.items(otype.s(self.levels[0]), query)
        parent = self.check_node(parent)
        kind = otype.v(parent)
        if kind not in self.levels or kind == self.levels[-1]:
            return {"items": [], "total": 0, "offset": 0}
        below = self.levels[self.levels.index(kind) + 1]
        return self.items(self.api.L.d(parent, otype=below), query)

    def text(self, query):
        """A page of a node's text: from slot `offset`, and `char` characters into it.

        A page holds at most TEXT_SLOTS slots and TEXT_CHARS characters. When one slot
        alone is longer (a long line), `next_char` continues inside it.
        """
        node = self.check_node(query.get("node"))
        offset = query.get("offset", 0)
        char = query.get("char", 0)
        if type(offset) is not int or offset < 0 or type(char) is not int or char < 0:
            raise QueryError("invalid_query", "offset and char must be integers ≥ 0.")
        slots = self.slots(node)
        chunk = list(slots[offset : offset + TEXT_SLOTS])
        text = self.api.T.text(chunk) if chunk else ""
        while len(chunk) > 1 and len(text) - char > TEXT_CHARS:
            chunk = chunk[: len(chunk) // 2]
            text = self.api.T.text(chunk)
        text = text[char:]
        if len(text) > TEXT_CHARS:
            following, following_char = offset, char + TEXT_CHARS
        else:
            end = offset + len(chunk)
            following, following_char = (end if end < len(slots) else None), 0
        return {
            "node": node,
            "text": text[:TEXT_CHARS],
            "offset": offset,
            "char": char,
            "next": following,
            "next_char": following_char,
            "slots": len(slots),
        }

    def node(self, query):
        api = self.api
        node = self.check_node(query.get("node"))
        kind = api.F.otype.v(node)
        slots = self.slots(node)
        features = []
        for name in api.Fall():
            if name == "otype":
                continue
            value = api.Fs(name).v(node)
            if value is not None:
                features.append({"name": name, "value": plain(value)})
        edges = []
        for name in api.Eall():
            if name == "oslots":
                continue
            edge = api.Es(name)
            for direction, found in (("from", edge.f(node)), ("to", edge.t(node))):
                if not found:
                    continue
                targets = [target[0] if isinstance(target, tuple) else target for target in found]
                edges.append(
                    {
                        "name": name,
                        "direction": direction,
                        "total": len(targets),
                        "items": [self.item(target) for target in targets[:50]],
                    }
                )
        inside = []
        if kind != self.slot:
            for other in api.F.otype.all:
                if other != self.slot:
                    inside.extend(api.L.d(node, otype=other))
            # Text order: earlier start first, and an embedding node before what it holds.
            inside.sort(key=lambda n: (self.slots(n)[0], -self.slots(n)[-1]))
            # A node built straight from slots (lines, words) lists those slots instead.
            inside = inside or list(slots)
        return {
            **self.item(node),
            "section": [self.item(n) for n in api.L.u(node) if api.F.otype.v(n) in self.levels],
            "first_slot": slots[0] if slots else None,
            "last_slot": slots[-1] if slots else None,
            "slot_count": len(slots),
            "features": features,
            "edges": edges,
            "inside": {
                "items": [self.item(n) for n in inside[:LIST_LIMIT]],
                "total": len(inside),
            },
        }

    def nodes(self, query):
        """Nodes of a type, or nodes where a feature has a value."""
        api = self.api
        name = query.get("feature")
        if name is not None:
            if name not in api.Fall() or name == "otype":
                raise QueryError("invalid_query", f"No node feature named {name!r}.")
            value = query.get("value")
            feature = api.Fs(name)
            found = [n for n, v in feature.items() if v == value or str(v) == str(value)]
            return self.items(found, query)
        kind = query.get("type")
        if kind not in api.F.otype.all:
            raise QueryError("invalid_query", f"No node type named {kind!r}.")
        return self.items(api.F.otype.s(kind), query)

    def feature(self, query):
        api = self.api
        name = query.get("name")
        if name in api.Fall() and name != "otype":
            feature, kind = api.Fs(name), "node"
            values = feature.freqList()
            count = sum(1 for _ in feature.items())
        elif name in api.Eall() and name != "oslots":
            feature, kind = api.Es(name), "edge"
            values = feature.freqList() if feature.doValues else ()
            count = sum(1 for _ in feature.items())
        else:
            raise QueryError("invalid_query", f"No feature named {name!r}.")
        meta = {key: plain(value) for key, value in (feature.meta or {}).items()}
        return {
            "name": name,
            "kind": kind,
            "meta": meta,
            "count": count,
            "distinct": len(values),
            "values": [{"value": plain(value), "count": n} for value, n in values[:LIST_LIMIT]],
        }


OPERATIONS = {
    "overview": Corpus.overview,
    "children": Corpus.children,
    "text": Corpus.text,
    "node": Corpus.node,
    "nodes": Corpus.nodes,
    "feature": Corpus.feature,
}


def answer(state, cache, request):
    archive = Path(request.get("corpus", ""))
    query = request.get("query")
    if not isinstance(query, dict) or query.get("op") not in OPERATIONS:
        raise QueryError("invalid_query", "Choose one of: " + ", ".join(OPERATIONS) + ".")
    if not archive.is_file():
        raise QueryError("corpus_missing", "The archive no longer exists.")
    info = archive.stat()
    key = (str(archive), info.st_size, info.st_mtime_ns)
    if state.get("key") != key:
        state.clear()
        state["corpus"] = Corpus(archive, cache)
        state["key"] = key
    return OPERATIONS[query["op"]](state["corpus"], query)


def main():
    cache = Path(sys.argv[1])
    state = {}
    for line in sys.stdin:
        try:
            reply = {"result": answer(state, cache, json.loads(line))}
        except QueryError as error:
            reply = {"error": {"code": error.code, "message": str(error)}}
        except Exception as error:  # noqa: BLE001 - every failure answers its request
            reply = {
                "error": {
                    "code": "query_failed",
                    "message": f"{type(error).__name__}: {error}"[:1600],
                }
            }
        print(json.dumps(reply, ensure_ascii=False), file=sys.__stdout__, flush=True)


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        main()
