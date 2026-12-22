"""Check and retrieve against corpora-ref's URN-pinned JSON shapes.

These tests need the corpora-ref submodule installed into the environment
(`uv pip install ./corpora-ref`); they skip when it is absent so the suite
still passes with the submodule directory empty.
"""

import json

import pytest

from corpora_cli import cli

pytest.importorskip("corpora_ref")

URN = "urn:cts:demo:group.work.r1:"
TEXT = "😀 Before. Linked words. After."


def fixture(tmp_path):
    start = TEXT.index("Linked words")
    endpoint = {
        "urn": URN,
        "locators": [
            {
                "stream_id": "body",
                "start": start,
                "end": start + 12,
                "exact": "Linked words",
                "prefix": "Before. ",
                "suffix": ". After.",
                "normalization": "preserve",
            }
        ],
    }
    snapshot = {"urn": URN, "stream_id": "body", "text": TEXT}
    reference = {
        "id": "11111111-1111-1111-1111-111111111111",
        "source": endpoint,
        "target": {"urn": "urn:cts:demo:group.other:", "locators": []},
        "relationship": "core:related",
        "provenance": {"origin": "manual", "agent_id": "local-reader", "method": "selection"},
        "resolution": "unresolved",
    }
    paths = {}
    for name, value in (("endpoint", endpoint), ("snapshot", snapshot), ("reference", reference)):
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return paths, reference


def test_check_preserves_identity_without_claiming_resolution(tmp_path, capsys):
    paths, reference = fixture(tmp_path)
    assert cli.main(["references", "check", str(paths["reference"])]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["id"] == reference["id"]
    assert result["resolution"] == "unresolved" and result["review"] == "pending"


def test_retrieve_unicode_exact_quote(tmp_path, capsys):
    paths, _ = fixture(tmp_path)
    assert (
        cli.main(
            ["references", "retrieve", str(paths["endpoint"]), "--snapshot", str(paths["snapshot"])]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"text": "Linked words"}


@pytest.mark.parametrize(
    "change",
    [
        {"urn": URN.replace(".r1:", ".r2:")},
        {"urn": URN.replace("group.work", "group.other")},
        {"quote": "Wrong words!"},
        {"prefix": "wrong context"},
    ],
)
def test_stale_selection_never_relocates(tmp_path, capsys, change):
    paths, _ = fixture(tmp_path)
    data = json.loads(paths["endpoint"].read_text(encoding="utf-8"))
    for key, value in change.items():
        if key in ("quote", "prefix"):
            data["locators"][0]["exact" if key == "quote" else key] = value
        else:
            data[key] = value
    paths["endpoint"].write_text(json.dumps(data, ensure_ascii=False))
    assert (
        cli.main(
            ["references", "retrieve", str(paths["endpoint"]), "--snapshot", str(paths["snapshot"])]
        )
        == 1
    )
    assert capsys.readouterr().out == ""


def test_bad_json_is_usage_error(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"id": "wrong"}')
    with pytest.raises(SystemExit) as exc:
        cli.main(["references", "check", str(path)])
    assert exc.value.code == 2
