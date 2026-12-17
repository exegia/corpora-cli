"""Executable v1 protocol tests using stand-in corpora-core commands."""

import json
import os
import select
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

from corpora_cli.cli import main
from corpora_cli.conversion.runtime import DEFAULT_MAX_CHARACTERS
from corpora_cli.conversion.tests.fakes import CHECKER, CONVERTER


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!/usr/bin/env python3\n{body}", encoding="utf-8")
    path.chmod(0o700)
    return path


@pytest.fixture
def tools(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """The checker and exporter; the segmenter they need is set in the environment."""
    monkeypatch.setenv(
        "CORPORA_SEGMENT_BIN", str(_script(tmp_path / "corpora-segment", "raise SystemExit"))
    )
    return _script(tmp_path / "corpora-epub-check", CHECKER), _script(
        tmp_path / "epub-to-tf", CONVERTER
    )


def _assert_limits(calls: list[list[str]], expected: str) -> None:
    """The checker's --max-slots counts characters; --max-words is the word-slot limit."""
    checker, converter = calls
    assert checker[checker.index("--max-slots") + 1] == str(DEFAULT_MAX_CHARACTERS)
    assert converter[converter.index("--max-characters") + 1] == str(DEFAULT_MAX_CHARACTERS)
    assert converter[converter.index("--max-words") + 1] == expected
    assert "--segmenter" in converter


class SidecarProcess:
    def __init__(self, tmp_path: Path, tools: tuple[Path, Path] | None) -> None:
        environment = os.environ.copy()
        environment.setdefault("CORPORA_CORE_PYTHON", str(tmp_path / "missing-core-python"))
        environment["XDG_CACHE_HOME"] = str(tmp_path / "cache")
        if tools is None:
            environment["CORPORA_EPUB_CHECK_BIN"] = str(tmp_path / "missing-checker")
            environment["CORPORA_EPUB_TO_TF_BIN"] = str(tmp_path / "missing-exporter")
        else:
            environment["CORPORA_EPUB_CHECK_BIN"] = str(tools[0])
            environment["CORPORA_EPUB_TO_TF_BIN"] = str(tools[1])
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from corpora_cli.cli import main; raise SystemExit(main())",
                "sidecar",
                "--protocol",
                "1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=Path(__file__).resolve().parents[4],
            env=environment,
            bufsize=0,
        )
        self.pending = bytearray()
        self.ready = self.receive()

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")

    def receive(self, timeout: float = 8) -> dict[str, Any]:
        assert self.process.stdout is not None
        while True:
            newline = self.pending.find(b"\n")
            if newline >= 0:
                line = bytes(self.pending[:newline])
                del self.pending[: newline + 1]
                return json.loads(line)
            readable, _, _ = select.select([self.process.stdout], [], [], timeout)
            if not readable:
                raise AssertionError("timed out waiting for a sidecar event")
            chunk = os.read(self.process.stdout.fileno(), 64 * 1024)
            if not chunk:
                raise AssertionError("sidecar closed stdout before the expected event")
            self.pending.extend(chunk)

    def finish(self) -> None:
        if self.process.stdin is not None:
            self.process.stdin.close()
        self.process.wait(timeout=10)
        assert self.process.returncode == 0, self.stderr()

    def stderr(self) -> str:
        assert self.process.stderr is not None
        return self.process.stderr.read().decode("utf-8", errors="replace")


def _start(
    request_id: str,
    source: Path,
    output: Path,
    *,
    repair: bool = False,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "protocol": 1,
        "type": "start",
        "request_id": request_id,
        "operation": "epub_to_tf",
        "input": {"path": str(source)},
        "output": {"path": str(output)},
        "options": {"repair": repair} if options is None else options,
    }


def _tool_calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _run_to_finish(sidecar: SidecarProcess) -> dict[str, Any]:
    while (event := sidecar.receive())["type"] != "finished":
        pass
    return event


@pytest.mark.parametrize(
    ("options", "expected"),
    [({}, "8000000"), ({"max_slots": 4000000}, "4000000"), ({"max_slots": 20000000}, "20000000")],
)
def test_sidecar_passes_the_slot_limit_to_both_core_tools(
    tmp_path, tools, monkeypatch, options, expected
):
    log = tmp_path / "tools.log"
    monkeypatch.setenv("FAKE_TOOL_LOG", str(log))
    source = tmp_path / "book.epub"
    source.write_bytes(b"valid EPUB bytes")
    sidecar = SidecarProcess(tmp_path, tools)

    sidecar.send(_start("start-1", source, tmp_path / "book-tf", options=options))
    assert sidecar.receive()["type"] == "accepted"
    assert _run_to_finish(sidecar)["outcome"] == "succeeded"
    sidecar.finish()

    calls = _tool_calls(log)
    assert [call[0] for call in calls] == ["corpora-epub-check", "epub-to-tf"]
    _assert_limits(calls, expected)


@pytest.mark.parametrize("max_slots", [0, -1, True, "4000000", 2.5])
def test_sidecar_rejects_an_invalid_slot_limit(tmp_path, tools, max_slots):
    source = tmp_path / "book.epub"
    source.write_bytes(b"valid EPUB bytes")
    sidecar = SidecarProcess(tmp_path, tools)

    sidecar.send(_start("start-1", source, tmp_path / "book-tf", options={"max_slots": max_slots}))

    error = sidecar.receive()
    assert error["type"] == "error"
    assert error["code"] == "invalid_options"
    assert not (tmp_path / "book-tf").exists()
    sidecar.finish()


def test_sidecar_runs_a_complete_epub_job_and_publishes_atomically(tmp_path, tools):
    source = tmp_path / "book.epub"
    source.write_bytes(b"valid EPUB bytes")
    output = tmp_path / "book-tf"
    sidecar = SidecarProcess(tmp_path, tools)
    assert sidecar.ready == {"protocol": 1, "type": "ready", "capabilities": ["epub_to_tf"]}

    sidecar.send(_start("start-1", source, output))
    accepted = sidecar.receive()
    assert accepted["type"] == "accepted"
    assert accepted["request_id"] == "start-1"
    assert Path(accepted["staging_path"]).is_absolute()

    events = [sidecar.receive() for _ in range(4)]
    assert [event["type"] for event in events] == ["progress"] * 3 + ["finished"]
    assert [event["phase"] for event in events[:3]] == [
        "validating",
        "converting",
        "finalizing",
    ]
    finished = events[-1]
    assert finished["outcome"] == "succeeded"
    assert finished["outputs"] == [{"kind": "tf_bundle", "path": str(output)}]
    assert not Path(accepted["staging_path"]).exists()
    assert json.loads((output / "manifest.json").read_text())["format"] == "corpora-epub-to-tf/3"
    assert (output / "sources" / "original.epub").read_bytes() == source.read_bytes()

    sidecar.send(
        {"protocol": 1, "type": "cancel", "request_id": "cancel-1", "job_id": accepted["job_id"]}
    )
    assert sidecar.receive()["code"] == "job_not_running"
    sidecar.finish()


def test_sidecar_streams_core_diagnostics_and_cleans_failed_staging(tmp_path, tools):
    source = tmp_path / "bad.epub"
    source.write_bytes(b"invalid EPUB")
    output = tmp_path / "bad-tf"
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-bad", source, output))
    accepted = sidecar.receive()
    assert accepted["type"] == "accepted"
    progress = sidecar.receive()
    diagnostic = sidecar.receive()
    finished = sidecar.receive()
    assert progress["phase"] == "validating"
    assert diagnostic == {
        "protocol": 1,
        "job_id": accepted["job_id"],
        "type": "diagnostic",
        "severity": "error",
        "code": "EPUB_XML",
        "message": "Malformed XHTML",
        "location": {"member": "OEBPS/chapter.xhtml", "line": 3, "column": 2},
    }
    assert finished["outcome"] == "failed"
    assert finished["error"]["code"] == "invalid_epub"
    assert finished["outputs"] == []
    assert not output.exists()
    assert not Path(accepted["staging_path"]).exists()
    sidecar.finish()


ADOBE_FONTS = "http://ns.adobe.com/pdf/enc#RC"
IDPF_FONTS = "http://www.idpf.org/2008/embedding"
AES = "http://www.w3.org/2001/04/xmlenc#aes128-cbc"


def _epub(path: Path, *encrypted: tuple[str, str]) -> Path:
    """Write a minimal EPUB whose encryption.xml lists (algorithm, member) pairs."""
    entries = "".join(
        f'<enc:EncryptedData><enc:EncryptionMethod Algorithm="{algorithm}"/>'
        f'<enc:CipherData><enc:CipherReference URI="{uri}"/></enc:CipherData>'
        "</enc:EncryptedData>"
        for algorithm, uri in encrypted
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf"'
            ' media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        archive.writestr("OEBPS/content.opf", "<package/>")
        archive.writestr("OEBPS/chapter.xhtml", "<html><body><p>Text</p></body></html>")
        archive.writestr("OEBPS/fonts/Body Font.otf", b"\x00obfuscated")
        archive.writestr("fonts/00002.ttf", b"\x00obfuscated")
        archive.writestr(
            "META-INF/encryption.xml",
            '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"'
            f' xmlns:enc="http://www.w3.org/2001/04/xmlenc#">{entries}</encryption>',
        )
    return path


def _events_until_finished(sidecar: SidecarProcess) -> list[dict[str, Any]]:
    events = [sidecar.receive()]
    while events[-1]["type"] != "finished":
        events.append(sidecar.receive())
    return events


def test_sidecar_converts_an_epub_whose_only_encryption_is_font_obfuscation(tmp_path, tools):
    source = _epub(
        tmp_path / "fonts.epub",
        (ADOBE_FONTS, "fonts/00002.ttf"),
        (IDPF_FONTS, "OEBPS/fonts/Body%20Font.otf"),
    )
    output = tmp_path / "fonts-tf"
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-fonts", source, output))
    accepted = sidecar.receive()
    assert accepted["type"] == "accepted"

    events = _events_until_finished(sidecar)
    diagnostics = [event for event in events if event["type"] == "diagnostic"]
    assert diagnostics == [
        {
            "protocol": 1,
            "job_id": accepted["job_id"],
            "type": "diagnostic",
            "severity": "warning",
            "code": "EPUB_FONT_OBFUSCATION",
            "message": "Embedded fonts are obfuscated; conversion does not use them",
            "location": {"member": "META-INF/encryption.xml"},
        }
    ]
    assert [event["phase"] for event in events if event["type"] == "progress"] == [
        "validating",
        "converting",
        "finalizing",
    ]
    assert events[-1]["outcome"] == "succeeded"
    assert events[-1]["outputs"] == [{"kind": "tf_bundle", "path": str(output)}]
    assert (output / "sources" / "original.epub").read_bytes() == source.read_bytes()
    sidecar.finish()


@pytest.mark.parametrize("repair", [False, True])
def test_sidecar_blocks_an_encrypted_chapter_and_says_why(tmp_path, tools, monkeypatch, repair):
    log = tmp_path / "tools.log"
    monkeypatch.setenv("FAKE_TOOL_LOG", str(log))
    source = _epub(
        tmp_path / "locked.epub",
        (ADOBE_FONTS, "fonts/00002.ttf"),
        (AES, "OEBPS/chapter.xhtml"),
    )
    output = tmp_path / "locked-tf"
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-locked", source, output, repair=repair))
    accepted = sidecar.receive()
    assert accepted["type"] == "accepted"

    events = _events_until_finished(sidecar)
    diagnostics = [event for event in events if event["type"] == "diagnostic"]
    assert [(event["severity"], event["code"]) for event in diagnostics] == [
        ("error", "EPUB_ENCRYPTED")
    ]
    finished = events[-1]
    assert finished["outcome"] == "failed"
    assert finished["outputs"] == []
    assert finished["error"] == {
        "code": "encrypted_epub",
        "message": "This EPUB is encrypted (DRM-protected), so its text can't be converted.",
    }
    # Repair cannot help, so the exporter never runs.
    assert [call[0] for call in _tool_calls(log)] == ["corpora-epub-check"]
    assert not output.exists()
    assert not Path(accepted["staging_path"]).exists()
    sidecar.finish()


def test_convert_epub_human_command_explains_an_encrypted_epub(
    tmp_path, tools, monkeypatch, capsys
):
    source = _epub(tmp_path / "locked.epub", (AES, "OEBPS/chapter.xhtml"))
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", str(tools[0]))
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(tools[1]))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))

    assert main(["convert", str(source), "--output", str(tmp_path / "out")]) == 1
    captured = capsys.readouterr()
    assert "EPUB_ENCRYPTED" in captured.err
    assert "This EPUB is encrypted (DRM-protected)" in captured.err
    assert not (tmp_path / "out").exists()


def test_sidecar_cancels_and_reaps_the_converter_tree_before_terminal_event(tmp_path, tools):
    source = tmp_path / "slow.epub"
    source.write_bytes(b"slow EPUB")
    output = tmp_path / "slow-tf"
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-slow", source, output))
    accepted = sidecar.receive()
    assert sidecar.receive()["phase"] == "validating"

    sidecar.send(
        {"protocol": 1, "type": "cancel", "request_id": "cancel-slow", "job_id": accepted["job_id"]}
    )
    ack = sidecar.receive()
    terminal = sidecar.receive()
    assert ack["type"] == "cancel_ack" and ack["status"] == "requested"
    assert terminal["type"] == "finished" and terminal["outcome"] == "cancelled"
    assert terminal["outputs"] == []
    assert not output.exists()
    assert not Path(accepted["staging_path"]).exists()
    sidecar.finish()


def test_sidecar_escalates_cancellation_when_checker_ignores_sigint(tmp_path, tools):
    source = tmp_path / "ignore.epub"
    source.write_bytes(b"ignore SIGINT")
    output = tmp_path / "ignored-cancel"
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-ignore", source, output))
    accepted = sidecar.receive()
    assert sidecar.receive()["phase"] == "validating"
    marker = Path(accepted["staging_path"]) / "source.ready"
    deadline = time.monotonic() + 3
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert marker.exists()

    sidecar.send(
        {
            "protocol": 1,
            "type": "cancel",
            "request_id": "cancel-ignore",
            "job_id": accepted["job_id"],
        }
    )
    assert sidecar.receive()["type"] == "cancel_ack"
    finished = sidecar.receive(timeout=10)
    assert finished["type"] == "finished"
    assert finished["outcome"] == "cancelled"
    assert not Path(accepted["staging_path"]).exists()
    sidecar.finish()


def _process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@pytest.mark.parametrize("tool", ["checker", "converter"])
def test_interrupted_worker_reaps_its_own_tool(tmp_path, tools, tool):
    # Run the worker without the sidecar's fallback supervisor. A cancelled
    # worker must collect its immediate child, even if the child ignores TERM.
    checker, converter = tools
    stubborn = checker if tool == "checker" else converter
    _script(
        stubborn,
        "import os, pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "marker = pathlib.Path(sys.argv[1]).with_suffix('.pid')\n"
        "tmp = marker.with_suffix('.tmp')\n"
        "tmp.write_text(str(os.getpid()))\n"
        "tmp.replace(marker)\n"
        "time.sleep(60)\n",
    )
    source = tmp_path / "book.epub"
    source.write_bytes(b"valid")
    worker = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "corpora_cli.conversion.worker",
            "--source",
            str(source),
            "--output",
            str(tmp_path / "bundle"),
            "--checker",
            str(checker),
            "--converter",
            str(converter),
            "--segmenter",
            str(converter),
            "--max-slots",
            "100",
        ],
        start_new_session=True,
        stdout=subprocess.PIPE,
    )
    try:
        pid_file = source.with_suffix(".pid")
        deadline = time.monotonic() + 5
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        pid = int(pid_file.read_text())
        os.killpg(worker.pid, signal.SIGINT)
        stdout, _ = worker.communicate(timeout=8)
        assert worker.returncode == 0
        assert json.loads(stdout.splitlines()[-1]) == {
            "type": "worker_result",
            "outcome": "cancelled",
        }
        assert not _process_exists(pid)
    finally:
        if worker.poll() is None:
            os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()


def test_sidecar_stops_descendants_that_ignore_sigterm_before_reporting_cancelled(tmp_path, tools):
    source = tmp_path / "stubborn.epub"
    source.write_bytes(b"stubborn checker")
    output = tmp_path / "stubborn-cancel"
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-stubborn", source, output))
    accepted = sidecar.receive()
    assert sidecar.receive()["phase"] == "validating"
    stage = Path(accepted["staging_path"])
    deadline = time.monotonic() + 3
    while not (stage / "source.ready").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert (stage / "source.ready").exists()
    checker_pid = int((stage / "source.pid").read_text())

    sidecar.send(
        {
            "protocol": 1,
            "type": "cancel",
            "request_id": "cancel-stubborn",
            "job_id": accepted["job_id"],
        }
    )
    assert sidecar.receive()["type"] == "cancel_ack"
    finished = sidecar.receive(timeout=15)
    assert finished["type"] == "finished"
    assert finished["outcome"] == "cancelled"
    # The terminal event promises the whole worker tree has stopped.
    assert not _process_exists(checker_pid)
    assert not stage.exists()
    sidecar.finish()


def test_sidecar_cancels_and_reaps_when_client_closes_stdout(tmp_path, tools):
    source = tmp_path / "closed-pipe.epub"
    source.write_bytes(b"slow converter")
    sidecar = SidecarProcess(tmp_path, tools)
    assert sidecar.process.stdout is not None
    sidecar.process.stdout.close()

    sidecar.send(_start("closed-output", source, tmp_path / "closed-output"))
    assert sidecar.process.stdin is not None
    sidecar.process.stdin.close()
    sidecar.process.wait(timeout=10)
    assert sidecar.process.returncode == 1
    assert not list(tmp_path.glob(".corpora-sidecar-*"))


def test_sidecar_does_not_advertise_or_start_without_both_core_tools(tmp_path):
    source = tmp_path / "book.epub"
    source.write_bytes(b"valid")
    sidecar = SidecarProcess(tmp_path, None)
    assert sidecar.ready["capabilities"] == []
    sidecar.send(_start("start-no-runtime", source, tmp_path / "book-tf"))
    error = sidecar.receive()
    assert error["type"] == "error"
    assert error["code"] == "runtime_unavailable"
    sidecar.finish()


def test_sidecar_reports_unknown_fields_and_closes_on_reused_request_id(tmp_path, tools):
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send({"protocol": 1, "type": "mystery", "request_id": "same", "extra": True})
    error = sidecar.receive()
    assert error["type"] == "error" and error["code"] == "unknown_field"

    sidecar.send({"protocol": 1, "type": "unknown", "request_id": "same"})
    protocol_error = sidecar.receive()
    assert protocol_error["type"] == "protocol_error"
    assert protocol_error["code"] == "duplicate_request_id"
    sidecar.finish()


def test_sidecar_rejects_existing_destinations_without_overwriting(tmp_path, tools):
    source = tmp_path / "book.epub"
    source.write_bytes(b"valid")
    output = tmp_path / "existing"
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("keep me")
    sidecar = SidecarProcess(tmp_path, tools)
    sidecar.send(_start("start-existing", source, output))
    error = sidecar.receive()
    assert error["type"] == "error" and error["code"] == "output_exists"
    assert marker.read_text() == "keep me"
    sidecar.finish()


def test_convert_epub_human_command_uses_the_same_job_pipeline(
    tmp_path, tools, monkeypatch, capsys
):
    source = tmp_path / "human.epub"
    source.write_bytes(b"valid EPUB")
    output = tmp_path / "human-tf"
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", str(tools[0]))
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(tools[1]))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))

    assert main(["convert", str(source), "--output", str(output)]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == str(output)
    assert "validating: Checking the EPUB" in captured.err
    assert "finalizing: Publishing the bundle" in captured.err
    assert output.is_dir()


@pytest.mark.parametrize(
    ("args", "expected"), [([], "8000000"), (["--max-slots", "20000000"], "20000000")]
)
def test_convert_epub_passes_its_slot_limit_to_both_core_tools(
    tmp_path, tools, monkeypatch, args, expected
):
    log = tmp_path / "tools.log"
    monkeypatch.setenv("FAKE_TOOL_LOG", str(log))
    source = tmp_path / "long.epub"
    source.write_bytes(b"valid EPUB")
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", str(tools[0]))
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(tools[1]))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))

    assert main(["convert", str(source), "--output", str(tmp_path / "out"), *args]) == 0

    calls = _tool_calls(log)
    assert [call[0] for call in calls] == ["corpora-epub-check", "epub-to-tf"]
    _assert_limits(calls, expected)


def test_convert_epub_rejects_a_non_positive_slot_limit(tmp_path, tools, monkeypatch):
    source = tmp_path / "long.epub"
    source.write_bytes(b"valid EPUB")
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", str(tools[0]))
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(tools[1]))

    args = ["convert", str(source), "--output", str(tmp_path / "out"), "--max-slots", "0"]
    with pytest.raises(SystemExit) as excinfo:
        main(args)
    assert excinfo.value.code == 2
    assert not (tmp_path / "out").exists()


def test_one_shot_convert_shares_cli_work_and_resumes_durable_bundle(
    tools, tmp_path, monkeypatch, capsys
):
    import hashlib
    import io
    import zipfile
    from uuid import uuid4

    from corpora_cli.conversion import handoff

    checker, converter = tools
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", str(checker))
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(converter))
    monkeypatch.setenv("CORPORA_USER_TOKEN", "test-owner")
    source = tmp_path / "book.epub"
    source.write_bytes(b"EPUB fixture")
    output = tmp_path / "saved"
    job = str(uuid4())
    url = "https://api.example.test/v1/sidecar/epub/jobs/" + job
    stored = []
    receipt = {"status": "created"}

    def api(method, path, *, token=None, payload=None, file=None):
        if path.endswith("/me"):
            return {"user_id": "owner"}
        if file:
            assert token is None
            stored.append(file.read_bytes())
            return {}
        assert token == "test-owner"
        if path.endswith("/progress"):
            receipt.update(payload)
        elif path.endswith("/uploads"):
            receipt.update(bundle_bytes=payload["size"], bundle_sha256=payload["sha256"])
            return {"upload_id": "reserved", "upload_url": "https://storage.example.test/upload"}
        elif path.endswith("/complete"):
            receipt["status"] = "succeeded"
            raise handoff.RemoteError(503)  # Commit succeeded, its response was lost.
        else:
            assert path == url
        return receipt.copy()

    monkeypatch.setattr(handoff, "request", api)
    args = [
        "convert",
        str(source),
        "-o",
        str(output),
        "--job-id",
        job,
        "--api-url",
        "https://api.example.test",
    ]
    assert main(["sidecar", *args]) == 1
    frames = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [f["phase"] for f in frames if f["type"] == "progress"] == [
        "validating",
        "converting",
        "finalizing",
        "uploading",
    ]
    assert frames[-1]["type"] == "error" and all(f["job_id"] == job for f in frames)
    assert receipt["status"] == "succeeded"
    source.rename(tmp_path / "moved.epub")
    assert main(args) == 0
    assert capsys.readouterr().out.strip() == job
    assert main(["sidecar", *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert len(stored) == 1
    assert result["outputs"] == [
        {
            "kind": "tf_bundle",
            "bundle_url": url + "/bundle",
            "size": len(stored[0]),
            "sha256": hashlib.sha256(stored[0]).hexdigest(),
        }
    ]
    with zipfile.ZipFile(io.BytesIO(stored[0])) as archive:
        files = {
            p.relative_to(output).as_posix(): p.read_bytes()
            for p in output.rglob("*")
            if p.is_file()
        }
        assert {n: archive.read(n) for n in archive.namelist() if not n.endswith("/")} == files
        assert archive.read("sources/original.epub") == b"EPUB fixture"


def test_one_shot_offline_convert(tools, tmp_path, monkeypatch, capsys):
    checker, converter = tools
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", str(checker))
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", str(converter))
    monkeypatch.delenv("CORPORA_USER_TOKEN", raising=False)
    source = tmp_path / "book.epub"
    source.write_bytes(b"local EPUB")
    out = tmp_path / "local"
    assert main(["sidecar", "convert", str(source), "-o", str(out)]) == 0
    frames = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert frames[0]["type"] == "accepted" and frames[-1]["outcome"] == "succeeded"
    assert frames[-1]["outputs"] == [{"kind": "tf_bundle", "path": str(out)}]
    assert (out / "sources/original.epub").read_bytes() == source.read_bytes()


@pytest.mark.parametrize(
    ("fmt", "expected"), [("pdf", ["--", "--max-pages", str(sys.maxsize)]), ("tei", [])]
)
def test_local_archive_lifts_the_pdf_page_limit(tmp_path, monkeypatch, fmt, expected):
    from corpora_cli.sidecar.archive_worker import Job

    record = tmp_path / "argv.json"
    cli = _script(
        tmp_path / "corpora",
        f"import json, sys\nopen({str(record)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
    )
    monkeypatch.setenv("CORPORA_CLI_BIN", str(cli))
    source, bundle = tmp_path / f"book.{fmt}", tmp_path / "bundle"
    Job().convert_source(source, fmt, bundle)
    argv = json.loads(record.read_text())
    assert argv[:6] == ["convert", str(source), "-f", fmt, "-o", str(bundle)]
    assert argv[6:] == expected


def test_local_archive_reports_core_phases_as_sidecar_phases(capfd):
    from types import SimpleNamespace

    from corpora_cli.sidecar.archive_worker import Job

    job = Job()
    for operation, phase, check in [
        ("to_tei", "reading", None),
        ("to_tei", "segmenting", None),
        ("to_tei", "finalizing", None),
        ("build", "finalizing", "tf_load"),
    ]:
        job.report(SimpleNamespace(operation=operation, phase=phase, message="m", check=check))
    events = [json.loads(line) for line in capfd.readouterr().out.splitlines()]
    assert [e.get("phase") or e["code"] for e in events] == [
        "validating",
        "converting",
        "converting",
        "validation_check",
        "finalizing",
    ]


def test_local_archive_passes_the_segmenter_to_the_epub_worker(tmp_path, monkeypatch):
    from corpora_cli.sidecar.archive_worker import Job

    record = tmp_path / "argv.json"
    python = _script(
        tmp_path / "python",
        f"import json, sys\nopen({str(record)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
    )
    monkeypatch.setenv("CORPORA_CLI_PYTHON", str(python))
    monkeypatch.setenv("CORPORA_EPUB_CHECK_BIN", "/tools/corpora-epub-check")
    monkeypatch.setenv("CORPORA_EPUB_TO_TF_BIN", "/tools/epub-to-tf")
    monkeypatch.delenv("CORPORA_SEGMENT", raising=False)
    source, bundle = tmp_path / "book.epub", tmp_path / "bundle"
    with pytest.raises(FileNotFoundError, match="segmenter"):
        Job().convert_source(source, "epub", bundle)
    monkeypatch.setenv("CORPORA_SEGMENT", "/tools/corpora-segment")
    Job().convert_source(source, "epub", bundle)
    argv = json.loads(record.read_text())
    assert argv[argv.index("--segmenter") + 1] == "/tools/corpora-segment"


@pytest.mark.parametrize("fmt", ["epub", "tei"])
def test_local_archive_manifest_names_the_document_type_and_tei(tmp_path, monkeypatch, fmt):
    import hashlib
    from types import ModuleType, SimpleNamespace

    from corpora_cli.sidecar.archive_worker import Job

    # Core's document types, as Core's Python would provide them.
    doctype = ModuleType("tei_to_tf.doctype")
    doctype.lookup = lambda kind, version: SimpleNamespace(slot="word")
    monkeypatch.setitem(sys.modules, "tei_to_tf", ModuleType("tei_to_tf"))
    monkeypatch.setitem(sys.modules, "tei_to_tf.doctype", doctype)
    source, bundle = tmp_path / f"book.{fmt}", tmp_path / "bundle"
    source.write_bytes(b"source bytes")
    root = bundle / "tei-to-tf" / "tf"
    root.mkdir(parents=True)
    (root.parent / "manifest.json").write_text(
        json.dumps({"document_type": {"id": "book", "version": 1}})
    )
    (bundle / "document.tei.xml").write_bytes(b"built TEI")

    manifest, history = Job().describe_archive(source, fmt, bundle, root)

    tei = b"source bytes" if fmt == "tei" else b"built TEI"
    assert manifest["format"] == "corpus"
    assert manifest["name"] == "book"
    assert (manifest["document_type"], manifest["document_type_version"]) == ("book", 1)
    assert manifest["slot_type"] == "word"
    assert manifest["source_format"] == fmt
    assert manifest["source_sha256"] == hashlib.sha256(b"source bytes").hexdigest()
    assert manifest["tei_sha256"] == hashlib.sha256(tei).hexdigest()
    assert [entry["action"] for entry in history] == ["built"]
    assert history[0]["tei_sha256"] == manifest["tei_sha256"]
    assert history[0]["tei_edited"] is False


def test_local_archive_jobs_share_one_service(tmp_path, monkeypatch):
    # A protocol worker double checks publication and service reuse independently of Core.
    worker = _script(
        tmp_path / "core-python",
        """#!/usr/bin/env python3
import json
from pathlib import Path
Path("finished.corpus").write_bytes(b"validated fixture")
print(json.dumps({"type":"worker_result","outcome":"succeeded"}))
""",
    )
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(worker))
    service = SidecarProcess(tmp_path, None)
    assert "source_to_corpus" in service.ready["capabilities"]
    for index in range(2):
        source = tmp_path / "notes.md"
        source.write_text("A note")
        output = tmp_path / f"{index}.corpus"
        request = _start(f"archive-{index}", source, output, options={})
        request["operation"] = "source_to_corpus"
        service.send(request)
        assert service.receive()["type"] == "accepted"
        terminal = _run_to_finish(service)
        assert terminal["outputs"] == [{"kind": "corpus", "path": str(output)}]
        assert output.read_bytes() == b"validated fixture"
    service.finish()


def test_corpus_queries_reuse_one_reader_and_answer_in_order(tmp_path, monkeypatch):
    # A reader double counts how often it starts and echoes each query back.
    starts = tmp_path / "starts"
    reader = _script(
        tmp_path / "core-python",
        f"""import json, sys
with open({str(starts)!r}, "a") as log:
    log.write("start\\n")
for line in sys.stdin:
    request = json.loads(line)
    if request["query"]["op"] == "node":
        error = {{"code": "invalid_query", "message": "No such node."}}
        print(json.dumps({{"error": error}}), flush=True)
    else:
        print(json.dumps({{"result": {{"echo": request}}}}), flush=True)
""",
    )
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(reader))
    sidecar = SidecarProcess(tmp_path, None)
    assert "corpus_query" in sidecar.ready["capabilities"]
    archive = str(tmp_path / "book.corpus")

    sidecar.send(
        {
            "protocol": 1,
            "type": "query",
            "request_id": "q-1",
            "corpus": {"path": archive},
            "query": {"op": "overview"},
        }
    )
    sidecar.send(
        {
            "protocol": 1,
            "type": "query",
            "request_id": "q-2",
            "corpus": {"path": archive},
            "query": {"op": "node", "node": 0},
        }
    )
    first, second = sidecar.receive(), sidecar.receive()

    assert first == {
        "protocol": 1,
        "type": "query_result",
        "request_id": "q-1",
        "result": {"echo": {"corpus": archive, "query": {"op": "overview"}}},
    }
    assert second == {
        "protocol": 1,
        "type": "error",
        "request_id": "q-2",
        "code": "invalid_query",
        "message": "No such node.",
    }
    sidecar.finish()
    assert starts.read_text() == "start\n"


@pytest.mark.parametrize(
    ("corpus", "query", "code"),
    [
        ({"path": "relative.corpus"}, {"op": "overview"}, "invalid_input"),
        ({"path": "/books/book.epub"}, {"op": "overview"}, "invalid_input"),
        ({"path": "/books/book.corpus"}, {"op": "delete"}, "invalid_query"),
        ({"path": "/books/book.corpus"}, {"op": []}, "invalid_query"),
        ({"path": "/books/book.corpus"}, {"op": {}}, "invalid_query"),
        ({"path": "/books/book.corpus"}, [], "invalid_query"),
    ],
)
def test_corpus_queries_reject_bad_requests(tmp_path, monkeypatch, corpus, query, code):
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(_script(tmp_path / "core-python", "")))
    sidecar = SidecarProcess(tmp_path, None)

    sidecar.send(
        {"protocol": 1, "type": "query", "request_id": "q-1", "corpus": corpus, "query": query}
    )

    error = sidecar.receive()
    assert (error["type"], error["request_id"], error["code"]) == ("error", "q-1", code)
    sidecar.finish()


def _reader(tmp_path, monkeypatch, body: str) -> None:
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(_script(tmp_path / "core-python", body)))


def _query(request_id: str, path: Path, op: str = "overview") -> dict[str, Any]:
    return {
        "protocol": 1,
        "type": "query",
        "request_id": request_id,
        "corpus": {"path": str(path)},
        "query": {"op": op},
    }


def test_an_oversized_answer_is_refused_and_the_reader_keeps_answering(tmp_path, monkeypatch):
    _reader(
        tmp_path,
        monkeypatch,
        """import json, sys
for line in sys.stdin:
    big = json.loads(line)["query"]["op"] == "node"
    print(json.dumps({"result": {"text": "x" * (2_000_000 if big else 1)}}), flush=True)
""",
    )
    sidecar = SidecarProcess(tmp_path, None)
    archive = tmp_path / "book.corpus"

    sidecar.send(_query("q-1", archive, "node"))
    sidecar.send(_query("q-2", archive))

    refused, answered = sidecar.receive(), sidecar.receive()
    assert (refused["type"], refused["code"]) == ("error", "result_too_large")
    assert answered == {
        "protocol": 1,
        "type": "query_result",
        "request_id": "q-2",
        "result": {"text": "x"},
    }
    sidecar.finish()


def test_the_sidecar_exits_promptly_while_a_query_is_still_loading(tmp_path, monkeypatch):
    _reader(tmp_path, monkeypatch, "import sys, time\nsys.stdin.readline()\ntime.sleep(600)\n")
    sidecar = SidecarProcess(tmp_path, None)
    sidecar.send(_query("q-1", tmp_path / "book.corpus"))
    time.sleep(0.5)

    started = time.monotonic()
    sidecar.finish()

    assert time.monotonic() - started < 5


def _archive_start(request_id: str, operation: str, source: Path, output: Path, **options):
    request = _start(request_id, source, output, options=options)
    request["operation"] = operation
    return request


def test_the_reviewed_route_publishes_a_tei_folder(tmp_path, monkeypatch):
    # A worker double records its arguments and writes Core's TEI folder layout.
    argv = tmp_path / "argv.json"
    worker = _script(
        tmp_path / "core-python",
        f"""import json, sys
from pathlib import Path
open({str(argv)!r}, "w").write(json.dumps(sys.argv[1:]))
folder = Path("tei-output")
folder.mkdir()
for name in ("text.xml", "report.json", "detection.json"):
    (folder / name).write_text(name)
print(json.dumps({{"type": "diagnostic", "severity": "warning", "code": "page_legibility",
    "message": "Page 3: 73%.", "stage": "legibility", "page": 3,
    "suggestion": "Rescan page 3."}}))
print(json.dumps({{"type":"worker_result","outcome":"succeeded"}}))
""",
    )
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(worker))
    sidecar = SidecarProcess(tmp_path, None)
    assert {"source_to_tei", "tei_to_corpus"} <= set(sidecar.ready["capabilities"])
    source = tmp_path / "notes.md"
    source.write_text("A note")
    output = tmp_path / "notes-tei"

    sidecar.send(_archive_start("tei-1", "source_to_tei", source, output))
    assert sidecar.receive()["type"] == "accepted"
    events = _events_until_finished(sidecar)

    diagnostic = next(event for event in events if event["type"] == "diagnostic")
    assert (diagnostic["page"], diagnostic["stage"]) == (3, "legibility")
    assert diagnostic["suggestion"] == "Rescan page 3."
    assert events[-1]["outputs"] == [{"kind": "tei_folder", "path": str(output)}]
    assert sorted(path.name for path in output.iterdir()) == [
        "detection.json",
        "report.json",
        "text.xml",
    ]
    assert json.loads(argv.read_text())[-1] == "tei"
    assert not list(tmp_path.glob(".corpora-sidecar-*"))
    sidecar.finish()


def test_the_reviewed_route_refuses_a_corpus_name_for_the_tei(tmp_path, monkeypatch):
    monkeypatch.setenv("CORPORA_CORE_PYTHON", sys.executable)
    sidecar = SidecarProcess(tmp_path, None)
    source = tmp_path / "notes.md"
    source.write_text("A note")
    sidecar.send(_archive_start("tei-1", "source_to_tei", source, tmp_path / "notes.corpus"))
    assert sidecar.receive()["code"] == "invalid_output"
    sidecar.finish()


@pytest.mark.parametrize(
    ("options", "name"),
    [({}, "text.xml"), ({"expected_tei_sha256": "ABC"}, "text.xml"), ({"x": 1}, "text.xml")],
)
def test_building_a_corpus_needs_the_validated_tei_sha256(tmp_path, monkeypatch, options, name):
    monkeypatch.setenv("CORPORA_CORE_PYTHON", sys.executable)
    sidecar = SidecarProcess(tmp_path, None)
    folder = tmp_path / "tei"
    folder.mkdir()
    (folder / name).write_text("<TEI/>")
    sidecar.send(
        _archive_start("build-1", "tei_to_corpus", folder / name, tmp_path / "a.corpus", **options)
    )
    assert sidecar.receive()["code"] == "invalid_options"
    sidecar.finish()


def test_building_a_corpus_takes_only_the_text_of_a_tei_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("CORPORA_CORE_PYTHON", sys.executable)
    sidecar = SidecarProcess(tmp_path, None)
    source = tmp_path / "book.xml"
    source.write_text("<TEI/>")
    request = _archive_start(
        "build-1", "tei_to_corpus", source, tmp_path / "a.corpus", expected_tei_sha256="0" * 64
    )
    sidecar.send(request)
    assert sidecar.receive()["code"] == "invalid_input"
    sidecar.finish()


def test_a_refused_build_reports_its_code(tmp_path, monkeypatch):
    argv = tmp_path / "argv.json"
    worker = _script(
        tmp_path / "core-python",
        f"""import json, sys
open({str(argv)!r}, "w").write(json.dumps(sys.argv[1:]))
print(json.dumps({{"type":"worker_result","outcome":"failed","code":"tei_not_validated",
    "message":"The TEI changed after it was validated."}}))
sys.exit(1)
""",
    )
    monkeypatch.setenv("CORPORA_CORE_PYTHON", str(worker))
    sidecar = SidecarProcess(tmp_path, None)
    folder = tmp_path / "tei"
    folder.mkdir()
    (folder / "text.xml").write_text("<TEI/>")
    sha = "a" * 64
    sidecar.send(
        _archive_start(
            "build-1",
            "tei_to_corpus",
            folder / "text.xml",
            tmp_path / "a.corpus",
            expected_tei_sha256=sha,
        )
    )
    assert sidecar.receive()["type"] == "accepted"
    terminal = _run_to_finish(sidecar)
    assert terminal["outcome"] == "failed"
    assert terminal["error"]["code"] == "tei_not_validated"
    assert json.loads(argv.read_text())[-2:] == ["build", sha]
    assert not (tmp_path / "a.corpus").exists()
    sidecar.finish()


def test_the_worker_refuses_a_tei_that_changed_since_validation(tmp_path, monkeypatch):
    import hashlib

    from corpora_cli.sidecar.archive_worker import Job, RefusedError

    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "text.xml").write_bytes(b"<TEI>edited</TEI>")
    (folder / "report.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    validated = hashlib.sha256(b"<TEI>reviewed</TEI>").hexdigest()
    with pytest.raises(RefusedError) as refused:
        Job().run_build(folder / "text.xml", validated)
    assert refused.value.code == "tei_not_validated"


def test_a_pdf_report_becomes_gate_page_and_issue_diagnostics(capfd):
    from corpora_cli.sidecar.archive_worker import Job

    findings: list[dict[str, Any]] = []
    Job().forward_pdf_report(
        {
            "pages": 3,
            "gate": {
                "min_score": 0.95,
                "score": 0.9374,
                "passed": False,
                "pages": [
                    {"page": 1, "method": "text_layer", "score": 0.99},
                    {"page": 3, "method": "text_layer", "score": 0.73},
                ],
                "diagnosis": ["Page 3: text layer agrees with page OCR at 73%. Compare it."],
            },
            "issues": [
                {
                    "code": "visual_semantics_unverified",
                    "severity": "warning",
                    "stage": "extraction",
                    "page": 1,
                    "message": "image on page 1",
                    "suggestion": None,
                }
            ],
        },
        findings,
    )
    events = [json.loads(line) for line in capfd.readouterr().out.splitlines()]
    assert [(e["code"], e["severity"]) for e in events] == [
        ("legibility_gate", "error"),
        ("page_legibility", "warning"),
        ("visual_semantics_unverified", "warning"),
    ]
    assert events[0]["message"].startswith("Legibility 93.74%: below the 95% gate")
    assert events[1]["page"] == 3
    assert events[1]["suggestion"].startswith("Page 3: text layer agrees")
    assert "suggestion" not in events[2]
    assert [f["code"] for f in findings] == ["page_legibility", "visual_semantics_unverified"]
