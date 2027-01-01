from __future__ import annotations

import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from corpora_cli.conversion.runtime import (
    DEFAULT_MAX_SLOTS,
    EpubRuntime,
    discover_epub_checker,
    discover_epub_runtime,
    discover_pdf_extractor,
    discover_segmenter,
)
from corpora_cli.tools import bundled_tool
from corpora_cli.validation.core import discover_core_python

from .framing import MAX_FRAME_BYTES, PROTOCOL, _encode
from .models import Job, JobError
from .processes import _stop_process_group
from .storage import (
    _publish_stage,
    _remove_stage,
    _reserve_output,
    _resolve_input,
    _resolve_output,
    _snapshot_source,
)

MAX_ACTIVE_JOBS = 2
# Core's conversion operations, which the local archive worker runs for every source
# format: propose a document type, one source straight to a corpus, or the reviewed
# route, source to TEI folder and then the validated TEI to a corpus.
ARCHIVE_OPERATIONS = ("detect", "source_to_corpus", "source_to_tei", "tei_to_corpus")
# Core's document types.
DOCUMENT_TYPES = ("book", "scripture", "document", "letter")
# Core's tools as its Python names them.
CORE_TOOLS = {
    "CORPORA_SEGMENT": discover_segmenter,
    "CORPORA_EPUB_CHECK": discover_epub_checker,
    "CORPORA_PDF_EXTRACT": discover_pdf_extractor,
}
# The worker reads the folder's name from here (`archive_worker.py` runs without this package).
CACHE_VARIABLE = "CORPORA_SIDECAR_CACHE"


class EpubJobManager:
    """Own destination reservations, child processes, and one terminal event per job."""

    def __init__(self, runtime: EpubRuntime | None = None) -> None:
        self.runtime = runtime if runtime is not None else discover_epub_runtime()
        self.events: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self.jobs: dict[str, Job] = {}
        # Where Core keeps what it read of a PDF, so that the job after `detect` does not
        # read it again. Whoever sets the folder removes it once no job runs.
        self.cache: Path | None = None
        self._lock = threading.Lock()

    @property
    def capabilities(self) -> list[str]:
        return (["epub_to_tf"] if self.runtime is not None else []) + (
            list(ARCHIVE_OPERATIONS) if discover_core_python() else []
        )

    def active_count(self) -> int:
        with self._lock:
            return sum(not job.finished for job in self.jobs.values())

    def start(
        self,
        request_id: str,
        source_value: object,
        output_value: object,
        repair: bool,
        max_slots: int = DEFAULT_MAX_SLOTS,
        *,
        archive: bool = False,
        operation: str = "source_to_corpus",
        expected_tei_sha256: str | None = None,
        document_type: str | None = None,
    ) -> dict[str, Any]:
        """Start one job. `archive` runs `operation` in the local archive worker:
        `source_to_corpus` and `tei_to_corpus` publish a new `.corpus` file,
        `source_to_tei` a new TEI folder. `detect` publishes nothing: its terminal
        event carries the `detection`."""
        if not archive and self.runtime is None:
            raise JobError(
                "runtime_unavailable",
                "The EPUB conversion tools (corpora-epub-check, epub-to-tf, corpora-segment) "
                "are not installed.",
            )
        if self.active_count() >= MAX_ACTIVE_JOBS:
            raise JobError(
                "too_many_jobs", "The maximum number of active EPUB jobs has been reached."
            )

        source = _resolve_input(source_value, bounded=not archive)
        tei_folder = archive and operation == "source_to_tei"
        if tei_folder and (
            not isinstance(output_value, str) or Path(output_value).suffix == ".corpus"
        ):
            raise JobError("invalid_output", "Choose a new folder for the TEI.")
        if (
            archive
            and operation in ("source_to_corpus", "tei_to_corpus")
            and (not isinstance(output_value, str) or Path(output_value).suffix != ".corpus")
        ):
            raise JobError("invalid_output", "Choose a new .corpus file.")
        if operation == "tei_to_corpus" and Path(str(source)).name != "text.xml":
            raise JobError("invalid_input", "Choose the text.xml of a TEI folder.")
        scratch: Path | None = None
        if archive and operation == "detect":
            scratch = Path(tempfile.mkdtemp(prefix="corpora-detect-")).resolve()
            output_value = str(scratch / "detection")
        output, parent_fd = _resolve_output(output_value, source)
        lock_fd = -1
        stage_path: Path | None = None
        stage_fd = -1
        process: subprocess.Popen[bytes] | None = None
        registered = False
        job_id = "job-" + uuid.uuid4().hex
        stage_name = ".corpora-sidecar-" + uuid.uuid4().hex
        try:
            if scratch is None:
                lock_fd = _reserve_output(output)
            if os.path.lexists(output):
                raise JobError("output_exists", "The output destination already exists.")
            os.mkdir(stage_name, 0o700, dir_fd=parent_fd)
            stage_path = output.parent / stage_name
            stage_fd = os.open(
                stage_name,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
            stage_info = os.fstat(stage_fd)
            if archive:
                python = discover_core_python()
                if python is None:
                    raise JobError(
                        "runtime_unavailable",
                        "Install the Core validator or configure CORPORA_CORE_PYTHON.",
                    )
                command = [
                    str(python),
                    "-I",
                    str(Path(__file__).with_name("archive_worker.py")),
                    operation,
                    str(source),
                ]
                argument = expected_tei_sha256 or document_type
                if argument is not None:
                    command.append(argument)
            else:
                assert self.runtime is not None
                _snapshot_source(source, stage_fd)
                bundle_path = stage_path / "bundle"
                command = [
                    sys.executable,
                    "-m",
                    "corpora_cli.conversion.worker",
                    "--source",
                    str(stage_path / "source.epub"),
                    "--output",
                    str(bundle_path),
                    "--checker",
                    str(self.runtime.checker),
                    "--converter",
                    str(self.runtime.converter),
                    "--segmenter",
                    str(self.runtime.segmenter),
                    "--max-slots",
                    str(max_slots),
                ]
                if repair:
                    command.append("--repair")
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            environment.pop("PYTHONHOME", None)
            environment.pop("CORPORA_USER_TOKEN", None)
            if archive:
                environment.setdefault(
                    "CORPORA_CLI_BIN",
                    str(bundled_tool("corpora") or Path(sys.executable).with_name("corpora")),
                )
                for variable, discover in CORE_TOOLS.items():
                    if (tool := discover()) is not None:
                        environment[variable] = str(tool)
                environment.pop(CACHE_VARIABLE, None)
                if self.cache is not None:
                    environment[CACHE_VARIABLE] = str(self.cache)
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=environment,
                cwd=stage_path if archive else None,
            )
            job = Job(
                job_id=job_id,
                request_id=request_id,
                output=output,
                stage_name=stage_name,
                stage_path=stage_path,
                stage_device=stage_info.st_dev,
                stage_inode=stage_info.st_ino,
                parent_fd=parent_fd,
                lock_fd=lock_fd,
                process=process,
                archive=archive,
                tei_folder=tei_folder,
                scratch=scratch,
            )
            with self._lock:
                self.jobs[job_id] = job
                registered = True
            threading.Thread(target=self._monitor, args=(job,), daemon=True).start()
            return {"job_id": job_id, "staging_path": str(stage_path)}
        except BaseException:
            if registered:
                with self._lock:
                    self.jobs.pop(job_id, None)
            if process is not None:
                self._stop_process(process)
            if stage_fd >= 0:
                os.close(stage_fd)
                stage_fd = -1
            if stage_path is not None and os.path.lexists(stage_path):
                shutil.rmtree(stage_path, ignore_errors=True)
            if lock_fd >= 0:
                os.close(lock_fd)
            os.close(parent_fd)
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            raise
        finally:
            if stage_fd >= 0:
                os.close(stage_fd)

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            return False
        with job.guard:
            if job.finished:
                return False
            if job.cancel_requested:
                return True
            job.cancel_requested = True
            try:
                os.killpg(job.process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
        threading.Thread(target=self._escalate_cancellation, args=(job,), daemon=True).start()
        return True

    def cancel_all(self) -> None:
        for job_id in list(self.jobs):
            self.cancel(job_id)

    @staticmethod
    def _escalate_cancellation(job: Job) -> None:
        """Bound cancellation when native converter code ignores SIGINT.

        Desktop clients give the sidecar about five seconds to drain on quit, so each
        wait stays short: the worker reaps its own child first (0.25 s twice).
        """
        try:
            job.process.wait(timeout=1)
            return
        except subprocess.TimeoutExpired:
            pass
        with job.guard:
            if job.finished:
                return
            try:
                os.killpg(job.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        try:
            job.process.wait(timeout=0.5)
            return
        except subprocess.TimeoutExpired:
            pass
        with job.guard:
            if job.finished:
                return
            try:
                os.killpg(job.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    @staticmethod
    def _stop_process(process: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(process.pid, signal.SIGINT)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            for signum in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, signum)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            process.wait()
        _stop_process_group(process.pid)

    def _monitor(self, job: Job) -> None:
        result: dict[str, Any] | None = None
        monitor_error: JobError | None = None
        stdout = job.process.stdout
        assert stdout is not None
        try:
            while True:
                line = stdout.readline(MAX_FRAME_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_FRAME_BYTES or not line.endswith(b"\n"):
                    monitor_error = JobError(
                        "worker_protocol_error", "The EPUB worker returned an invalid event."
                    )
                    self._stop_process(job.process)
                    break
                try:
                    event = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    monitor_error = JobError(
                        "worker_protocol_error", "The EPUB worker returned an invalid event."
                    )
                    self._stop_process(job.process)
                    break
                if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                    monitor_error = JobError(
                        "worker_protocol_error", "The EPUB worker returned an invalid event."
                    )
                    self._stop_process(job.process)
                    break
                event_type = event["type"]
                if event_type == "worker_result":
                    if result is not None or event.get("outcome") not in (
                        "succeeded",
                        "failed",
                        "cancelled",
                    ):
                        monitor_error = JobError(
                            "worker_protocol_error", "The EPUB worker returned an invalid result."
                        )
                        self._stop_process(job.process)
                        break
                    result = event
                    continue
                if result is not None or event_type not in ("progress", "diagnostic"):
                    monitor_error = JobError(
                        "worker_protocol_error", "The EPUB worker returned an invalid event."
                    )
                    self._stop_process(job.process)
                    break
                forwarded = {"protocol": PROTOCOL, "job_id": job.job_id, **event}
                try:
                    _encode(forwarded)
                except JobError as error:
                    monitor_error = error
                    self._stop_process(job.process)
                    break
                # Drain the child's SIGINT output without sending its traceback
                # to the live log after cancellation has been acknowledged.
                with job.guard:
                    if job.cancel_requested and event.get("code") == "console":
                        continue
                    self.events.put(forwarded)
        except BaseException:
            monitor_error = JobError(
                "worker_protocol_error", "The EPUB worker output could not be read."
            )
            self._stop_process(job.process)
        finally:
            stdout.close()
        return_code = job.process.wait()
        # No terminal event, staging removal or publish while any descendant runs.
        _stop_process_group(job.process.pid)

        with job.guard:
            if job.finished:
                return
            try:
                if job.cancel_requested or (
                    result is not None and result.get("outcome") == "cancelled"
                ):
                    cleanup_ok = _remove_stage(job)
                    if cleanup_ok:
                        terminal = {
                            "protocol": PROTOCOL,
                            "type": "finished",
                            "job_id": job.job_id,
                            "outcome": "cancelled",
                            "outputs": [],
                        }
                    else:
                        terminal = self._cleanup_failure(job)
                elif (
                    monitor_error is None
                    and result is not None
                    and result.get("outcome") == "succeeded"
                    and return_code == 0
                ):
                    try:
                        if job.scratch is None:
                            _publish_stage(job)
                        elif not _remove_stage(job):
                            raise JobError(
                                "cleanup_incomplete",
                                f"Remove staging directory {job.stage_path}.",
                            )
                    except JobError as error:
                        if _remove_stage(job):
                            terminal = self._failed(job, error.code, error.message)
                        else:
                            terminal = self._cleanup_failure(job)
                    else:
                        terminal = {
                            "protocol": PROTOCOL,
                            "type": "finished",
                            "job_id": job.job_id,
                            "outcome": "succeeded",
                            "outputs": []
                            if job.scratch is not None
                            else [
                                {
                                    "kind": "tei_folder"
                                    if job.tei_folder
                                    else "corpus"
                                    if job.archive
                                    else "tf_bundle",
                                    "path": str(job.output),
                                }
                            ],
                        }
                        if job.scratch is not None:
                            terminal["detection"] = result.get("detection")
                else:
                    failure = monitor_error
                    if failure is None:
                        code = result.get("code") if result else None
                        message = result.get("message") if result else None
                        failure = JobError(
                            code if isinstance(code, str) else "conversion_failed",
                            message
                            if isinstance(message, str)
                            else "The EPUB conversion did not complete.",
                        )
                    if _remove_stage(job):
                        terminal = self._failed(job, failure.code, failure.message)
                    else:
                        terminal = self._cleanup_failure(job)
            except BaseException:
                terminal = (
                    self._cleanup_failure(job)
                    if not _remove_stage(job)
                    else self._failed(
                        job,
                        "job_finalization_failed",
                        "The EPUB job could not be finalized safely.",
                    )
                )
            finally:
                job.finished = True
                for descriptor in (job.lock_fd, job.parent_fd):
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass
                if job.scratch is not None:
                    shutil.rmtree(job.scratch, ignore_errors=True)
            self.events.put(terminal)

    @staticmethod
    def _failed(job: Job, code: str, message: str) -> dict[str, Any]:
        return {
            "protocol": PROTOCOL,
            "type": "finished",
            "job_id": job.job_id,
            "outcome": "failed",
            "outputs": [],
            "error": {"code": code, "message": message},
        }

    @staticmethod
    def _cleanup_failure(job: Job) -> dict[str, Any]:
        return {
            "protocol": PROTOCOL,
            "type": "finished",
            "job_id": job.job_id,
            "outcome": "failed",
            "outputs": [],
            "error": {
                "code": "cleanup_incomplete",
                "message": "The job staging directory could not be removed safely.",
                "staging_path": str(job.stage_path),
            },
        }


def run_epub_conversion(
    source: Path, output: Path, repair: bool, max_slots: int, on_event: Callable[[dict], None]
) -> dict:
    """Run one managed conversion until its terminal event. Both command surfaces use this."""
    manager = EpubJobManager()
    accepted = manager.start(
        "convert",
        str(source.expanduser().absolute()),
        str(output.expanduser().absolute()),
        repair,
        max_slots,
    )
    return _wait_for_job(manager, accepted, on_event)


def run_review_job(
    operation: str,
    source: Path,
    output: Path | None,
    on_event: Callable[[dict], None],
    *,
    expected_sha256: str | None = None,
    document_type: str | None = None,
) -> dict:
    """Use the same staged publication and cancellation path as protocol v1."""
    manager = EpubJobManager()
    accepted = manager.start(
        "review",
        str(source.absolute()),
        str(output.absolute()) if output is not None else None,
        False,
        archive=True,
        operation=operation,
        expected_tei_sha256=expected_sha256,
        document_type=document_type,
    )
    return _wait_for_job(manager, accepted, on_event)


def _wait_for_job(
    manager: EpubJobManager, accepted: dict, on_event: Callable[[dict], None]
) -> dict:
    try:
        event = {"type": "accepted", **accepted}
        while True:
            try:
                if event is not None:
                    if event["type"] == "finished":
                        return event
                    on_event(event)
                event = None
                event = manager.events.get(timeout=0.1)
            except queue.Empty:
                continue
            except KeyboardInterrupt:
                # Drain the worker, including a publish that raced with cancellation.
                event = None
                manager.cancel(accepted["job_id"])
    finally:
        # A closed client pipe or a failing observer must not orphan a converter.
        if manager.active_count():
            manager.cancel(accepted["job_id"])
            while manager.active_count():
                time.sleep(0.05)
