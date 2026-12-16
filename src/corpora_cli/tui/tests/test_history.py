"""History across fresh SQLite connections, including owner-scoped retrieval."""

import hashlib
import io
import json
import zipfile
from uuid import uuid4

import pytest

from corpora_cli.tui import history as store


def test_local_retries_keep_failure_and_validation_separate(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    target = tmp_path / "book-tf"
    target.mkdir()
    request = {"source": "/books/book.epub", "output": str(target), "save": False, "repair": True}
    row = dict(
        id="first",
        path=str(target),
        request=request,
        job="",
        outcome="failed",
        stage="validating",
        reason="OPF: missing spine",
    )
    store.history("record", json.dumps(row), "")
    store.history(
        "record", json.dumps({**row, "id": "second", "outcome": "succeeded", "reason": ""}), ""
    )
    verdict = {"valid": False, "reasons": ["Missing otype.tf"]}
    store.history("verdict", json.dumps({"id": "second", "validation": verdict}), "")
    success, failure = store.history("list", "", "")["rows"]
    assert success["outcome"] == "succeeded" and success["validation"] == verdict
    assert failure["reason"] == row["reason"] and failure["request"] == request
    assert store.history("open", '{"id":"second"}', "") == {"path": str(target)}


def test_owner_job_merge_reopen_and_verified_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    owner, other, job = (str(uuid4()) for _ in range(3))
    api = "https://api.example"
    account = [owner]
    monkeypatch.setattr(store, "current_owner", lambda api: account[0])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("tei-to-tf/tf/otype.tf", "example")
        archive.writestr("sources/original.epub", "source")
    bundle = buffer.getvalue()
    receipt = {
        "job_id": job,
        "status": "succeeded",
        "bundle_sha256": hashlib.sha256(bundle).hexdigest(),
    }
    downloads = []

    def read(job, api, path):
        if path is None:
            return receipt
        downloads.append(path)
        path.write_bytes(bundle)
        return {"path": str(path)}

    monkeypatch.setattr(store, "read_owner_job", read)
    imported = store.history("lookup", job, api)["row"]
    assert store.history("lookup", job, api)["row"]["id"] == imported["id"]
    account[0] = other
    assert store.history("list", "", api)["rows"] == []
    account[0] = owner
    assert store.history("list", "", api)["rows"] == [imported]
    for _ in range(2):
        assert store.history("open", json.dumps({"id": imported["id"]}), api)["path"].endswith(
            ".zip"
        )
    assert len(downloads) == 1

    target = tmp_path / "book-tf"
    state = tmp_path / ".book-tf.handoff"
    state.mkdir()
    identity = {"owner": owner, "url": f"{api}/v1/sidecar/epub/jobs/{job}"}
    (state / "receipt.json").write_text(json.dumps({"identity": identity}))
    row = {
        "id": "local",
        "path": str(target),
        "source": "book.epub",
        "job": job,
        "outcome": "succeeded",
    }
    store.history("record", json.dumps(row), api)
    assert store.history("lookup", job, api)["row"]["id"] == "local"
    assert [r["id"] for r in store.history("list", "", api)["rows"]] == ["local"]


def test_recover_receipt_and_retry_terminal_owner_job(tmp_path, monkeypatch):
    owner, job = str(uuid4()), str(uuid4())
    api = "https://api.example"
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CORPORA_TUI_CWD", str(tmp_path))
    monkeypatch.setattr(store, "current_owner", lambda api: owner)
    monkeypatch.setattr(store, "read_owner_job", lambda *args: {"status": "failed"})
    handoff = tmp_path / ".book-tf.handoff"
    handoff.mkdir()
    prior = {
        "identity": {
            "owner": owner,
            "url": f"{api}/v1/sidecar/epub/jobs/{job}",
            "source": str(tmp_path / "book.epub"),
            "repair": True,
            "max_slots": 512,
        },
        "status": "failed",
    }
    (handoff / "receipt.json").write_text(json.dumps(prior))
    (row,) = store.history("list", "", api)["rows"]
    assert store.history("lookup", job, api)["row"]["id"] == row["id"]
    retry = store.history("retry", json.dumps({"id": row["id"]}), api)["request"]
    assert retry == {**row["request"], "id": ""}
    assert json.loads((handoff / f"receipt-{job}.json").read_text()) == prior
    assert store.history("list", "", api)["rows"][0]["outcome"] == "failed"


def test_dataset_archive_takes_the_features_beside_the_shallowest_otype(tmp_path):
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("tei-to-tf/tf/otype.tf", "types")
        archive.writestr("tei-to-tf/tf/word.tf", "words")
        archive.writestr("tei-to-tf/tf/notes.txt", "not a feature")
        archive.writestr("qa/copy/tf/otype.tf", "a deeper copy")
        archive.writestr("sources/original.epub", "source")
    with zipfile.ZipFile(store.dataset_archive(bundle)) as dataset:
        assert sorted(dataset.namelist()) == ["otype.tf", "word.tf"]
        assert dataset.read("otype.tf") == b"types"


def test_dataset_archive_needs_otype(tmp_path):
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("sources/original.epub", "source")
    with pytest.raises(ValueError, match="otype.tf"):
        store.dataset_archive(bundle)
