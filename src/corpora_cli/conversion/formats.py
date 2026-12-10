"""Source formats accepted by automatic conversion."""

from enum import StrEnum


class ConvertFormat(StrEnum):
    """Source formats corpora-core can convert to Text-Fabric."""

    EPUB = "epub"
    TEI = "tei"
    PDF = "pdf"


EXTENSION_FORMATS: dict[str, ConvertFormat] = {
    ".epub": ConvertFormat.EPUB,
    ".tei": ConvertFormat.TEI,
    ".xml": ConvertFormat.TEI,
    ".pdf": ConvertFormat.PDF,
}
