"""Run local Core converter processes and relay their output."""

import signal
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

# Seconds a converter gets to stop after an interrupt before it is escalated.
_INTERRUPT_GRACE = 10.0
_TERMINATE_GRACE = 5.0


def _stop(process: subprocess.Popen[str]) -> None:
    """Stop an interrupted converter: SIGINT, then SIGTERM, then SIGKILL."""
    for send, grace in (
        (lambda: process.send_signal(signal.SIGINT), _INTERRUPT_GRACE),
        (process.terminate, _TERMINATE_GRACE),
    ):
        if process.poll() is not None:
            return
        send()
        try:
            process.wait(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            continue
    process.kill()
    process.wait()


def run_converter(argv: Sequence[str | Path], on_line: Callable[[str], None]) -> int:
    """Run a core converter, relay each output line, and return its exit code.

    The converter's stdout and stderr are merged and handed to `on_line`, so
    nothing it prints can reach this process's stdout (the scripting contract:
    the only stdout of ``corpora convert`` is the result path). An interrupt
    stops the converter before `KeyboardInterrupt` propagates.
    """
    process = subprocess.Popen(  # noqa: S603 - argv is built from resolved paths
        [str(part) for part in argv],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert process.stdout is not None
    try:
        for line in process.stdout:
            on_line(line.rstrip("\n"))
        return process.wait()
    except KeyboardInterrupt:
        _stop(process)
        raise
    finally:
        process.stdout.close()
