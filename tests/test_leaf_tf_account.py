"""Run with the optional Core interpreter to exercise authenticated HTTP round trips."""

import hashlib
import json
import os
import sys
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest

pytest.importorskip("cfabric")
from corpus_validate import validate_archive  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/corpora_cli/leaf"))
from make_tf_fixture import make_fixture  # noqa: E402
from tf_account import Account  # noqa: E402
from tf_browser import Browser  # noqa: E402
from tf_package import load_tf, prepare  # noqa: E402


@pytest.mark.parametrize("source_format", ["tf", "tei"])
def test_authenticated_publish_and_historical_reopen(tmp_path, monkeypatch, source_format):
    source = tmp_path / "tf"
    if source_format == "tei":
        if not os.environ.get("CORPORA_TEI_TO_TF_BIN"):
            pytest.skip("Set CORPORA_TEI_TO_TF_BIN for the real conversion fixture")
        source = tmp_path / "sample.xml"
        source.write_text(
            '<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body>'
            "<div><p>Café  🪴</p></div></body></text></TEI>"
        )
    else:
        make_fixture(source)
    package = tmp_path / "package"
    prepare(source, package)
    info = json.loads((package / "package.json").read_text())
    corpus, operation = info["corpus"], info["operation"]
    metadata = {"revision": 2, "owner_id": str(uuid4()), "properties": {"unrelated": "keep"}}
    commit = "a" * 40
    stored = {}
    base = "/v1/corpora/" + corpus

    class Fixture(BaseHTTPRequestHandler):
        def handle_request(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.headers.get("Authorization") != "Bearer fixture":
                return self.send_error(401)
            if self.path == "/v1/corpora":
                assert json.loads(body)["id"] == corpus
                result = {"id": corpus, "state": "repository_created"}
            elif self.path == base + "/metadata":
                if self.command == "PATCH":
                    patch = json.loads(body)
                    if patch["expected_revision"] != metadata["revision"]:
                        return self.send_error(409)
                    metadata.update(
                        properties=patch["properties"], revision=metadata["revision"] + 1
                    )
                result = metadata
            elif self.path.startswith("/storage/v1/object/project-corpora/"):
                assert self.headers["apikey"] == "anon"
                assert self.path.endswith(hashlib.sha256(body).hexdigest())
                stored[self.path.split("/")[-1].split("-")[0]] = body
                result = {}
            elif self.path == base + "/imports/" + operation:
                if commit not in stored:
                    return self.send_error(404)
                result = stored["receipt"]
            elif self.path == base + "/imports":
                assert commit not in stored
                parts = BytesParser(policy=policy.default).parsebytes(
                    b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body
                )
                fields = {
                    p.get_param("name", header="content-disposition"): p.get_payload(decode=True)
                    for p in parts.iter_parts()
                }
                assert fields["operation_id"].decode() == operation
                assert validate_archive(fields["file"], "dataset.corpus")["valid"]
                stored[commit] = fields["file"]
                result = {
                    "state": "completed",
                    "sequence": 1,
                    "operation_id": operation,
                    "corpus_id": corpus,
                }
                stored["receipt"] = result
            elif self.path == base + "/versions?before=2&limit=1":
                result = {
                    "corpus_id": corpus,
                    "versions": [{"sequence": 1, "commit_sha": commit, "operation_id": operation}],
                }
            elif self.path == base + "/versions/1/archive?commit=" + commit:
                result = stored[commit]
            else:
                return self.send_error(404)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(result if isinstance(result, bytes) else json.dumps(result).encode())

        do_GET = do_POST = do_PATCH = handle_request  # noqa: N815

    with HTTPServer(("127.0.0.1", 0), Fixture) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for name in ("CORPORA_API_URL", "SUPABASE_URL"):
                monkeypatch.setenv(name, f"http://127.0.0.1:{server.server_port}")
            monkeypatch.setenv("CORPORA_USER_TOKEN", "fixture")
            monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
            account = Account(corpus)
            account.publish(package)
            assert stored["source"] == (package / "source").read_bytes()
            if source_format == "tei":
                assert stored["source"] == source.read_bytes()
                assert stored["conversion.zip"] == (package / "conversion.zip").read_bytes()
            del metadata["properties"]["leaf"]  # Retry after import, before receipt persistence.
            account.publish(package)
            data, view = account.reopen()
            api = load_tf(data, "dataset.corpus", tmp_path)
            browser = Browser(api, view, account)
            query = "section\n  word lemma=café" if source_format == "tf" else "character"
            browser.action({"action": "search", "query": query})
            expected_hits = browser.view["hits"]
            assert expected_hits
            if source_format == "tf":
                assert expected_hits == [[7, 1], [7, 3]]
            browser.action({"action": "select", "ids": [1, 3]})
            browser.action({"action": "save"})
            assert metadata["properties"]["unrelated"] == "keep"
            stored["b" * 40] = b"distinct newer corpus"
            data, view = Account(corpus).reopen()
            assert data == (package / "dataset.corpus").read_bytes()
            assert view["selected"] == [1, 3] and view["hits"] == expected_hits
            metadata["revision"] += 1
            with pytest.raises(ValueError, match="409"):
                browser.action({"action": "save"})
            stored[commit] = stored["b" * 40]
            with pytest.raises(ValueError, match="differs"):
                Account(corpus).reopen()
            monkeypatch.setenv("CORPORA_USER_TOKEN", "expired")
            with pytest.raises(ValueError, match="401"):
                Account(corpus).reopen()
        finally:
            server.shutdown()


def test_preparing_an_existing_corpus_preserves_exact_bytes(tmp_path):
    make_fixture(tmp_path / "fixture")
    prepare(tmp_path / "fixture", tmp_path / "first")
    original = tmp_path / "first" / "dataset.corpus"
    prepare(original, tmp_path / "second")
    assert original.read_bytes() == (tmp_path / "second/source").read_bytes()
    assert original.read_bytes() == (tmp_path / "second/dataset.corpus").read_bytes()


def test_invalid_tf_never_publishes_a_package(tmp_path):
    archive = tmp_path / "unreadable.zip"
    archive.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="Unreadable archive"):
        prepare(archive, tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()
