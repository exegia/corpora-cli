"""Write an original CC0 two-chapter EPUB with one local illustration."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

CHAPTERS = (
    ("harbor", "Harbor at Dawn", "Café windows glowed beside the quay. Zoë sketched a gull."),
    ("garden", "The Night Garden", "Under the moon, 雪 shimmered on the rosemary. A moth rested."),
)
CONTAINER = """<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles>
<rootfile full-path="EPUB/book.opf" media-type="application/oebps-package+xml"/>
</rootfiles>
</container>"""
JACKET = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 80">
<title>Moon above a wave</title><rect width="120" height="80" fill="#172b46"/>
<circle cx="82" cy="22" r="12" fill="#ffe291"/>
<path d="M0 58 Q30 38 60 58 T120 58 V80 H0Z" fill="#509baf"/></svg>"""


def xhtml(title: str, body: str) -> str:
    return (
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en">'
        f"<head><title>{title}</title></head><body>{body}</body></html>"
    )


def write_epub(path: Path) -> None:
    items = []
    spine = []
    links = []
    files = {"META-INF/container.xml": CONTAINER, "EPUB/moon.svg": JACKET}
    for slug, title, sentence in CHAPTERS:
        items.append(f'<item id="{slug}" href="{slug}.xhtml" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="{slug}"/>')
        links.append(f'<li><a href="{slug}.xhtml#heading">{title}</a></li>')
        illustration = '<img src="moon.svg" alt="Moon above a wave"/>' if slug == "garden" else ""
        body = f'<h1 id="heading">{title}</h1><p>{sentence}</p>{illustration}'
        files[f"EPUB/{slug}.xhtml"] = xhtml(title, body)

    files["EPUB/nav.xhtml"] = xhtml(
        "Contents", f'<nav epub:type="toc"><ol>{"".join(links)}</ol></nav>'
    )
    files["EPUB/book.opf"] = f"""<package version="3.0" unique-identifier="book-id"
 xmlns="http://www.idpf.org/2007/opf">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="book-id">urn:uuid:797d9384-58fc-48bc-a961-d08107bb0536</dc:identifier>
<dc:title>Harbor and Garden</dc:title><dc:language>en</dc:language>
<dc:creator>Corpora demo</dc:creator>
<dc:rights>CC0-1.0</dc:rights><meta property="dcterms:modified">2026-12-09T00:00:00Z</meta>
</metadata><manifest>
<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>
<item id="moon" href="moon.svg" media-type="image/svg+xml"/>
{"".join(items)}</manifest><spine>{"".join(spine)}</spine></package>"""
    with ZipFile(path, "x") as archive:
        archive.writestr(ZipInfo("mimetype"), "application/epub+zip", compress_type=ZIP_STORED)
        for member, content in files.items():
            archive.writestr(ZipInfo(member), content.encode("utf-8"), compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New EPUB filename")
    write_epub(parser.parse_args().output)
