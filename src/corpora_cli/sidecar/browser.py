"""Corpus queries: one persistent Core reader keeps the last opened archive loaded.

The reader is Core's `python -m corpus_validate.browse CACHE_DIR`, run with Core's
Python. This module only checks requests, keeps them in order and frames answers.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from corpora_cli.validation.core import discover_core_python

from .framing import PROTOCOL, _encode
from .models import JobError

OPERATIONS = {"overview", "children", "text", "node", "nodes", "feature"}


class CorpusBrowser:
    """Answer `query` requests in order, off the protocol loop.

    Loading an archive takes seconds, so a worker thread asks the worker process and
    puts each answer on the shared event queue the server drains.
    """

    def __init__(self, events: queue.SimpleQueue[dict[str, Any]]) -> None:
        self.events = events
        self.requests: queue.SimpleQueue[tuple[str, str, dict[str, Any]] | None] = (
            queue.SimpleQueue()
        )
        self.process: subprocess.Popen[bytes] | None = None
        self.thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return discover_core_python() is not None

    def query(self, request_id: str, corpus: object, query: object) -> None:
        if not isinstance(corpus, dict) or set(corpus) != {"path"}:
            raise JobError("invalid_input", "corpus must contain only an absolute archive path.")
        path = corpus["path"]
        if not isinstance(path, str) or not os.path.isabs(path) or not path.endswith(".corpus"):
            raise JobError("invalid_input", "corpus must be an absolute .corpus path.")
        op = query.get("op") if isinstance(query, dict) else None
        if not isinstance(op, str) or op not in OPERATIONS:
            raise JobError(
                "invalid_query", "query.op must be one of: " + ", ".join(sorted(OPERATIONS)) + "."
            )
        if not self.available:
            raise JobError(
                "runtime_unavailable",
                "Install the Core validator or configure CORPORA_CORE_PYTHON.",
            )
        self.requests.put((request_id, path, query))
        if self.thread is None:
            self.thread = threading.Thread(target=self._serve, name="corpus-browser", daemon=True)
            self.thread.start()

    def close(self) -> None:
        if self.thread is not None:
            self.requests.put(None)
        process, self.process = self.process, None
        if process is not None:
            # Stop the reader first: the browser thread may be blocked reading its
            # answer, and only the reader's exit ends that read.
            _stop(process)
        if self.thread is not None:
            self.thread.join(timeout=2)

    def _serve(self) -> None:
        while (item := self.requests.get()) is not None:
            request_id, path, query = item
            try:
                reply = self._ask({"corpus": path, "query": query})
            except OSError as error:
                reply = {"error": {"code": "query_failed", "message": str(error)}}
            if "result" in reply:
                event = {
                    "protocol": PROTOCOL,
                    "type": "query_result",
                    "request_id": request_id,
                    "result": reply["result"],
                }
                try:
                    _encode(event)
                except JobError:
                    reply = {
                        "error": {
                            "code": "result_too_large",
                            "message": "The answer exceeds the 1 MiB frame. Ask for less.",
                        }
                    }
            if "error" in reply:
                error = reply["error"]
                event = {
                    "protocol": PROTOCOL,
                    "type": "error",
                    "request_id": request_id,
                    "code": str(error.get("code", "query_failed")),
                    "message": str(error.get("message", "The query failed."))[:1600],
                }
            self.events.put(event)

    def _ask(self, request: dict[str, Any]) -> dict[str, Any]:
        process = self.process
        if process is None or process.poll() is not None:
            process = self.process = self._spawn()
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(json.dumps(request).encode() + b"\n")
        process.stdin.flush()
        line = process.stdout.readline()
        if not line:
            self.process = None
            _stop(process)
            return {
                "error": {
                    "code": "query_failed",
                    "message": "The corpus reader stopped. Check the Core installation and retry.",
                }
            }
        reply = json.loads(line)
        return reply if isinstance(reply, dict) else {"error": {"message": "Malformed answer."}}

    @staticmethod
    def _spawn() -> subprocess.Popen[bytes]:
        python = discover_core_python()
        if python is None:
            raise OSError("Install the Core validator or configure CORPORA_CORE_PYTHON.")
        environment = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "CORPORA_USER_TOKEN"):
            environment.pop(key, None)
        cache = Path(tempfile.gettempdir()) / "corpus-browser"
        return subprocess.Popen(
            [str(python), "-I", "-m", "corpus_validate.browse", str(cache)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=environment,
        )


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End the reader, then close our end of its pipes. Safe to call twice."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    for stream in (process.stdin, process.stdout):
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass
