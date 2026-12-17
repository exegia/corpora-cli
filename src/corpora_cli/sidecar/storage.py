from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import os
import shutil
import stat
import sys
from pathlib import Path

from .models import Job, JobError

# Matches corpora-core's archive limit.
MAX_INPUT_BYTES = 500 * 1024 * 1024
INPUT_TOO_LARGE = "The EPUB archive exceeds the 500 MiB input limit."


def _cache_lock_directory() -> Path:
    if os.environ.get("XDG_CACHE_HOME"):
        cache = Path(os.environ["XDG_CACHE_HOME"]).expanduser()
        if not cache.is_absolute():
            raise JobError(
                "reservation_unavailable", "The local job reservation store is unavailable."
            )
    elif sys.platform == "darwin":
        cache = Path.home() / "Library" / "Caches"
    else:
        cache = Path.home() / ".cache"
    directory = cache / "corpora-cli" / "sidecar-locks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise JobError("reservation_unavailable", "The local job reservation store is unavailable.")
    if stat.S_IMODE(info.st_mode) != 0o700:
        os.chmod(directory, 0o700)
    return directory


def _reserve_output(output: Path) -> int:
    digest = hashlib.sha256(os.fsencode(output)).hexdigest()
    lock_path = _cache_lock_directory() / f"{digest}.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError as error:
        raise JobError(
            "reservation_unavailable", "The output destination could not be reserved."
        ) from error
    info = os.fstat(descriptor)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) & 0o077
    ):
        os.close(descriptor)
        raise JobError("reservation_unavailable", "The output destination could not be reserved.")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        os.close(descriptor)
        raise JobError(
            "output_reserved", "Another job is using this output destination."
        ) from error
    return descriptor


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise JobError("invalid_output", "The output parent directory is unavailable.") from error
    if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise JobError("invalid_output", "The output parent must be a directory.")
    try:
        visible = path.lstat()
    except OSError as error:
        os.close(descriptor)
        raise JobError(
            "invalid_output", "The output parent directory changed unexpectedly."
        ) from error
    opened = os.fstat(descriptor)
    if not stat.S_ISDIR(visible.st_mode) or (visible.st_dev, visible.st_ino) != (
        opened.st_dev,
        opened.st_ino,
    ):
        os.close(descriptor)
        raise JobError("invalid_output", "The output parent directory changed unexpectedly.")
    return descriptor


def _resolve_input(value: object, *, bounded: bool = True) -> Path:
    if not isinstance(value, str) or not value or "\0" in value:
        raise JobError("invalid_input", "Input must be an absolute local file path.")
    candidate = Path(value)
    if not candidate.is_absolute():
        raise JobError("invalid_input", "Input must be an absolute local file path.")
    try:
        resolved = candidate.resolve(strict=True)
        info = resolved.stat()
    except OSError as error:
        raise JobError("invalid_input", "The EPUB input file is unavailable.") from error
    if not stat.S_ISREG(info.st_mode):
        raise JobError("invalid_input", "The EPUB input must be a regular file.")
    if bounded and info.st_size > MAX_INPUT_BYTES:
        raise JobError("input_too_large", INPUT_TOO_LARGE)
    return resolved


def _resolve_output(value: object, source: Path) -> tuple[Path, int]:
    if not isinstance(value, str) or not value or "\0" in value:
        raise JobError("invalid_output", "Output must be an absolute local directory path.")
    candidate = Path(value)
    if not candidate.is_absolute() or candidate.name in ("", ".", ".."):
        raise JobError("invalid_output", "Output must be an absolute local directory path.")
    try:
        parent = candidate.parent.resolve(strict=True)
    except OSError as error:
        raise JobError("invalid_output", "The output parent directory is unavailable.") from error
    parent_fd = _open_directory(parent)
    output = parent / candidate.name
    try:
        if os.path.lexists(output):
            raise JobError("output_exists", "The output destination already exists.")
        if output == source:
            raise JobError("invalid_output", "Input and output must be different paths.")
        try:
            source.relative_to(output)
        except ValueError:
            pass
        else:
            raise JobError("invalid_output", "The output cannot contain the input file.")
        return output, parent_fd
    except BaseException:
        os.close(parent_fd)
        raise


def _snapshot_source(source: Path, stage_fd: int) -> None:
    try:
        before = source.stat()
        source_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise JobError(
            "invalid_input", "The EPUB input file could not be opened safely."
        ) from error
    target_fd = -1
    try:
        opened = os.fstat(source_fd)
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise JobError("invalid_input", "The EPUB input changed while the job was starting.")
        target_fd = os.open(
            "source.epub",
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=stage_fd,
        )
        total = 0
        while chunk := os.read(source_fd, 1024 * 1024):
            total += len(chunk)
            if total > MAX_INPUT_BYTES:
                raise JobError("input_too_large", INPUT_TOO_LARGE)
            view = memoryview(chunk)
            while view:
                written = os.write(target_fd, view)
                view = view[written:]
        os.fsync(target_fd)
    except OSError as error:
        raise JobError("invalid_input", "The EPUB input could not be copied safely.") from error
    finally:
        os.close(source_fd)
        if target_fd >= 0:
            os.close(target_fd)


def _rename_noreplace(parent_fd: int, source_name: str, output_name: str) -> None:
    """Atomically publish a sibling directory only if the destination is absent."""
    _rename_noreplace_between(parent_fd, source_name, parent_fd, output_name)


def _rename_noreplace_between(
    source_fd: int, source_name: str, parent_fd: int, output_name: str
) -> None:
    """Atomically move `source_name` under `source_fd` to `output_name` under
    `parent_fd`, only if the destination is absent."""
    libc = ctypes.CDLL(None, use_errno=True)
    source = os.fsencode(source_name)
    output = os.fsencode(output_name)
    if sys.platform == "darwin":
        try:
            rename = libc.renameatx_np
        except AttributeError as error:
            raise OSError(errno.ENOTSUP, "atomic no-replace rename is unavailable") from error
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        result = rename(source_fd, source, parent_fd, output, 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        try:
            rename = libc.renameat2
        except AttributeError as error:
            raise OSError(errno.ENOTSUP, "atomic no-replace rename is unavailable") from error
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        result = rename(source_fd, source, parent_fd, output, 0x00000001)  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "atomic no-replace rename is unavailable")
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), output_name)


def _remove_stage(job: Job) -> bool:
    try:
        info = os.stat(job.stage_name, dir_fd=job.parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (
        job.stage_device,
        job.stage_inode,
    ):
        return False
    try:
        shutil.rmtree(job.stage_name, dir_fd=job.parent_fd)
    except OSError:
        return False
    try:
        os.stat(job.stage_name, dir_fd=job.parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _publish_stage(job: Job) -> None:
    try:
        visible_parent = job.output.parent.stat()
    except OSError as error:
        raise JobError(
            "output_parent_changed", "The output parent directory changed unexpectedly."
        ) from error
    opened_parent = os.fstat(job.parent_fd)
    if (visible_parent.st_dev, visible_parent.st_ino) != (
        opened_parent.st_dev,
        opened_parent.st_ino,
    ):
        raise JobError("output_parent_changed", "The output parent directory changed unexpectedly.")
    stage_fd = os.open(
        job.stage_name,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        dir_fd=job.parent_fd,
    )
    published = False
    try:
        stage_info = os.fstat(stage_fd)
        if (stage_info.st_dev, stage_info.st_ino) != (job.stage_device, job.stage_inode):
            raise JobError("staging_changed", "The job staging directory changed unexpectedly.")
        if job.tei_folder:
            # The worker wrote the folder inside the stage; move it out, never over
            # an existing path.
            _rename_noreplace_between(stage_fd, "tei-output", job.parent_fd, job.output.name)
            published = True
            if not _remove_stage(job):
                raise JobError(
                    "cleanup_incomplete",
                    f"TEI folder saved; remove staging directory {job.stage_path}.",
                )
            return
        if job.archive:
            os.link(
                "finished.corpus",
                job.output.name,
                src_dir_fd=stage_fd,
                dst_dir_fd=job.parent_fd,
                follow_symlinks=False,
            )
            published = True
            if not _remove_stage(job):
                raise JobError(
                    "cleanup_incomplete",
                    f"Archive saved; remove staging directory {job.stage_path}.",
                )
            return
        os.unlink("source.epub", dir_fd=stage_fd)
        bundle_fd = os.open(
            "bundle",
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=stage_fd,
        )
        try:
            for name in os.listdir(bundle_fd):
                os.rename(name, name, src_dir_fd=bundle_fd, dst_dir_fd=stage_fd)
        finally:
            os.close(bundle_fd)
        os.rmdir("bundle", dir_fd=stage_fd)
        _rename_noreplace(job.parent_fd, job.stage_name, job.output.name)
        published = True
    except FileExistsError as error:
        raise JobError("output_exists", "The output destination already exists.") from error
    except OSError as error:
        if error.errno == errno.EEXIST:
            raise JobError("output_exists", "The output destination already exists.") from error
        raise JobError(
            "publish_failed", "The completed Text-Fabric bundle could not be published."
        ) from error
    finally:
        try:
            os.close(stage_fd)
        except OSError:
            if not published:
                raise
