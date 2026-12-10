"""Write an original two-section Text-Fabric fixture, using Core's interpreter."""

import sys
from pathlib import Path

from tf.fabric import Fabric


def make_fixture(directory):
    directory.mkdir()
    words = ["Café", "🪴", "Café", "שָׁלוֹם", "e\u0301", "<&>"]
    after = ["  ", "\t", "\n", "\u00a0", " ", ""]
    written = Fabric(locations=str(directory), silent="deep").save(
        nodeFeatures={
            "otype": {**dict.fromkeys(range(1, 7), "word"), 7: "section", 8: "section"},
            "text": dict(enumerate(words, 1)),
            "after": dict(enumerate(after, 1)),
            "section": {7: "Garden", 8: "Letter"},
            "lemma": {1: "café", 3: "café"},
        },
        edgeFeatures={"oslots": {7: {1, 2, 3}, 8: {4, 5, 6}}},
        metaData={
            **{
                name: {"valueType": "str"}
                for name in ("otype", "text", "after", "section", "lemma", "oslots")
            },
            "otext": {
                "fmt:text-orig-full": "{text}{after}",
                "sectionTypes": "section",
                "sectionFeatures": "section",
            },
        },
    )
    if not written:
        raise ValueError("Could not generate the Leaf fixture")


if __name__ == "__main__":
    make_fixture(Path(sys.argv[1]))
