from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import selectors
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, BinaryIO

from corpora_cli.conversion.runtime import DEFAULT_MAX_SLOTS

from .browser import CorpusBrowser
from .framing import MAX_FRAME_BYTES, PROTOCOL, _encode
from .jobs import ARCHIVE_OPERATIONS, DOCUMENT_TYPES, EpubJobManager
from .models import JobError

REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
SHA256 = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
# The options each operation takes.
OPTIONS = {
    "epub_to_tf": {"repair", "max_slots"},
    "detect": set(),
    "source_to_corpus": {"document_type"},
    "source_to_tei": {"document_type"},
    "tei_to_corpus": {"expected_tei_sha256"},
}


class ProtocolViolationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(request_id: str, code: str, message: str) -> dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "type": "error",
        "request_id": request_id,
        "code": code,
        "message": message,
    }


def _protocol_error(code: str, message: str) -> dict[str, Any]:
    return {"protocol": PROTOCOL, "type": "protocol_error", "code": code, "message": message}


def _silence_closed_output(stream: BinaryIO) -> None:
    """Keep Python's shutdown flush from retrying a failed protocol pipe."""
    try:
        stream_fd = stream.fileno()
        null_fd = os.open(os.devnull, os.O_WRONLY)
    except (AttributeError, OSError, ValueError):
        return
    try:
        os.dup2(null_fd, stream_fd)
    except OSError:
        pass
    finally:
        os.close(null_fd)


def _remove_cache(cache: Path) -> bool:
    """Remove the text kept of the PDFs, and say where it is when that fails."""
    try:
        shutil.rmtree(cache)
    except OSError as error:
        print(
            f"Could not remove {cache} ({error.strerror}). It holds text of the PDFs that were "
            "read; remove it by hand.",
            file=sys.stderr,
        )
        return False
    return True


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _reject_json_constant(_value: str) -> None:
    raise ValueError("invalid JSON constant")


def _validate_request_id(value: object, seen: set[str]) -> str:
    if not isinstance(value, str) or REQUEST_ID.fullmatch(value) is None:
        raise ProtocolViolationError("invalid_request_id", "A valid unique request_id is required.")
    if value in seen:
        raise ProtocolViolationError("duplicate_request_id", "request_id values cannot be reused.")
    seen.add(value)
    return value


def _check_fields(message: dict[str, Any], allowed: set[str], request_id: str) -> None:
    del request_id
    if set(message) - ({"protocol", "type", "request_id"} | allowed):
        raise JobError("unknown_field", "The request contains an unknown field.")


def _handle_request(
    message: object,
    seen: set[str],
    manager: EpubJobManager,
    write: Any,
    browser: CorpusBrowser | None = None,
) -> bool:
    if not isinstance(message, dict):
        raise ProtocolViolationError("invalid_request", "A request must be a JSON object.")
    if type(message.get("protocol")) is not int or message.get("protocol") != PROTOCOL:
        raise ProtocolViolationError("incompatible_protocol", "Protocol version 1 is required.")
    request_id = _validate_request_id(message.get("request_id"), seen)
    message_type = message.get("type")
    if message_type == "start":
        try:
            _check_fields(
                message,
                {"operation", "input", "output", "options"},
                request_id,
            )
            operation = message.get("operation")
            archive = operation in ARCHIVE_OPERATIONS
            if not isinstance(operation, str) or operation not in OPTIONS:
                raise JobError(
                    "unsupported_operation", "This sidecar does not support that operation."
                )
            source = message.get("input")
            output = message.get("output")
            options = message.get("options", {})
            if not isinstance(source, dict) or set(source) != {"path"}:
                raise JobError(
                    "invalid_input", "Input must contain only an absolute local file path."
                )
            if operation == "detect":
                if output is not None:
                    raise JobError("invalid_output", "detect writes nothing; send no output.")
                output = {}
            elif not isinstance(output, dict) or set(output) != {"path"}:
                raise JobError(
                    "invalid_output", "Output must contain only an absolute local directory path."
                )
            if not isinstance(options, dict) or set(options) - OPTIONS[operation]:
                raise JobError(
                    "invalid_options", "The request contains unsupported conversion options."
                )
            expected = options.get("expected_tei_sha256")
            if operation == "tei_to_corpus" and (
                not isinstance(expected, str) or not SHA256.fullmatch(expected)
            ):
                raise JobError(
                    "invalid_options",
                    "Building a corpus needs expected_tei_sha256: the sha256 of the whole TEI "
                    "you validated, its files joined.",
                )
            document_type = options.get("document_type")
            if document_type is not None and document_type not in DOCUMENT_TYPES:
                raise JobError(
                    "invalid_options",
                    f"document_type must be one of {', '.join(DOCUMENT_TYPES)}.",
                )
            options = {} if archive else options
            repair = options.get("repair", False)
            if type(repair) is not bool:
                raise JobError("invalid_options", "The repair option must be a boolean.")
            max_slots = options.get("max_slots", DEFAULT_MAX_SLOTS)
            if type(max_slots) is not int or max_slots < 1:
                raise JobError(
                    "invalid_options", "The max_slots option must be a positive integer."
                )
            if archive:
                accepted = manager.start(
                    request_id,
                    source.get("path"),
                    output.get("path"),
                    False,
                    archive=True,
                    operation=operation,
                    expected_tei_sha256=expected,
                    document_type=document_type,
                )
            else:
                accepted = manager.start(
                    request_id, source.get("path"), output.get("path"), repair, max_slots
                )
        except JobError as error:
            write(_error(request_id, error.code, error.message))
            return False
        except OSError:
            write(
                _error(request_id, "job_start_failed", "The EPUB job could not be started safely.")
            )
            return False
        write(
            {
                "protocol": PROTOCOL,
                "type": "accepted",
                "request_id": request_id,
                **accepted,
            }
        )
        return False
    if message_type == "query" and browser is not None:
        try:
            _check_fields(message, {"corpus", "query"}, request_id)
            browser.query(request_id, message.get("corpus"), message.get("query"))
        except JobError as error:
            write(_error(request_id, error.code, error.message))
        return False
    if message_type == "cancel":
        try:
            _check_fields(message, {"job_id"}, request_id)
            job_id = message.get("job_id")
            if not isinstance(job_id, str) or not job_id:
                raise JobError("invalid_job_id", "A job_id is required.")
            if not manager.cancel(job_id):
                write(_error(request_id, "job_not_running", "The job is not running."))
                return False
        except JobError as error:
            write(_error(request_id, error.code, error.message))
            return False
        write(
            {
                "protocol": PROTOCOL,
                "type": "cancel_ack",
                "request_id": request_id,
                "job_id": job_id,
                "status": "requested",
            }
        )
        return False
    try:
        _check_fields(message, set(), request_id)
    except JobError as error:
        write(_error(request_id, error.code, error.message))
        return False
    write(_error(request_id, "unknown_message_type", "The request type is not supported."))
    return False


def serve(
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    manager: EpubJobManager | None = None,
) -> int:
    """Serve newline-delimited requests; stdout contains protocol messages only."""
    input_stream = stdin or sys.stdin.buffer
    output_stream = stdout or sys.stdout.buffer
    jobs = manager or EpubJobManager()
    browser = CorpusBrowser(jobs.events)
    input_fd = input_stream.fileno()
    selector = selectors.DefaultSelector()
    selector.register(input_fd, selectors.EVENT_READ)
    used_request_ids: set[str] = set()
    pending = bytearray()
    input_open = True
    close_after_drain = False

    def write(message: dict[str, Any]) -> None:
        frame = _encode(message)
        output_stream.write(frame)
        output_stream.flush()

    return_code = 0
    # Private to this user (0700), because it holds the text of the PDFs read since the start.
    # Without it a PDF is only read again, so the sidecar starts all the same.
    with contextlib.suppress(OSError):
        jobs.cache = Path(tempfile.mkdtemp(prefix="corpora-sidecar-cache-"))
    try:
        capabilities = jobs.capabilities
        if "source_to_corpus" in capabilities:
            capabilities = [*capabilities, "corpus_query"]
        write({"protocol": PROTOCOL, "type": "ready", "capabilities": capabilities})
        while True:
            while True:
                try:
                    event = jobs.events.get_nowait()
                except queue.Empty:
                    break
                write(event)

            if input_open:
                for _key, _mask in selector.select(timeout=0.05):
                    chunk = os.read(input_fd, 64 * 1024)
                    if not chunk:
                        input_open = False
                        if pending:
                            write(
                                _protocol_error(
                                    "invalid_frame", "A request frame must end with a newline."
                                )
                            )
                            close_after_drain = True
                        jobs.cancel_all()
                        break
                    pending.extend(chunk)
                    while True:
                        newline = pending.find(b"\n")
                        if newline < 0:
                            if len(pending) > MAX_FRAME_BYTES:
                                write(
                                    _protocol_error(
                                        "invalid_frame", "The request frame exceeds 1 MiB."
                                    )
                                )
                                pending.clear()
                                input_open = False
                                close_after_drain = True
                                jobs.cancel_all()
                            break
                        frame_length = newline + 1
                        if frame_length > MAX_FRAME_BYTES:
                            write(
                                _protocol_error("invalid_frame", "The request frame exceeds 1 MiB.")
                            )
                            pending.clear()
                            input_open = False
                            close_after_drain = True
                            jobs.cancel_all()
                            break
                        raw = bytes(pending[:newline])
                        del pending[:frame_length]
                        try:
                            message = json.loads(
                                raw,
                                object_pairs_hook=_unique_object,
                                parse_constant=_reject_json_constant,
                            )
                        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                            write(
                                _protocol_error(
                                    "invalid_json", "The request is not valid UTF-8 JSON."
                                )
                            )
                            input_open = False
                            close_after_drain = True
                            jobs.cancel_all()
                            break
                        try:
                            _handle_request(message, used_request_ids, jobs, write, browser)
                        except ProtocolViolationError as error:
                            write(_protocol_error(error.code, error.message))
                            input_open = False
                            close_after_drain = True
                            jobs.cancel_all()
                            break
                        except JobError as error:
                            write(_protocol_error(error.code, error.message))
                            input_open = False
                            close_after_drain = True
                            jobs.cancel_all()
                            break
                    if not input_open:
                        break

            if not input_open and jobs.active_count() == 0:
                while True:
                    try:
                        event = jobs.events.get_nowait()
                    except queue.Empty:
                        break
                    write(event)
                break
            if close_after_drain:
                jobs.cancel_all()
    except KeyboardInterrupt:
        return_code = 130
    except OSError:
        # A closed client pipe (or stdin transport failure) must not orphan
        # workers whose process groups outlive this sidecar.
        return_code = 1
        _silence_closed_output(output_stream)
    finally:
        browser.close()
        if jobs.active_count():
            jobs.cancel_all()
            while jobs.active_count():
                try:
                    event = jobs.events.get(timeout=0.05)
                except queue.Empty:
                    continue
                if return_code == 130:
                    try:
                        write(event)
                    except OSError:
                        return_code = 1
                        _silence_closed_output(output_stream)
        # Every job has ended, so nothing writes to it any more.
        if jobs.cache is not None and not _remove_cache(jobs.cache):
            return_code = return_code or 1
        selector.close()
    return return_code
