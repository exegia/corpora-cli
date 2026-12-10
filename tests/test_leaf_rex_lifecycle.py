import importlib
import json
from pathlib import Path

import pytest


@pytest.fixture
def lifecycle(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "examples/leaf-rex"))
    return importlib.import_module("lifecycle")


def test_close_preserves_moved_and_repurposed_blocks(tmp_path, monkeypatch, lifecycle):
    leaf = {"id": "left", "pid": 10, "path": "/bin/leaf", "script": None}
    preview = {"id": "right", "pid": 11, "path": "/bin/python", "script": "/preview.py"}
    state = {"window": "comparison", "panes": {"reader": leaf, "preview": preview}}
    workspace = lifecycle.Comparison([], "session", "host", tmp_path, state)
    monkeypatch.setattr(
        workspace,
        "inventory",
        lambda: {
            "left": {"window_id": "elsewhere"},
            "right": {"window_id": "comparison"},
            "unrelated": {"window_id": "comparison"},
        },
    )
    # A process can exec a shell while keeping the same PID.
    monkeypatch.setattr(workspace, "child", lambda _: {"pid": 11, "path": "/bin/zsh"})
    monkeypatch.setattr(workspace, "call", lambda *a, **kw: pytest.fail("unexpected Rex mutation"))
    assert workspace.close() == {"closed": [], "skipped": ["left", "right"]}


def test_lost_create_reply_recovers_original_ids(tmp_path, monkeypatch, lifecycle):
    commands = {"reader": ["/bin/leaf", "open", "book"], "preview": ["python", "/preview.py"]}
    state = {"panes": {}}
    workspace = lifecycle.Comparison([], "session", "host", tmp_path, state)
    children = {}
    inventory = {}

    def lost_reply(method, **args):
        assert method == "session.new_window"
        split = args["layout"]["split"]
        for pid, (side, block, program) in enumerate(
            [
                ("before", "left", {"path": str(Path("/bin/leaf").resolve())}),
                ("after", "right", {"path": "/bin/python", "script": "/preview.py"}),
            ],
            1,
        ):
            cwd = split[side]["block"]["options"]["cwd"]
            children[block] = {**program, "pid": pid, "cwd": cwd}
            inventory[block] = {"window_id": "window"}
        raise TimeoutError("reply lost after creation")

    monkeypatch.setattr(workspace, "inventory", lambda: inventory)
    monkeypatch.setattr(workspace, "call", lost_reply)
    with pytest.raises(TimeoutError):
        workspace.open(commands)
    saved = json.loads((tmp_path / "state.json").read_text())
    resumed = lifecycle.Comparison([], "session", "host", tmp_path, saved)
    monkeypatch.setattr(resumed, "inventory", lambda: inventory)
    monkeypatch.setattr(resumed, "child", children.__getitem__)
    calls = []
    monkeypatch.setattr(resumed, "call", lambda method, **args: calls.append((method, args)))
    assert resumed.open(commands) == {
        "window_id": "window",
        "block_ids": ["left", "right"],
        "created": [],
    }
    assert calls == [("session.focus_window", {"window_id": "window"})]

    def interrupt_close(method, **args):
        assert method == "block.close"
        if args["block_id"] == "right":
            raise RuntimeError("close refused")
        del inventory[args["block_id"]]

    monkeypatch.setattr(resumed, "call", interrupt_close)
    with pytest.raises(RuntimeError, match="close refused"):
        resumed.close()
    assert set(json.loads((tmp_path / "state.json").read_text())["panes"]) == {"preview"}


def test_created_block_waits_for_login_shell_to_exec(tmp_path, monkeypatch, lifecycle):
    workspace = lifecycle.Comparison([], "s", "host", tmp_path, {})
    pending = {"token": "run", "programs": {"reader": ["path", "/leaf"]}}
    cwd = str(tmp_path / "run/reader")
    reader = {"cwd": cwd, "path": "/leaf", "pid": 41}
    observations = iter([{"cwd": cwd, "path": "/bin/zsh", "pid": 41}, reader])
    monkeypatch.setattr(workspace, "child", lambda _: next(observations))
    assert workspace.started_child("left", pending, "reader") == reader


@pytest.mark.parametrize("operation", ["open", "close"])
def test_partial_startup_keeps_receipt_until_retry(tmp_path, monkeypatch, lifecycle, operation):
    pending = {
        "roles": ["reader", "preview"],
        "token": "run",
        "programs": {"reader": ["path", "/leaf"], "preview": ["script", "/preview.py"]},
        "receipt": {"window": "window", "ids": {"reader": "left", "preview": "right"}},
    }
    state = {"panes": {}, "window": "window", "pending": pending}
    lifecycle.save(tmp_path, state)
    workspace = lifecycle.Comparison([], "s", "host", tmp_path, state)
    inventory = dict.fromkeys(["left", "right", "unrelated"], {"window_id": "window"})
    children = {
        "left": {"path": "/leaf", "pid": 1, "cwd": str(tmp_path / "run/reader")},
        "right": {"path": "/bin/zsh", "pid": 2, "cwd": str(tmp_path / "run/preview")},
    }
    calls = []
    monkeypatch.setattr(workspace, "inventory", lambda: inventory)
    monkeypatch.setattr(workspace, "child", children.__getitem__)
    monkeypatch.setattr(workspace, "call", lambda method, **args: calls.append((method, args)))
    with monkeypatch.context() as clock:
        clock.setattr(lifecycle.time, "monotonic", iter([0, 0, 6]).__next__)
        with pytest.raises(ValueError, match="incomplete pane recovery.*right"):
            if operation == "open":
                workspace.open({})
            else:
                workspace.close()
    assert json.loads((tmp_path / "state.json").read_text())["pending"] == pending
    assert calls == []
    children["right"].update(script="/preview.py")
    assert workspace.open({})["created"] == []
    assert workspace.close() == {"closed": ["left", "right"], "skipped": []}
    assert [args["block_id"] for method, args in calls if method == "block.close"] == [
        "left",
        "right",
    ]
