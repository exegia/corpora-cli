"""The CLI wraps the reviewed sidecar jobs and gates signed uploads on Core."""

import json
from uuid import uuid4

import pytest

from corpora_cli import cli
from corpora_cli.conversion import review


def test_edit_keeps_reviewed_text_and_fences_build(monkeypatch, tmp_path, capsys):
    source = tmp_path / "notes.md"
    folder = tmp_path / "tei"
    output = tmp_path / "notes.corpus"
    source.write_text("First")
    seen = []

    def job(operation, source, target, on_event, *, expected_sha256, document_type):
        seen.append((operation, source, expected_sha256, document_type))
        on_event({"type": "diagnostic", "severity": "info", "message": "internal"})
        if operation == "detect":
            return {"outcome": "succeeded", "outputs": [], "detection": {"document_type": "letter"}}
        if operation == "source_to_tei":
            target.mkdir()
            (target / "text.xml").write_text("<p>First</p>")
        else:
            target.write_bytes(b"archive")
        return {"outcome": "succeeded", "outputs": [{"path": str(target)}]}

    monkeypatch.setattr(review, "run_review_job", job)
    assert cli.main(["edit", "detect", str(source)]) == 0
    assert json.loads(capsys.readouterr().out) == {"document_type": "letter"}
    prepare = ["edit", "prepare", str(source), "-o", str(folder), "--type"]
    with pytest.raises(SystemExit):
        cli.main([*prepare, "novel"])
    assert "--type" in capsys.readouterr().err
    assert cli.main([*prepare, "letter"]) == 0
    text = folder / "text.xml"
    text.write_text("<p>Changed</p>")
    assert cli.main(["edit", "build", str(folder), "-o", str(output)]) == 0
    assert seen == [
        ("detect", source, None, None),
        ("source_to_tei", source, None, "letter"),
        ("tei_to_corpus", text, review.digest(text), None),
    ]
    assert text.read_text() == "<p>Changed</p>"
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [str(folder), str(output)]
    assert not captured.err


@pytest.mark.parametrize("outcome,code", [("cancelled", 130), ("failed", 1)])
def test_edit_does_not_print_a_result_on_failure(monkeypatch, tmp_path, capsys, outcome, code):
    text = tmp_path / "text.xml"
    text.write_text("<p/>")
    result = {"outcome": outcome, "error": {"message": "Incomplete", "staging_path": "staged"}}
    monkeypatch.setattr(review, "run_review_job", lambda *a, **k: result)
    assert cli.main(["edit", "build", str(tmp_path), "-o", "out.corpus"]) == code
    captured = capsys.readouterr()
    assert not captured.out
    if code == 1:
        assert "staged" in captured.err


@pytest.mark.parametrize(
    "case", ["ok", "refused", "conflict", "wrong", "pending", "lost", "unverified"]
)
def test_version_upload(monkeypatch, tmp_path, capsys, case):
    path = tmp_path / "notes.corpus"
    path.write_bytes(b"snapshot")
    corpus, operation, upload = [str(uuid4()) for _ in range(3)]
    parent = "a" * 40
    calls = []
    metadata = {
        "upload_id": upload,
        "filename": path.name,
        "size": 8,
        "sha256": review.digest(path),
    }
    receipt = {"operation_id": operation, "corpus_id": corpus, "state": "completed", "sequence": 5}
    if case == "pending":
        receipt.update(state="executing", sequence=None)
    if case == "wrong":
        receipt.update(sequence=1)

    def validate(snapshot):
        assert snapshot.read_bytes() == b"snapshot"
        path.write_bytes(b"modified")
        return {"valid": case != "refused"}

    def request(method, url, *, token=None, payload=None, file=None):
        calls.append((method, url))
        if method == "PUT":
            assert url == "https://storage.test/signed"
            assert token is None and file.read_bytes() == b"snapshot"
            return {}
        assert token == "fixture"
        if url.endswith("/corpus-uploads"):
            assert payload == {k: v for k, v in metadata.items() if k != "upload_id"}
            return dict(metadata, state="pending", upload_url="https://storage.test/signed")
        if url.endswith(f"/{upload}/complete"):
            return dict(metadata, state="uploaded")
        if url.endswith(f"/{corpus}/imports"):
            assert payload == {
                "operation_id": operation,
                "upload_id": upload,
                "expected_revision": 2,
                "expected_sequence": 4,
                "expected_parent_sha": parent,
            }
            if case == "conflict":
                raise review.RemoteError(409)
            if case == "lost":
                raise review.RemoteError(503)
            return receipt
        if method == "GET":
            assert url.endswith(f"/imports/{operation}")
            return receipt
        assert url.endswith(f"/{upload}/verified")
        if case == "unverified":
            raise review.RemoteError(503)
        return {}

    monkeypatch.setenv("CORPORA_USER_TOKEN", "fixture")
    monkeypatch.setattr(review.archive, "validate", validate)
    monkeypatch.setattr(review, "request", request)
    code = cli.main(
        [
            "edit",
            "publish",
            str(path),
            "--corpus-id",
            corpus,
            "--sequence",
            "4",
            "--parent",
            parent,
            "--revision",
            "2",
            "--operation-id",
            operation,
        ]
    )
    captured = capsys.readouterr()
    assert "fixture" not in captured.out + captured.err
    if case in ("ok", "lost", "unverified"):
        assert code == 0 and json.loads(captured.out) == receipt
        assert calls[-1][1].endswith("/verified")
        assert ("Do not publish again" in captured.err) == (case == "unverified")
    else:
        assert code == 1 and not captured.out
        assert not any(url.endswith("/verified") for _, url in calls)
    if case == "refused":
        assert calls == []
