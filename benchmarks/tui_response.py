"""Compare visible terminal responses. Run with uv run --with pyte python ..."""

import argparse
import fcntl
import json
import os
import pty
import random
import select
import signal
import statistics
import struct
import subprocess
import tempfile
import termios
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import pyte


@contextmanager
def terminal(cli, renderer, *, cwd):
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 128, 0, 0))

    def acquire_terminal():
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    started = time.perf_counter()
    proc = subprocess.Popen(
        [cli, "tui", "--renderer", renderer],
        cwd=cwd,
        env={**os.environ, "TERM": "xterm-256color"},
        stdin=slave,
        stdout=slave,
        stderr=slave,
        preexec_fn=acquire_terminal,
    )
    os.close(slave)
    try:
        yield proc, master, started
    finally:
        try:
            os.write(master, b"\x03")
            deadline = time.monotonic() + 2
            while proc.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], 0.05)[0]:
                    os.read(master, 65536)
        except (ProcessLookupError, OSError, subprocess.TimeoutExpired):
            pass
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        os.close(master)


def resident_kib(pid):
    """Sum live CLI/renderer process RSS. Shared pages can be counted twice."""
    children = defaultdict(list)
    rss = {}
    for row in subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss="], text=True).splitlines():
        process, parent, size = map(int, row.split())
        children[parent].append(process)
        rss[process] = size

    def total(process):
        return rss.get(process, 0) + sum(total(child) for child in children[process])

    return total(pid)


def sample(cli, renderer, cwd, page_marker):
    with terminal(cli, renderer, cwd=cwd) as (proc, master, started):
        screen = pyte.Screen(128, 40)
        stream = pyte.ByteStream(screen)

        def visible(text, since):
            while time.perf_counter() - since < 30:
                if select.select([master], [], [], 0.2)[0]:
                    data = os.read(master, 65536)
                    if not data:
                        break
                    received = time.perf_counter()
                    stream.feed(data)
                    if any(text in row for row in screen.display):
                        return (received - since) * 1000
                elif proc.poll() is not None:
                    break
            raise RuntimeError(
                f"{renderer} did not display {text!r}:\n" + "\n".join(screen.display)
            )

        def key(value, marker):
            start = time.perf_counter()
            os.write(master, value)
            return visible(marker, start)

        startup = visible("[t] DARK", started)
        time.sleep(0.8)  # both renderers settle, including the OpenTUI title animation
        while select.select([master], [], [], 0)[0]:
            stream.feed(os.read(master, 65536))
        rss = resident_kib(proc.pid)
        toggles = []
        navigation = []
        for _ in range(4):
            toggles.extend([key(b"t", "[t] LIGHT"), key(b"t", "[t] DARK")])
            navigation.append(key(b"2", "No conversions in this session."))
            key(b"1", "Source file or folder")
        metrics = {
            "startup_ms": startup,
            "theme_ms": toggles,
            "queue_ms": navigation,
            "rss_kib": rss,
        }
        if page_marker:
            key(b"3", "comparison.epub")
            os.write(master, b"\x1b[D")
            time.sleep(0.1)
            metrics["open_tree_ms"] = key(b"\r", page_marker)
        return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--bundle", type=Path, help="Also measure opening this Core EPUB export.")
    parser.add_argument("--runs", type=int, default=7)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    all_runs = {"opentui": [], "ratatui": []}
    rng = random.Random(23)
    with tempfile.TemporaryDirectory(prefix="corpora-tui-benchmark-") as state:
        os.environ["XDG_STATE_HOME"] = state
        page_marker = None
        if args.bundle:
            bundle = args.bundle.resolve()
            first = json.loads((bundle / "documents/0001.json").read_text())
            page_marker = Path(first["member"]).name
            record = {
                "id": "comparison",
                "source": "comparison.epub",
                "path": str(bundle),
                "time": "2000-01-01T00:00:00Z",
                "outcome": "succeeded",
                "job": "",
            }
            subprocess.run(
                [args.cli.resolve(), "tui-history", "record", json.dumps(record)],
                cwd=args.workspace.resolve(),
                check=True,
                stdout=subprocess.DEVNULL,
            )
        for _ in range(args.runs):
            order = list(all_runs)
            rng.shuffle(order)
            for renderer in order:
                result = sample(args.cli.resolve(), renderer, args.workspace.resolve(), page_marker)
                all_runs[renderer].append(result)
    for renderer, runs in all_runs.items():
        medians = {}
        for key in runs[0]:
            values = [v for r in runs for v in (r[key] if isinstance(r[key], list) else [r[key]])]
            medians[key] = round(statistics.median(values), 2)
        print(json.dumps({"renderer": renderer, "median": medians, "runs": runs}))


if __name__ == "__main__":
    main()
