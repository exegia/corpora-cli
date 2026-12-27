from __future__ import annotations

import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path


class JobError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Job:
    job_id: str
    request_id: str
    output: Path
    stage_name: str
    stage_path: Path
    stage_device: int
    stage_inode: int
    parent_fd: int
    lock_fd: int
    process: subprocess.Popen[bytes]
    guard: threading.Lock = field(default_factory=threading.Lock)
    cancel_requested: bool = False
    finished: bool = False
    archive: bool = False
    tei_folder: bool = False
    # A job without an output (`detect`) stages in this temporary directory of its own.
    scratch: Path | None = None
