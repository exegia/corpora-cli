import hashlib
import json
import runpy
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest


def test_projection_preserves_unicode_ranges_repeated_assets_and_cached_input_checks(tmp_path):
    project = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "examples/leaf-rex/projection.py")
    )["project"]
    bundle = tmp_path / "bundle"
    (bundle / "documents").mkdir(parents=True)
    source = " 雪 🦉 "
    element = {
        "key": "1",
        "parent": None,
        "tag": "p",
        "start": 1,
        "end": 4,
        "reading_start": 0,
        "reading_end": 3,
        "source_byte": 28,
    }
    doc = {
        "id": "c",
        "member": "c.xhtml",
        "text": source,
        "reading_text": "雪 🦉",
        "elements": [element],
    }
    svg = b"<svg/>"
    digest = hashlib.sha256(svg).hexdigest()
    asset = {
        "scope": "document",
        "scope_id": "c",
        "document_id": "c",
        "element_key": "1",
        "target_member": "moon.svg",
        "href": "moon.svg",
        "file": "moon.svg",
        "kind": "image",
        "media_type": "image/svg+xml",
        "alt": "Moon",
        "bytes": len(svg),
        "sha256": digest,
        "reading_offset": 3,
        "text_offset": 4,
        "source_byte": 30,
        "source_end": None,
    }
    manifest = {
        "format": "corpora-epub-to-tf/2",
        "documents": ["c"],
        "nonlinear": [],
        "notes": [],
        "graph": {"node_ids": {"document:c": 8, "document:c:1": 9}},
        "assets": [asset, asset],
        "note_references": [],
    }
    files = {
        "documents/0001.json": json.dumps(doc).encode(),
        "manifest.json": json.dumps(manifest).encode(),
        "moon.svg": svg,
    }
    for name, data in files.items():
        (bundle / name).write_bytes(data)
    (bundle / "checksums.json").write_text(
        json.dumps({name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
    )
    path = project(bundle, tmp_path)
    assert path.stat().st_mode & 0o222 == 0
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT source_text, reading_text FROM chapters").fetchall() == [
            (source, "雪 🦉")
        ]
        assert db.execute("SELECT node,parent_node,source_byte,text FROM passages").fetchall() == [
            (9, 8, 28, "雪 🦉")
        ]
        assert db.execute(
            "SELECT occurrence,element_node FROM assets ORDER BY occurrence"
        ).fetchall() == [(1, 9), (2, 9)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM scopes")
    inode = path.stat().st_ino
    assert project(bundle, tmp_path).stat().st_ino == inode
    (bundle / "moon.svg").write_bytes(b"<bad/>")
    with pytest.raises(ValueError, match="asset checksum differs"):
        project(bundle, tmp_path)
