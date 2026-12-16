"""The synthetic EPUB behind the ignored WebKit tests is a well-formed EPUB 3."""

import zipfile
from pathlib import Path
from xml.etree import ElementTree

from corpora_cli.tui.tests import make_test_epub

XHTML = "{http://www.w3.org/1999/xhtml}"


def test_writes_a_reproducible_epub_with_a_nav_toc(tmp_path: Path):
    first = make_test_epub.write_epub(tmp_path / "a.epub")
    second = make_test_epub.write_epub(tmp_path / "b.epub")
    assert first.read_bytes() == second.read_bytes()

    with zipfile.ZipFile(first) as archive:
        names = archive.namelist()
        assert names[0] == "mimetype"
        assert archive.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert archive.read("mimetype") == b"application/epub+zip"
        nav = ElementTree.fromstring(archive.read("OEBPS/nav.xhtml"))
        targets = [a.get("href") for a in nav.iter(f"{XHTML}a")]
        assert targets == [f"chapter{i}.xhtml" for i in range(1, len(make_test_epub.CHAPTERS) + 1)]
        documents = ["META-INF/container.xml", "OEBPS/content.opf"]
        for name in [*documents, *(f"OEBPS/{t}" for t in targets)]:
            ElementTree.fromstring(archive.read(name))


def test_gesture_phrases_sit_in_chapter_one_paragraphs_one_and_two():
    _, paragraphs = make_test_epub.CHAPTERS[0]
    first_sentences = paragraphs[0].split(". ")
    assert make_test_epub.GESTURE_FIRST in first_sentences[-1]
    assert make_test_epub.GESTURE_FIRST not in first_sentences[0]
    assert make_test_epub.GESTURE_SECOND in paragraphs[1].split(". ")[0]
