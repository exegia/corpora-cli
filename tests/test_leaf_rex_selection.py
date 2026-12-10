import hashlib
import json
import runpy
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

SELECTION = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "examples/leaf-rex/selection.py")
)


def test_duplicate_headings_map_by_utf8_source_offsets():
    raw = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><body>🌙'
        '<h2 onclick="send()">Moon 🪴</h2><h2>Moon 🪴</h2>'
        '<a href="https://example.invalid/">offsite</a>'
        '<link rel="preconnect" href="https://example.invalid/"/>'
        '<img src="//example.invalid/track"/><img src="moon.svg"/>'
        "</body></html>"
    ).encode()
    location = {raw.index(b"<h2"): (192, "h2"), raw.rindex(b"<h2"): (194, "h2")}
    page = ET.fromstring(SELECTION["passive_xhtml"](raw, location))
    assert [(e.get("data-corpora-node"), e.text) for e in page.findall(".//{*}h2")] == [
        ("192", "Moon 🪴"),
        ("194", "Moon 🪴"),
    ]
    assert page.find(".//{*}h2").get("onclick") is None
    assert page.find(".//{*}a").get("href") is None
    assert page.find(".//{*}link").get("href") is None
    assert [im.get("src") for im in page.findall(".//{*}img")] == [None, "moon.svg"]
    with pytest.raises(ValueError, match="offset"):
        SELECTION["passive_xhtml"](raw, {3: (192, "h2")})


def test_mismatched_export_or_changed_tf_page_is_refused(tmp_path):
    qa = tmp_path / "qa"
    (qa / "tf-rendered").mkdir(parents=True)
    (qa / "index.html").write_text("index")
    tf = qa / "tf-rendered/0001.html"
    tf.write_text("rendered")
    sums = tmp_path / "checksums.json"
    sums.write_text(json.dumps({"manifest.json": hashlib.sha256(b"first").hexdigest()}))
    (qa / "corpora-export.json").write_text(json.dumps(SELECTION["qa_identity"](tmp_path, qa)))
    tf.write_text("different render")
    with pytest.raises(ValueError, match="recorded Core export"):
        SELECTION["prepare_selection"](tmp_path, qa, tmp_path)
    tf.write_text("rendered")
    sums.write_text("{}")
    with pytest.raises(ValueError, match="recorded Core export"):
        SELECTION["prepare_selection"](tmp_path, qa, tmp_path)
