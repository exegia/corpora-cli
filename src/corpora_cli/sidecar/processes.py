from __future__ import annotations

import os
import signal
import time


def _process_group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_process_group(pgid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while _process_group_alive(pgid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _stop_process_group(pgid: int) -> None:
    """Stop descendants that outlive the reaped worker, which leads its own session.

    A checker or converter can ignore SIGINT and SIGTERM; the worker then exits on
    SIGTERM while they keep running. Callers reap the worker first, so no member of
    the group is a zombie that only this process could collect.
    """
    for signum in (signal.SIGTERM, signal.SIGKILL):
        if not _process_group_alive(pgid):
            return
        try:
            os.killpg(pgid, signum)
        except ProcessLookupError:
            return
        if _wait_for_process_group(pgid, 2):
            return
