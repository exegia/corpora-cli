"""Keep the ownership record for one comparison on a local Rex server."""

import fcntl
import hashlib
import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

ROLES = ("reader", "preview")
FLAVOR = "com.superlogical.terminal.shell"


@contextmanager
def locked_record(server, session, bundle):
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    key = json.dumps([server["host_id"], server["instance_id"], session, str(bundle)])
    directory = root / "corpora/leaf-rex" / hashlib.sha256(key.encode()).hexdigest()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield directory


def save(directory, state):
    temporary = directory / "state.tmp"
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(directory / "state.json")


def identity(block_id, child):
    return {
        "id": block_id,
        "pid": child.get("pid"),
        "path": child.get("path"),
        "script": child.get("script"),
    }


class Comparison:
    def __init__(self, rex, session, host, directory, state):
        self.rex = rex
        self.session = session
        self.host = host
        self.directory = directory
        self.state = state

    def call(self, method, **args):
        return json.loads(
            subprocess.check_output(
                [*self.rex, "api", "call", "-s", self.session, method, json.dumps(args)]
            )
        )

    def inventory(self):
        return {
            block["block_id"]: block
            for block in self.call("session.list_blocks")["blocks"]
            if block["placement"] == "placed"
            and block["host_id"] == self.host
            and block["flavor"] == FLAVOR
        }

    def child(self, block_id):
        output = subprocess.check_output(
            [*self.rex, "block", "call", "-s", self.session, "-b", block_id, "process", "{}"]
        )
        return json.loads(output).get("child") or {}

    def adopt(self, receipt, commands):
        """Import only an explicitly supplied first-slice launcher receipt."""
        blocks = self.inventory()
        tracked = {}
        for role, block_id in zip(ROLES, receipt["block_ids"], strict=True):
            if blocks.get(block_id, {}).get("window_id") != receipt["window_id"]:
                raise ValueError("receipt pane is missing or has moved")
            child = self.child(block_id)
            expected = commands[role]
            # macOS reports the Python framework executable as argv[0].
            if role == "reader" and child.get("path") != expected[0]:
                raise ValueError("receipt reader executable differs from Leaf")
            if role == "preview" and child.get("script") != expected[1]:
                raise ValueError("receipt preview script differs from this worktree")
            actual = subprocess.check_output(
                ["ps", "-ww", "-p", str(child["pid"]), "-o", "command="], text=True
            ).rstrip("\n")
            if actual != " ".join([child["argv0"], *expected[1:]]):
                raise ValueError("receipt process does not match the requested book or preview")
            tracked[role] = identity(block_id, child)
        self.state.update(window=receipt["window_id"], panes=tracked)
        save(self.directory, self.state)

    def is_owned(self, record, inventory):
        block_id = record["id"]
        return (
            inventory.get(block_id, {}).get("window_id") == self.state["window"]
            and identity(block_id, self.child(block_id)) == record
        )

    def started_child(self, block_id, pending, role):
        marker = str(self.directory / pending["token"] / role)
        field, program = pending["programs"][role]
        # Rex can publish the block before its login shell execs the requested program.
        deadline = time.monotonic() + 5
        while True:
            child = self.child(block_id)
            if child.get("cwd") == marker and child.get(field) == program:
                return child
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.05)

    def recover(self):
        """Reconcile a create whose reply or subsequent local write was interrupted."""
        pending = self.state.get("pending")
        if not pending:
            return
        skipped = []
        receipt = pending.get("receipt")
        roles = pending["roles"]
        candidates = {}
        for block_id, block in self.inventory().items():
            if len(roles) == 1 and block["window_id"] != self.state["window"]:
                continue
            if receipt and (
                block_id not in receipt["ids"].values() or block["window_id"] != receipt["window"]
            ):
                continue
            child = self.child(block_id)
            for role in roles:
                marker = str(self.directory / pending["token"] / role)
                expected_id = receipt["ids"][role] if receipt else None
                if block_id == expected_id or (not receipt and child.get("cwd") == marker):
                    ready = self.started_child(block_id, pending, role)
                    if not ready:
                        skipped.append(block_id)
                        continue
                    if role in candidates:
                        raise ValueError("ambiguous pending pane ownership")
                    candidates[role] = (block["window_id"], identity(block_id, ready))
        if skipped:
            raise ValueError(f"incomplete pane recovery; retry after startup: {', '.join(skipped)}")
        if candidates:
            windows = {value[0] for value in candidates.values()}
            if len(windows) != 1:
                raise ValueError("pending panes are in different windows")
            self.state["window"] = windows.pop()
            for role, (_, record) in candidates.items():
                self.state["panes"][role] = record
        if candidates or receipt:
            del self.state["pending"]
            save(self.directory, self.state)

    def open(self, commands):
        self.recover()
        inventory = self.inventory()
        live = {
            role: record["id"]
            for role, record in self.state["panes"].items()
            if self.is_owned(record, inventory)
        }
        if "preview" in self.state["panes"] and "preview" not in live:
            # A moved preview may still be serving its files in another session.
            self.state["retain_preview"] = True
        requested = [*ROLES, *(["sql"] if "sql" in commands else [])]
        created = []
        while any(role not in live for role in requested):
            if not live:
                missing = list(ROLES)
            elif "preview" not in live:
                missing = ["preview"]
            elif "reader" not in live:
                missing = ["reader"]
            else:
                missing = ["sql"]
            pending = self.state.get("pending")
            if not pending or pending["roles"] != missing:
                pending = {
                    "roles": missing,
                    "token": uuid4().hex,
                    "programs": {
                        "reader": ["path", str(Path(commands["reader"][-3]).resolve())],
                        "preview": ["script", commands["preview"][1]],
                        "sql": ["path", str(Path(commands["reader"][-3]).resolve())],
                    },
                }
                self.state["pending"] = pending
            save(self.directory, self.state)
            panes = {}
            for role in missing:
                marker = self.directory / pending["token"] / role
                marker.mkdir(parents=True, exist_ok=True)
                panes[role] = {
                    "block": {
                        "flavor": FLAVOR,
                        "label": {
                            "reader": "Original EPUB",
                            "preview": "Core comparison",
                            "sql": "SQLite explorer",
                        }[role],
                        "options": {"cwd": str(marker), "command": commands[role]},
                    }
                }
            if live:
                role = missing[0]
                stacked = role == "sql" or (role == "preview" and "sql" in live)
                anchor = live.get("sql") if role == "preview" else live.get("preview")
                result = self.call(
                    "session.new_split",
                    anchor_id=anchor or live["reader"],
                    side="before"
                    if role == "reader" or (role == "preview" and stacked)
                    else "after",
                    direction="vertical" if stacked else "horizontal",
                    ratio=0.5 if stacked else 0.35,
                    layout=panes[role],
                    idempotency_key=pending["token"],
                )
            else:
                result = self.call(
                    "session.new_window",
                    window_label="EPUB comparison",
                    layout={
                        "split": {
                            "direction": "horizontal",
                            "ratio": 0.35,
                            "before": panes["reader"],
                            "after": panes["preview"],
                        }
                    },
                    idempotency_key=pending["token"],
                )
                self.state["window"] = result["window_id"]
            ids = dict(zip(missing, result["block_ids"], strict=True))
            pending["receipt"] = {"window": self.state["window"], "ids": ids}
            save(self.directory, self.state)
            for role, block_id in ids.items():
                child = self.started_child(block_id, pending, role)
                if child is None:
                    raise ValueError(f"{role} pane {block_id} did not start the expected program")
                self.state["panes"][role] = identity(block_id, child)
            del self.state["pending"]
            save(self.directory, self.state)
            live.update(ids)
            created.extend(missing)
        self.call("session.focus_window", window_id=self.state["window"])
        return {
            "window_id": self.state["window"],
            "block_ids": [live[r] for r in requested],
            "created": created,
        }

    def close(self, roles=None):
        self.recover()
        preserved = []
        closed = []
        for role, record in list(self.state["panes"].items()):
            if roles is not None and role not in roles:
                continue
            block_id = record["id"]
            if self.is_owned(record, self.inventory()):
                self.call("block.close", block_id=block_id, undoable=False)
                closed.append(block_id)
            else:
                preserved.append(block_id)
            del self.state["panes"][role]
            save(self.directory, self.state)
        self.state.pop("pending", None)
        if not self.state["panes"]:
            self.state.pop("window", None)
        save(self.directory, self.state)
        return {"closed": closed, "skipped": preserved}
