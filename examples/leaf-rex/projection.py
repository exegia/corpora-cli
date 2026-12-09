"""Project Core EPUB v2's checked export records into a disposable SQLite file."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE scopes (
    node INTEGER PRIMARY KEY, kind TEXT, ordinal INTEGER, scope_id TEXT, member TEXT,
    source_text TEXT, reading_text TEXT, fragment TEXT, note_kind TEXT, source_byte INTEGER,
    UNIQUE(kind, scope_id)
);
CREATE TABLE elements (
    node INTEGER PRIMARY KEY, scope_node INTEGER REFERENCES scopes(node), parent_node INTEGER,
    tag TEXT, label TEXT, source_byte INTEGER, source_start INTEGER, source_end INTEGER,
    reading_start INTEGER, reading_end INTEGER
);
CREATE TABLE note_references (
    anchor_node INTEGER REFERENCES elements(node), note_node INTEGER REFERENCES scopes(node),
    href TEXT, label TEXT
);
CREATE TABLE asset_references (
    occurrence INTEGER PRIMARY KEY, document_id TEXT, scope_node INTEGER REFERENCES scopes(node),
    element_node INTEGER REFERENCES elements(node), kind TEXT, media_type TEXT, alt TEXT,
    href TEXT, target_member TEXT, file TEXT, bytes INTEGER, sha256 TEXT,
    source_byte INTEGER, source_end INTEGER, text_offset INTEGER, reading_offset INTEGER
);
CREATE VIEW chapters AS SELECT ordinal, scope_id AS document_id, node, member, source_text,
    reading_text FROM scopes WHERE kind = 'document';
CREATE VIEW passages AS SELECT s.scope_id, s.member, e.*,
    substr(s.reading_text, e.reading_start + 1, e.reading_end - e.reading_start) AS text
    FROM elements e JOIN scopes s ON s.node = e.scope_node;
CREATE VIEW notes AS SELECT scope_id AS source_key, node, member, fragment, note_kind,
    source_byte, reading_text FROM scopes WHERE kind = 'note';
CREATE VIEW assets AS SELECT a.*, s.member, s.kind AS scope_kind, s.scope_id
    FROM asset_references a JOIN scopes s ON s.node = a.scope_node;
"""


def project(bundle, directory):
    checks = (bundle / "checksums.json").read_bytes()
    sums = json.loads(checks)
    target = directory / f"epub-v1-{hashlib.sha256(checks).hexdigest()}.sqlite"
    manifest_bytes = (bundle / "manifest.json").read_bytes()
    if hashlib.sha256(manifest_bytes).hexdigest() != sums["manifest.json"]:
        raise ValueError("Core manifest checksum differs")
    manifest = json.loads(manifest_bytes)
    if manifest["format"] != "corpora-epub-to-tf/2":
        raise ValueError("expected a Core EPUB v2 export")

    # Validate all projected inputs, including on reuse. Hash a shared asset file once.
    verified = set()
    for asset in manifest["assets"]:
        name, expected = asset["file"], asset["sha256"]
        path = (bundle / name).resolve()
        if not path.is_relative_to(bundle.resolve()) or sums[name] != expected:
            raise ValueError(f"invalid asset reference: {name}")
        if path.stat().st_size != asset["bytes"]:
            raise ValueError(f"asset size differs: {name}")
        if name in verified:
            continue
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"asset checksum differs: {name}")

        verified.add(name)

    records = checked_scopes(bundle, manifest, sums)
    if target.is_file():
        for _ in records:
            pass  # Exhaust the input checksum checks before reopening a cached projection.
        return target

    with TemporaryDirectory(dir=directory) as staging:
        temp = Path(staging) / "export.sqlite"
        with closing(sqlite3.connect(temp)) as db:
            db.executescript(SCHEMA)
            for ordinal, kind, key, data in records:
                insert_scope(
                    db, manifest["graph"]["node_ids"], ordinal, kind, key, json.loads(data)
                )
            insert_references(db, manifest)
            db.commit()
        temp.chmod(0o400)
        temp.replace(target)
    return target


def checked_scopes(bundle, manifest, sums):
    for folder, kind in (("documents", "document"), ("nonlinear", "nonlinear"), ("notes", "note")):
        for ordinal, key in enumerate(manifest[folder], 1):
            name = f"{folder}/{ordinal:04}.json"
            data = (bundle / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != sums[name]:
                raise ValueError(f"export checksum differs: {name}")
            yield ordinal, kind, key, data


def insert_scope(db, nodes, ordinal, kind, key, doc):
    prefix = f"{kind}:{key}"
    root = nodes[prefix]
    db.execute(
        "INSERT INTO scopes VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            root,
            kind,
            ordinal,
            key,
            doc["member"],
            doc["text"],
            doc["reading_text"],
            doc.get("fragment"),
            doc.get("kind"),
            doc.get("source_byte"),
        ),
    )
    for element in doc["elements"]:
        parent = element["parent"]
        db.execute(
            "INSERT INTO elements VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                nodes[f"{prefix}:{element['key']}"],
                root,
                nodes[f"{prefix}:{parent}"] if parent else root,
                element["tag"],
                element.get("semantic_label"),
                element["source_byte"],
                element["start"],
                element["end"],
                element["reading_start"],
                element["reading_end"],
            ),
        )


def insert_references(db, manifest):
    nodes = manifest["graph"]["node_ids"]
    owners = {key: f"document:{key}" for key in manifest["documents"]}
    owners.update({key: f"nonlinear:{key}" for key in manifest["nonlinear"]})
    for ref in manifest["note_references"]:
        anchor = nodes[f"{owners[ref['document_id']]}:{ref['anchor_key']}"]
        db.execute(
            "INSERT INTO note_references VALUES (?,?,?,?)",
            (anchor, nodes[f"note:{ref['target_key']}"], ref["href"], ref["label"]),
        )
    for occurrence, asset in enumerate(manifest["assets"], 1):
        key = asset["scope_id"]
        owner = f"note:{key}" if asset["scope"] == "note" else owners[key]
        db.execute(
            "INSERT INTO asset_references VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                occurrence,
                asset["document_id"],
                nodes[owner],
                nodes[f"{owner}:{asset['element_key']}"],
                asset["kind"],
                asset["media_type"],
                asset["alt"],
                asset["href"],
                asset["target_member"],
                asset["file"],
                asset["bytes"],
                asset["sha256"],
                asset["source_byte"],
                asset["source_end"],
                asset["text_offset"],
                asset["reading_offset"],
            ),
        )
