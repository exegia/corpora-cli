"""The handoff must preserve all output and produce stable bytes across retries."""

import hashlib
import json
import os
import zipfile

import pytest

from corpora_cli.conversion.handoff import HandoffError, bundle_zip


def test_full_reproducible_bundle(tmp_path):
    output = tmp_path / "output"
    for name in ("sources", "tei-to-tf/tf", "nested/empty"):
        (output / name).mkdir(parents=True)
    source = b"original EPUB bytes"
    digest = hashlib.sha256(source).hexdigest()
    (output / "sources/original.epub").write_bytes(source)
    (output / "tei-to-tf/tf/otype.tf").write_bytes(b"@node")
    (output / "manifest.json").write_text(
        json.dumps({"format": "corpora-epub-to-tf/3", "source": {"sha256": digest}})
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


def test_cleanup_incomplete_survives_retry(tmp_path, monkeypatch):
    from uuid import uuid4

    from corpora_cli.conversion import handoff as relay

    source = tmp_path / "input.epub"
    source.write_bytes(b"source")
    output = tmp_path / "bundle"
    staging = str(tmp_path / "stage")
    job = uuid4()
    remote = {"status": "created"}

    def request(method, url, *, token, payload=None):
        if url.endswith("/me"):
            return {"user_id": "owner"}
        if url.endswith("/progress"):
            remote.update(payload)
        return remote

    def sidecar(source, output, repair, max_slots, on_event):
        return {
            "outcome": "failed",
            "error": {"code": "cleanup_incomplete", "staging_path": staging},
        }

    monkeypatch.setenv("CORPORA_USER_TOKEN", "test")
    monkeypatch.setattr(relay, "request", request)
    monkeypatch.setattr(relay, "run_epub_conversion", sidecar)
    for _ in range(2):
        with pytest.raises(HandoffError, match="cleanup_incomplete") as error:
            relay.handoff(source, output, job, "https://api.example.test", False, 100)
        assert staging in str(error.value)
    receipt = json.loads((tmp_path / ".bundle.handoff/receipt.json").read_text())
    assert receipt["cleanup"] == {"code": "cleanup_incomplete", "staging_path": staging}
    assert remote == {"status": "failed"}


def test_failed_download_never_publishes_partial_zip(tmp_path, monkeypatch):
    import io
    from uuid import uuid4

    from corpora_cli.conversion import handoff as relay

    monkeypatch.setenv("CORPORA_USER_TOKEN", "owner")

    def ticket(method, url, *, token):
        assert method == "GET" and token == "owner" and url.endswith("/bundle")
        return {"size": 3, "sha256": "incorrect", "download_url": "https://store.example/a?sig=x"}

    class Connection:
        def __init__(self, hostname, port, timeout):
            assert hostname == "store.example"

        def request(self, method, path):
            assert (method, path) == ("GET", "/a?sig=x")

        def getresponse(self):
            response = io.BytesIO(b"ZIP")
            response.status = 200
            return response

        def close(self):
            pass

    monkeypatch.setattr(relay, "request", ticket)
    monkeypatch.setattr(relay.http.client, "HTTPSConnection", Connection)
    with pytest.raises(HandoffError, match="integrity"):
        relay.read_owner_job(uuid4(), "https://api.example", tmp_path / "book.zip")
    assert list(tmp_path.iterdir()) == []
