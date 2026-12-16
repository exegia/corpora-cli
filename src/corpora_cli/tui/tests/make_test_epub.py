"""Write the small synthetic EPUB that the terminal app's ignored WebKit tests read.

    python src/corpora_cli/tui/tests/make_test_epub.py /tmp/synthetic.epub

The text is invented for these tests. The WebKit gestures in `src/preview.rs`
select phrases from the first two paragraphs of chapter one, so keep the
`GESTURE_*` phrases below and those constants in step.
"""

from __future__ import annotations

import sys
import zipfile
from html import escape
from pathlib import Path

TITLE = "Synthetic WebKit Fixture"

# Phrases the WebKit tests select: first inside the last sentence of chapter
# one's first paragraph, then from that sentence's end into the first sentence
# of the second paragraph.
GESTURE_FIRST = "harbour bell"
GESTURE_SECOND = "salt road"

CHAPTERS: list[tuple[str, list[str]]] = [
    (
        "The Keeper",
        [
            "Mira lit the copper lantern before the tide turned. The harbour bell was still.",
            "She took the salt road at noon. Nobody followed her to the old mill.",
            "The miller kept a ledger of every boat that passed. Its pages smelled of tar.",
        ],
    ),
    (
        "The Ledger",
        [
            "Each line in the ledger named a hull and a cargo. Some names were crossed out twice.",
            "Mira copied the oldest page by candlelight. Her hand cramped before dawn.",
            "At sunrise the gulls returned to the quay. She closed the book and slept.",
        ],
    ),
    (
        "The Return",
        [
            "A grey sloop came in on the evening wind. Its sail was patched with green cloth.",
            "The captain asked for the keeper by name. The miller pointed toward the hill.",
        ],
    ),
]

CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def chapter_xhtml(title: str, paragraphs: list[str]) -> str:
    body = "\n".join(f"    <p>{escape(text)}</p>" for text in paragraphs)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">
  <head><title>{escape(title)}</title></head>
  <body>
    <h1>{escape(title)}</h1>
{body}
  </body>
</html>
"""


def nav_xhtml() -> str:
    items = "\n".join(
        f'        <li><a href="chapter{i}.xhtml">{escape(title)}</a></li>'
        for i, (title, _) in enumerate(CHAPTERS, 1)
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"
      xml:lang="en" lang="en">
  <head><title>Contents</title></head>
  <body>
    <nav epub:type="toc" id="toc">
      <h1>Contents</h1>
      <ol>
{items}
      </ol>
    </nav>
  </body>
</html>
"""


def package_opf() -> str:
    manifest = "\n".join(
        f'    <item id="chapter{i}" href="chapter{i}.xhtml" media-type="application/xhtml+xml"/>'
        for i in range(1, len(CHAPTERS) + 1)
    )
    spine = "\n".join(f'    <itemref idref="chapter{i}"/>' for i in range(1, len(CHAPTERS) + 1))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" xml:lang="en">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:6f1d2c1e-3b0a-4c55-9d7e-0c2f5a1b7e10</dc:identifier>
    <dc:title>{escape(TITLE)}</dc:title>
    <dc:creator>Corpora test fixture</dc:creator>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
{manifest}
  </manifest>
  <spine>
{spine}
  </spine>
</package>
"""


def write_epub(path: Path) -> Path:
    """Write the EPUB to `path` with fixed timestamps, so the bytes are reproducible."""
    stamp = (2026, 1, 1, 0, 0, 0)

    def add(archive: zipfile.ZipFile, name: str, text: str, method=zipfile.ZIP_DEFLATED) -> None:
        info = zipfile.ZipInfo(name, stamp)
        info.compress_type = method
        archive.writestr(info, text.encode())

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        # The mimetype entry comes first and is stored uncompressed.
        add(archive, "mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        add(archive, "META-INF/container.xml", CONTAINER)
        add(archive, "OEBPS/content.opf", package_opf())
        add(archive, "OEBPS/nav.xhtml", nav_xhtml())
        for i, (title, paragraphs) in enumerate(CHAPTERS, 1):
            add(archive, f"OEBPS/chapter{i}.xhtml", chapter_xhtml(title, paragraphs))
    return path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} OUTPUT.epub")
    print(write_epub(Path(sys.argv[1])))
