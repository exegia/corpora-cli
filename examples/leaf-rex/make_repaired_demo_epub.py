"""Write a CC0 repair fixture from the standard two-chapter demo EPUB."""

import argparse
import tempfile
from pathlib import Path
from zipfile import ZipFile

from make_demo_epub import write_epub

TRAP_URL = "http://127.0.0.1:49271/leaf-external-probe.png"


def write_repair_fixture(path: Path) -> None:
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory) / "base.epub"
        write_epub(base)
        with ZipFile(base) as source, ZipFile(path, "x") as output:
            for info in source.infolist():
                data = source.read(info)
                if info.filename == "EPUB/garden.xhtml":
                    body = (
                        '<p id="collision">Opening 🌙.</p>'
                        '<h2 id="collision">Moon 🪴</h2>'
                        "<p>Between markers.</p><h2>Moon 🪴</h2>"
                    )
                    text = data.decode().replace("<body>", "<body>" + body)
                    style = f"<style>body {{ background-image: url('{TRAP_URL}'); }}</style>"
                    data = text.replace("</head>", style + "</head>").encode()
                output.writestr(info, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    write_repair_fixture(parser.parse_args().output)
