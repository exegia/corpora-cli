"""Create a manual link using the pinned corpora-ref core; synthetic, offline evidence only."""

import argparse
import hashlib
import json
from pathlib import Path

from corpora_ref import CtsUrn, Endpoint, LinkFailure, Reference, TextSnapshot, create, select


def snapshot(work: str, text: str) -> TextSnapshot:
    # The version part of the URN pins the immutable revision: here a content
    # hash, so a changed text is a different revision, never the same one.
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return TextSnapshot(
        urn=CtsUrn.from_string(f"urn:cts:demo:notes.{work}.sha-{digest}:"),
        stream_id="body",
        text=text,
    )


def selected(value: TextSnapshot, quote: str) -> Endpoint:
    # A quotation alone is insufficient when it occurs more than once.
    endpoint = select(value, quote=quote)
    if isinstance(endpoint, LinkFailure):
        raise ValueError(endpoint.message)
    return endpoint


def create_demo(directory: Path) -> Reference:
    source = snapshot("reader-notes", "My note: Love your neighbor. This is my selection.")
    target = snapshot("demo-book", "Before. 😀 Love your neighbor as yourself. After.")
    source_selection = selected(source, "Love your neighbor.")
    target_selection = selected(target, "Love your neighbor as yourself.")
    reference = create(
        source=source_selection,
        target=target_selection,
        source_snapshot=source,
        target_snapshot=target,
        relationship="core:related",
        creator="demo-reader",
        method="exact-selection",
    )
    if isinstance(reference, LinkFailure):
        raise ValueError(reference.message)
    stale = snapshot("demo-book", target.text + " Revised.")
    values = {
        "source-snapshot": {"urn": str(source.urn), "stream_id": "body", "text": source.text},
        "source": source_selection.to_dict(),
        "target-snapshot": {"urn": str(target.urn), "stream_id": "body", "text": target.text},
        "target": target_selection.to_dict(),
        "reference": reference.to_dict(),
        "stale-snapshot": {"urn": str(stale.urn), "stream_id": "body", "text": stale.text},
    }
    directory.mkdir(parents=True, exist_ok=True)
    # Refuse to replace an existing reference and its stable ID.
    if any((directory / f"{name}.json").exists() for name in values):
        raise ValueError("demo files already exist; choose a new output directory")
    for name, value in values.items():
        (directory / f"{name}.json").write_text(
            json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return reference


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    create_demo(args.directory)
    print("Created a manual link between two verified text selections.")
    print("Resolution: resolved. Review: pending. Publication: draft.")
