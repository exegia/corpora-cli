"""Relay protocol-v1 EPUB events and publish a replayable, full-bundle ZIP."""

import hashlib
import http.client
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID


class HandoffError(Exception):
    pass


class RemoteError(HandoffError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Handoff request returned HTTP {status}")


def request(
    method: str, url: str, *, token: str | None = None, payload=None, file: Path | None = None
) -> dict[str, Any]:
    target = urlsplit(url)
    if target.username or target.password or target.fragment or not target.hostname:
        raise HandoffError("Invalid handoff URL")
    if target.scheme == "https":
        connection = http.client.HTTPSConnection
    elif target.scheme == "http" and target.hostname in {"localhost", "127.0.0.1", "::1"}:
        connection = http.client.HTTPConnection
    else:
        raise HandoffError("Handoff requires HTTPS or a loopback address")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = json.dumps(payload).encode() if payload is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    if file:
        headers.update(
            {"Content-Type": "application/zip", "Content-Length": str(file.stat().st_size)}
        )
    for attempt in range(3):
        conn = connection(target.hostname, target.port, timeout=120)
        try:
            path = target.path + ("?" + target.query if target.query else "")
            if file:
                with file.open("rb") as stream:
                    conn.request(method, path, stream, headers)
            else:
                conn.request(method, path, data, headers)
            response = conn.getresponse()
            raw = response.read(1_048_577)
            if 200 <= response.status < 300:
                if file or not raw:
                    return {}
                if len(raw) > 1_048_576:
                    raise HandoffError("Oversized handoff response")
                return json.loads(raw)
            if response.status not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise RemoteError(response.status)
        except (OSError, http.client.HTTPException) as error:
            if attempt == 2:
                raise HandoffError(
                    "Handoff connection failed; retry with the same job ID"
                ) from error
        finally:
            conn.close()
        time.sleep(0.25 * 2**attempt)
    raise AssertionError("unreachable")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def bundle_zip(directory: Path, target: Path, source_digest: str) -> None:
    """Stable bytes across retries, including original source, reports and empty directories."""

    def fail_walk(error):
        raise error

    root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with zipfile.ZipFile(target, "w") as archive:
            for parent, dirs, files, fd in os.fwalk(".", dir_fd=root, onerror=fail_walk):
                dirs.sort()
                for name in dirs:
                    if not stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                        raise HandoffError("Unexpected link in the published bundle")
                    archive.writestr(zipfile.ZipInfo((Path(parent) / name).as_posix() + "/"), b"")
                for name in sorted(files):
                    # Open relative to the pinned directory. A link substitution cannot
                    # turn a published bundle entry into an upload of an unrelated file.
                    entry = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                    with os.fdopen(entry, "rb") as src:
                        before = os.fstat(entry)
                        if not stat.S_ISREG(before.st_mode):
                            raise HandoffError("Unexpected entry in the published bundle")
                        info = zipfile.ZipInfo((Path(parent) / name).as_posix())
                        info.file_size = before.st_size
                        with archive.open(info, "w") as dest:
                            shutil.copyfileobj(src, dest)
                        after = os.fstat(entry)
                        if (before.st_size, before.st_mtime_ns) != (
                            after.st_size,
                            after.st_mtime_ns,
                        ):
                            raise HandoffError("Bundle changed during packaging")
    finally:
        os.close(root)
    with zipfile.ZipFile(target) as archive:
        try:
            manifest = json.loads(archive.read("manifest.json"))
            with archive.open("sources/original.epub") as epub:
                copied_digest = hashlib.file_digest(epub, "sha256").hexdigest()
            archive.getinfo("tf/otype.tf")
        except KeyError as error:
            raise HandoffError("Published EPUB bundle is incomplete") from error
        if (
            manifest.get("format") != "corpora-epub-to-tf/2"
            or manifest.get("source", {}).get("sha256") != source_digest
            or copied_digest != source_digest
        ):
            raise HandoffError("Published bundle does not match the EPUB job")


def run_sidecar(
    source: Path, output: Path, options: dict, on_event: Callable, on_accepted: Callable
) -> str:
    env = os.environ.copy()
    env.pop("CORPORA_USER_TOKEN", None)
    with subprocess.Popen(
        [sys.executable, "-m", "corpora_cli.cli", "sidecar", "--protocol", "1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    ) as process:
        assert process.stdin and process.stdout
        try:
            ready = json.loads(process.stdout.readline())
            if ready.get("type") != "ready" or "epub_to_tf" not in ready.get("capabilities", []):
                on_event("failed")
                raise HandoffError("EPUB sidecar runtime unavailable")
            start = {
                "protocol": 1,
                "type": "start",
                "request_id": "handoff",
                "operation": "epub_to_tf",
                "input": {"path": str(source)},
                "output": {"path": str(output)},
                "options": options,
            }
            process.stdin.write(json.dumps(start) + "\n")
            process.stdin.flush()
            local_id = None
            while True:
                try:
                    line = process.stdout.readline()
                    if not line:
                        break
                    event = json.loads(line)
                    kind = event["type"]
                    if kind in ("error", "protocol_error"):
                        on_event("failed")
                        raise HandoffError(f"Sidecar rejected job ({event['code']})")
                    if kind == "accepted":
                        local_id = event["job_id"]
                        on_accepted(Path(event["staging_path"]))
                    elif local_id and event.get("job_id") == local_id:
                        if kind == "progress":
                            on_event(event["phase"])
                        elif kind == "finished":
                            status = event["outcome"]
                            if status == "succeeded" and event["outputs"] != [
                                {"kind": "tf_bundle", "path": str(output)}
                            ]:
                                raise HandoffError("Unexpected sidecar result")
                            error = event.get("error", {})
                            if status == "failed" and error.get("code") == "cleanup_incomplete":
                                on_event(status, cleanup_path=error["staging_path"])
                            else:
                                on_event(status)
                            return status
                except KeyboardInterrupt:
                    # EOF requests cancellation. Drain the worker so its actual terminal
                    # outcome (including a concurrent successful publish) can be recorded.
                    process.stdin.close()
            raise HandoffError("Sidecar exited before reporting a terminal outcome")
        finally:
            process.stdin.close()


@contextmanager
def exclusive_handoff(directory: Path):
    import fcntl

    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise HandoffError("Invalid handoff receipt directory")
    with (directory / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise HandoffError("Another relay is running for this output") from error
        yield


def save_receipt(path: Path, value: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def handoff(source: Path, output: Path, job: UUID, api: str, repair: bool, max_slots: int):
    token = os.environ.get("CORPORA_USER_TOKEN")
    if not token:
        raise HandoffError("Set CORPORA_USER_TOKEN to your signed-in user's access token")
    source = source.resolve()
    output = output.parent.resolve(strict=True) / output.name
    options = {"repair": repair, "max_slots": max_slots}
    url = f"{api.rstrip('/')}/v1/sidecar/epub/jobs/{job}"
    state = output.with_name("." + output.name + ".handoff")
    with exclusive_handoff(state):
        receipt = state / "receipt.json"
        saved = json.loads(receipt.read_text()) if receipt.exists() else {}
        owner = request("GET", api.rstrip("/") + "/v1/auth/me", token=token)["user_id"]
        prior = saved.get("identity", {})
        if saved and prior.get("owner") != owner:
            raise HandoffError("Sign in as the original job owner to resume this handoff")
        if not source.exists() and prior.get("source") == str(source):
            source_hash = prior["source_sha256"]
        else:
            source_hash = digest(source)
        spec = {"source_sha256": source_hash, **options}
        identity = {"url": url, "owner": owner, "source": str(source), **spec}
        if saved and saved["identity"] != identity:
            raise HandoffError("The output receipt belongs to another job, input, or API")
        if not saved and output.exists():
            raise HandoffError("Choose a fresh output directory for a new handoff")
        cleanup = saved.get("cleanup")

        def cleanup_message():
            return f"cleanup_incomplete: inspect staging directory: {cleanup['staging_path']}"

        remote = request("PUT", url, token=token, payload=spec)
        archive = state / "bundle.zip"
        if remote["status"] == "succeeded":
            if saved:
                archive.unlink(missing_ok=True)
            return
        local = saved.get("status")
        if remote["status"] in ("failed", "cancelled"):
            raise HandoffError(cleanup_message() if cleanup else "Job already " + remote["status"])

        staged_directory = saved.get("staged_directory")

        def remember_stage(path: Path):
            nonlocal staged_directory
            try:
                st = path.lstat()
            except FileNotFoundError:
                # An extremely fast job may already have published. Await its terminal frame.
                return
            if path.parent == output.parent and stat.S_ISDIR(st.st_mode):
                staged_directory = [st.st_dev, st.st_ino]
                record("running")

        def record(status: str, *, cleanup_path: str | None = None):
            nonlocal cleanup
            if cleanup_path is not None:
                cleanup = {"code": "cleanup_incomplete", "staging_path": cleanup_path}
            save_receipt(
                receipt,
                {
                    "identity": identity,
                    "status": status,
                    "staged_directory": staged_directory,
                    "cleanup": cleanup,
                },
            )
            if status not in ("succeeded", "running"):
                try:
                    request("PUT", url + "/progress", token=token, payload={"status": status})
                except HandoffError:
                    print("Progress delivery interrupted; local receipt retained", file=sys.stderr)

        if not local:
            record("running")
            local = run_sidecar(source, output, options, record, remember_stage)
        elif (
            local not in ("succeeded", "failed", "cancelled")
            and staged_directory
            and output.is_dir()
        ):
            # v1 atomically renames the accepted staging directory to the final output.
            # Recover only that directory, then validate the manifest and original below.
            published = output.lstat()
            if stat.S_ISDIR(published.st_mode) and staged_directory == [
                published.st_dev,
                published.st_ino,
            ]:
                local = "succeeded"
                record(local)
        if local in ("failed", "cancelled"):
            if cleanup:
                # The terminal event has already attempted delivery. Preserve the local
                # recovery instructions even if its acknowledgment was lost.
                record(local)
                raise HandoffError(cleanup_message())
            request("PUT", url + "/progress", token=token, payload={"status": local})
            raise HandoffError("Sidecar job " + local)
        if local != "succeeded":
            raise HandoffError(
                "Previous sidecar outcome is unknown; inspect its output before starting a new job"
            )
        if not archive.exists():
            with tempfile.TemporaryDirectory(dir=state) as temp:
                pending = Path(temp) / "bundle.zip"
                bundle_zip(output, pending, spec["source_sha256"])
                os.replace(pending, archive)
        info = {"sha256": digest(archive), "size": archive.stat().st_size}
        ticket = request("POST", url + "/uploads", token=token, payload=info)
        if ticket["upload_url"]:
            try:
                request("PUT", ticket["upload_url"], file=archive)
            except RemoteError as error:
                # Storage can return an existing-object conflict after a lost upload ACK.
                # Completion verifies the immutable bytes and never trusts that conflict.
                if error.status not in (400, 409):
                    raise
        request("PUT", url + "/uploads/" + ticket["upload_id"] + "/complete", token=token)
        archive.unlink()
