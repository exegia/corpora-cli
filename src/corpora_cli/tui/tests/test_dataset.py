"""The page view reads a /3 EPUB bundle: its TF hierarchy and the TEI behind it."""

import io
import json
from pathlib import Path

import pytest

from corpora_cli.tui import dataset
from corpora_cli.tui.dataset import ExportedPages, TeiIndex, read_tf, render_passive
from corpora_cli.validation import core

HEADER = "@converter=test\n@valueType=str\n@writtenBy=Text-Fabric\n\n"

# Two divisions: a heading and a paragraph of two sentences, then one sentence.
TEI = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc/></teiHeader>'
    '<text><body><div type="section" n="1"><head><s><w>One</w></s></head>'
    '<p n="1" style="color:red"><s><w>Alpha</w> <hi rend="italic"><w>beta</w></hi>.</s>'
    ' <s><cl><w>Gamma</w></cl> <ref target="javascript:alert(1)"><w>delta</w></ref>'
    '<graphic url="http://example.invalid/x.png"/>.</s></p></div>'
    '<div type="section" n="2"><p n="1"><s><w>Epsilon</w>&amp;<lb/><w>zeta</w></s></p></div>'
    "</body></text></TEI>"
)
DIV1 = "/*/*[2]/*/*[1]"
DIV2 = "/*/*[2]/*/*[2]"
P1 = f"{DIV1}/*[2]"
S1, S2 = f"{P1}/*[1]", f"{P1}/*[2]"
P2 = f"{DIV2}/*"
WORDS = [
    f"{DIV1}/*[1]/*/*",
    f"{S1}/*[1]",
    f"{S1}/*[2]/*",
    f"{S2}/*[1]/*",
    f"{S2}/*[2]/*",
    f"{P2}/*/*[1]",
    f"{P2}/*/*[3]",
]
# Slots 1-7, then section 8-9, heading 10, paragraph 11-12, sentence 13-16.
OTYPE = "1-7\tword\n8-9\tsection\n10\theading\n11-12\tparagraph\n13-16\tsentence\n"
OSLOTS = "8\t1-5\n6-7\n1\n2-5\n6-7\n1\n2-3\n4-5\n6-7\n"
PATHS = [*WORDS, DIV1, DIV2, f"{DIV1}/*[1]", P1, P2, f"{DIV1}/*[1]/*", S1, S2, f"{P2}/*"]


def feature(kind: str, body: str) -> str:
    return f"@{kind}\n{HEADER}{body}"


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    tf = tmp_path / "tei-to-tf" / "tf"
    tf.mkdir(parents=True)
    files = {
        "otype": feature("node", OTYPE),
        "oslots": feature("edge", OSLOTS),
        "source_path": feature("node", "\n".join(PATHS) + "\n"),
        "text": feature("node", "One\nAlpha\nbeta\nGamma\ndelta\nEpsilon\nzeta\n"),
        "after": feature("node", "\\n\n \n.\\n\n \n.\\n\n&\n.\n"),
        "label": feature("node", "8\tOne\n11\t1\n"),
    }
    for name, body in files.items():
        (tf / f"{name}.tf").write_text(body, encoding="utf-8")
    (tmp_path / "document.tei.xml").write_text(TEI, encoding="utf-8")
    manifest = {
        "format": dataset.FORMAT,
        "outputs": {"tei": "document.tei.xml", "tf": "tei-to-tf/tf"},
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path


@pytest.fixture
def no_core(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise core.CoreUnavailableError("Core is not installed.")

    monkeypatch.setattr(core, "read", unavailable)


def pages(bundle: Path) -> ExportedPages:
    manifest = json.loads((bundle / "manifest.json").read_text("utf-8"))
    return ExportedPages(bundle, manifest, bundle / "unused.zip")


def test_tf_files_expand_ranges_implicit_nodes_and_escapes(tmp_path):
    node = tmp_path / "f.tf"
    node.write_text(feature("node", "3-4\ta\\tb\nc\\\\n\n7\t\n"), encoding="utf-8")
    assert read_tf(node) == {3: "a\tb", 4: "a\tb", 5: "c\\n", 7: ""}
    edge = tmp_path / "e.tf"
    edge.write_text(feature("edge", "5\t1,3-4\n2\n"), encoding="utf-8")
    assert read_tf(edge) == {5: [1, 3, 4], 6: [2]}


def test_element_paths_follow_lxml_getpath():
    markup = (
        b'<r xmlns="urn:a" xmlns:x="urn:x"><a/><x:b/><x:b/><c xmlns="">'
        b"<d/><d/><e/></c><f><g/></f></r>"
    )
    tei = TeiIndex(markup)
    assert tei.paths == [
        "/*",
        "/*/*[1]",
        "/*/x:b[1]",
        "/*/x:b[2]",
        "/*/c",
        "/*/c/d[1]",
        "/*/c/d[2]",
        "/*/c/e",
        "/*/*[5]",
        "/*/*[5]/*",
    ]
    assert tei.fragment(4) == b'<c xmlns=""><d/><d/><e/></c>'
    assert tei.fragment(2) == b"<x:b/>"


def test_fragments_keep_original_bytes_and_self_closing_children():
    source = '<body>é<p title="a > b">A<br/></p><p>B &amp; C</p></body>'.encode()
    tei = TeiIndex(source)
    assert [tei.fragment(i) for i in range(4)] == [
        source,
        b'<p title="a > b">A<br/></p>',
        b"<br/>",
        b"<p>B &amp; C</p>",
    ]


def test_tree_follows_tei_nesting_with_tf_types_and_labels(bundle, no_core):
    view = pages(bundle)
    root = view.page(0, 0)
    assert root["rows"] == [
        {"id": 8, "label": "section One #8", "branch": True},
        {"id": 9, "label": "section Epsilon&zeta. #9", "branch": True},
    ]
    assert "detail" not in root
    division = view.page(8, 0)
    assert [row["label"] for row in division["rows"]] == [
        "heading One #10",
        "paragraph 1 · Alpha beta. Gamma delta. #11",
    ]
    # Words inside inline markup (hi, cl, ref) belong to their sentence.
    assert [row["id"] for row in view.page(15, 0)["rows"]] == [4, 5]
    assert view.page(4, 0)["rows"] == []


def test_detail_shows_tei_fragment_node_text_and_feature_warning(bundle, no_core):
    detail = pages(bundle).page(14, 0)["detail"]
    assert detail["origin"] == "TEI document.tei.xml"
    assert detail["html"] == '<s><w>Alpha</w> <hi rend="italic"><w>beta</w></hi>.</s>'
    assert detail["text"] == "Alpha beta.\n"
    assert detail["features"] == {}
    assert detail["featureWarning"] == "Core is not installed."


def test_detail_keeps_core_feature_values(bundle, monkeypatch):
    seen = {}

    def read(archive, view, **params):
        seen.update(archive=archive, view=view, **params)
        return {"otype": "sentence", "features": {"start": 3}}

    monkeypatch.setattr(core, "read", read)
    detail = pages(bundle).detail(14)
    assert detail["features"] == {"otype": "sentence", "start": 3}
    assert seen == {"archive": bundle / "unused.zip", "view": "node", "node": 14}


def test_pages_continue_past_the_page_size(bundle, no_core, monkeypatch):
    monkeypatch.setattr(dataset, "PAGE_SIZE", 1)
    view = pages(bundle)
    assert view.page(0, 0)["more"] == 1
    second = view.page(0, 1)
    assert [row["id"] for row in second["rows"]] == [9]
    assert second["more"] is None


def test_web_preview_is_passive_and_marks_nodes(bundle, no_core):
    view = pages(bundle)
    preview = view.web_preview(5)
    page = preview["html"]
    assert preview["title"] == "section One"
    assert page.startswith('<section data-tf-node="8"><h2 data-tf-node="10">')
    assert '<p data-tf-node="11"><span data-tf-node="14">Alpha <em>beta</em>.</span>' in page
    for unsafe in ("javascript", "example.invalid", "style", "color", "href", "src", "rend"):
        assert unsafe not in page
    second = view.web_preview(9)["html"]
    assert second == (
        '<section data-tf-node="9"><p data-tf-node="12">'
        '<span data-tf-node="16">Epsilon&amp;<br>zeta</span></p></section>'
    )


def test_render_drops_hidden_elements_and_unknown_attributes():
    tei = TeiIndex(
        b'<div onclick="x()"><head>T</head><script>bad()</script><pb n="2"/>'
        b'<list rend="numbered"><item>I</item></list><foo a="b">F</foo></div>'
    )
    assert render_passive(tei, 0, {0: 7}) == (
        '<section data-tf-node="7"><h2>T</h2><ol><li>I</li></ol><span>F</span></section>'
    )


def test_unsafe_bundle_paths_are_refused(bundle, no_core):
    manifest = json.loads((bundle / "manifest.json").read_text("utf-8"))
    manifest["outputs"]["tei"] = "../outside.xml"
    with pytest.raises(ValueError, match="Unsafe bundle path"):
        ExportedPages(bundle, manifest, bundle / "unused.zip")


def run_serve(bundle: Path, monkeypatch, requests: list[dict]) -> list[dict]:
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(json.dumps(r) + "\n" for r in requests)))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    dataset.serve(bundle)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_serve_answers_pages_and_previews(bundle, no_core, monkeypatch):
    replies = run_serve(
        bundle,
        monkeypatch,
        [{"node": 0}, {"node": 10, "offset": 0}, {"node": 8, "webPreview": True}],
    )
    assert [row["id"] for row in replies[0]["rows"]] == [8, 9]
    assert replies[1]["detail"]["text"] == "One\n"
    assert replies[2]["title"] == "section One"


def test_preview_needs_a_tei_division(bundle, no_core):
    view = pages(bundle)
    view.elements.pop(8)
    with pytest.raises(ValueError, match="TEI text"):
        view.web_preview(10)


@pytest.mark.parametrize("fmt", ["corpora-epub-to-tf/2", None])
def test_other_bundles_open_the_section_browser(bundle, monkeypatch, fmt):
    manifest = {"format": fmt} if fmt else {}
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert run_serve(bundle, monkeypatch, []) == [
        {"rows": [], "more": None, "sectionBrowser": True}
    ]
