"""Relay protocol-v1 EPUB events and publish a replayable, full-bundle ZIP."""

import hashlib
import http.client
import json
import os
import shutil
import stat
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

from corpora_cli.conversion.runtime import EPUB_DATASET, EPUB_FORMAT
from corpora_cli.sidecar import JobError, run_epub_conversion


class HandoffError(Exception):
    pass


class RemoteError(HandoffError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Handoff request returned HTTP {status}")


def connection_for(url: str):
    target = urlsplit(url)
    if target.username or target.password or target.fragment or not target.hostname:
        raise HandoffError("Invalid handoff URL")
    if target.scheme == "https":
        connection = http.client.HTTPSConnection
    elif target.scheme == "http" and target.hostname in {"localhost", "127.0.0.1", "::1"}:
        connection = http.client.HTTPConnection
    else:
        raise HandoffError("Handoff requires HTTPS or a loopback address")
    return target, connection


def request(
    method: str, url: str, *, token: str | None = None, payload=None, file: Path | None = None
) -> dict[str, Any]:
    target, connection = connection_for(url)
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
            archive.getinfo((EPUB_DATASET / "otype.tf").as_posix())
        except KeyError as error:
            raise HandoffError("Published EPUB bundle is incomplete") from error
        if (
            manifest.get("format") != EPUB_FORMAT
            or manifest.get("source", {}).get("sha256") != source_digest
            or copied_digest != source_digest
        ):
            raise HandoffError("Published bundle does not match the EPUB job")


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


def handoff(
    source: Path,
    output: Path,
    job: UUID,
    api: str,
    repair: bool,
    max_slots: int,
    on_event: Callable[[dict], None] | None = None,
) -> dict:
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
            return remote
        local = saved.get("status")
        if remote["status"] == "cancelled":
            raise JobError("cancelled", "Job already cancelled")
        if remote["status"] == "failed":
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

            def observe(event: dict):
                if event["type"] == "accepted":
                    remember_stage(Path(event["staging_path"]))
                elif event["type"] == "progress":
                    record(event["phase"])
                if on_event:
                    on_event({**event, "job_id": str(job)})

            try:
                terminal = run_epub_conversion(source, output, repair, max_slots, observe)
            except JobError:
                record("failed")
                raise
            local = terminal["outcome"]
            error = terminal.get("error", {})
            record(
                local,
                cleanup_path=error.get("staging_path")
                if error.get("code") == "cleanup_incomplete"
                else None,
            )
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
            if local == "cancelled":
                raise JobError("cancelled", "Sidecar job cancelled")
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
        if on_event:
            on_event(
                {
                    "type": "progress",
                    "job_id": str(job),
                    "phase": "uploading",
                    "message": "Publishing the full EPUB bundle",
                }
            )
        if ticket["upload_url"]:
            try:
                request("PUT", ticket["upload_url"], file=archive)
            except RemoteError as error:
                # Storage can return an existing-object conflict after a lost upload ACK.
                # Completion verifies the immutable bytes and never trusts that conflict.
                if error.status not in (400, 409):
                    raise
        completed = request(
            "PUT", url + "/uploads/" + ticket["upload_id"] + "/complete", token=token
        )
        archive.unlink()
        return completed


def read_owner_job(job: UUID, api: str, output: Path | None) -> dict:
    token = os.environ.get("CORPORA_USER_TOKEN")
    if not token:
        raise HandoffError("Set CORPORA_USER_TOKEN to your signed-in user's access token")
    url = f"{api.rstrip('/')}/v1/sidecar/epub/jobs/{job}"
    if output is None:
        return request("GET", url, token=token)
    if os.path.lexists(output):
        raise HandoffError("Choose a new filename for the bundle ZIP")
    ticket = request("GET", url + "/bundle", token=token)
    target, connection = connection_for(ticket["download_url"])
    conn = connection(target.hostname, target.port, timeout=120)
    try:
        # Only the ticket request carries a bearer. Publish the file once verified.
        conn.request("GET", target.path + ("?" + target.query if target.query else ""))
        response = conn.getresponse()
        if response.status != 200:
            raise RemoteError(response.status)
        with tempfile.NamedTemporaryFile(dir=output.parent) as tmp:
            size = 0
            sha = hashlib.sha256()
            while chunk := response.read(1 << 20):
                size += len(chunk)
                if size > ticket["size"]:
                    raise HandoffError("Bundle exceeds the ticket size")
                sha.update(chunk)
                tmp.write(chunk)
            if size != ticket["size"] or sha.hexdigest() != ticket["sha256"]:
                raise HandoffError("Bundle integrity check failed")
            tmp.flush()
            os.link(tmp.name, output)
    except http.client.HTTPException as error:
        raise HandoffError("Download interrupted; retry with the same job ID") from error
    finally:
        conn.close()
    return {"job_id": str(job), "path": str(output), "size": size, "sha256": sha.hexdigest()}
