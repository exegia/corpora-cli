"""The handoff must preserve all output and produce stable bytes across retries."""

import hashlib
import json
import os
import zipfile

import pytest

from corpora_cli.epub_handoff import HandoffError, bundle_zip


def test_full_reproducible_bundle(tmp_path):
    output = tmp_path / "output"
    for name in ("sources", "tf", "nested/empty"):
        (output / name).mkdir(parents=True)
    source = b"original EPUB bytes"
    digest = hashlib.sha256(source).hexdigest()
    (output / "sources/original.epub").write_bytes(source)
    (output / "tf/otype.tf").write_bytes(b"@node")
    (output / "manifest.json").write_text(
        json.dumps({"format": "corpora-epub-to-tf/2", "source": {"sha256": digest}})
    )
    (output / "nested/report").write_bytes(b"converter report")
    first, retry = tmp_path / "first.zip", tmp_path / "retry.zip"
    bundle_zip(output, first, digest)
    os.utime(output / "nested/report", (1, 1))
    bundle_zip(output, retry, digest)
    assert first.read_bytes() == retry.read_bytes()
    with zipfile.ZipFile(first) as archive:
        assert "nested/empty/" in archive.namelist()
        assert archive.read("nested/report") == b"converter report"

    (output / "sources/original.epub").write_bytes(b"changed")
    with pytest.raises(HandoffError, match="does not match"):
        bundle_zip(output, retry, digest)
    (output / "nested/link").symlink_to(first)
    with pytest.raises((OSError, HandoffError)):
        bundle_zip(output, retry, digest)
