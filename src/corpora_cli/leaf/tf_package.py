"""Prepare a validated corpus and keep the original source and full conversion separate."""

import hashlib
import io
import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from uuid import uuid4

from cfabric import Fabric
from corpus_validate import validate_archive
from corpus_validate.validator import MAX_ARCHIVE_BYTES


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(data, name):
    report = validate_archive(data, name)
    if not report["valid"]:
        raise ValueError("; ".join(report["reasons"]))
    return data


def pack(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in files:
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    return stream.getvalue()


def tf_files(root):
    hits = list(root.rglob("otype.tf"))
    if len(hits) != 1:
        raise ValueError("Expected exactly one Text-Fabric dataset")
    return [
        (p.name, p.read_bytes())
        for p in sorted(hits[0].parent.glob("*.tf"))
        if p.is_file() and not p.is_symlink()
    ]


def load_tf(data, name, directory):
    checked(data, name)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = [Path(n) for n in archive.namelist()]
        root = next(p.parent for p in members if p.name == "otype.tf")
        for path in members:
            if path.parent == root and path.suffix == ".tf":
                (directory / path.name).write_bytes(archive.read(path.as_posix()))
    api = Fabric(locations=str(directory), silent="deep").loadAll(silent="deep")
    if not api:
        raise ValueError("Context-Fabric could not open the corpus")
    return api


def prepare(source, output):
    source = source.resolve(strict=True)
    if output.exists() or (source.is_dir() and output.resolve().is_relative_to(source)):
        raise ValueError("Choose a new package directory outside the source")
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)
        package = work / "package"
        package.mkdir(mode=0o700)
        suffix = source.suffix.lower()
        tei_directory = source.is_dir() and not any(source.rglob("otype.tf"))
        if source.is_dir():
            if tei_directory:
                files = sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink())
                if not any(p.suffix.lower() in {".tei", ".xml"} for p in files):
                    raise ValueError("Expected a Text-Fabric dataset or TEI directory")
                source_bytes = pack(
                    (p.relative_to(source).as_posix(), p.read_bytes()) for p in files
                )
            else:
                source_bytes = pack(tf_files(source))
            source_name = source.name + ".zip"
        else:
            source_bytes = source.read_bytes()
            source_name = source.name
        (package / "source").write_bytes(source_bytes)
        raw = source_bytes
        raw_name = source_name
        artifacts = {"source": digest(source_bytes)}
        if tei_directory or (source.is_file() and suffix not in {".zip", ".corpus"}):
            if not tei_directory and suffix not in {".epub", ".xml", ".tei", ".pdf"}:
                raise ValueError("Expected TF, EPUB, TEI XML or PDF")
            original = work / "input" / source_name
            original.parent.mkdir()
            if tei_directory:
                original = original.parent
                with zipfile.ZipFile(io.BytesIO(source_bytes)) as snapshot:
                    snapshot.extractall(original)  # Members came from the local files above.
            else:
                original.write_bytes(source_bytes)
            bundle = work / "converted"
            subprocess.run(
                [os.getenv("CORPORA_BIN", "corpora"), "convert", original, "-o", bundle], check=True
            )
            artifact = pack(
                (p.relative_to(bundle).as_posix(), p.read_bytes())
                for p in bundle.rglob("*")
                if p.is_file() and not p.is_symlink()
            )
            (package / "conversion.zip").write_bytes(artifact)
            artifacts["conversion.zip"] = digest(artifact)
            raw, raw_name = pack(tf_files(bundle)), "converted.zip"
        compiled = work / "compiled"
        compiled.mkdir()
        load_tf(raw, raw_name, compiled)
        if raw_name.lower().endswith(".corpus"):
            corpus = raw
        else:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = [(n, archive.read(n)) for n in archive.namelist() if not n.endswith("/")]
            root = next(Path(n).parent for n, _ in entries if Path(n).name == "otype.tf")
            entries = [
                (n, d)
                for n, d in entries
                if not any(part in {".tf", ".cfm", ".cfr"} for part in Path(n).parts)
            ]
            entries.extend(
                ((root / p.relative_to(compiled)).as_posix(), p.read_bytes())
                for p in (compiled / ".cfr").rglob("*")
                if p.is_file()
            )
            corpus = checked(pack(entries), "dataset.corpus")
        if len(corpus) > MAX_ARCHIVE_BYTES:
            raise ValueError("Corpus exceeds Core's archive limit")
        (package / "dataset.corpus").write_bytes(corpus)
        (package / "package.json").write_text(
            json.dumps(
                {
                    "corpus": str(uuid4()),
                    "operation": str(uuid4()),
                    "title": source.stem,
                    "source_name": source_name,
                    "sha256": digest(corpus),
                    "artifacts": artifacts,
                }
            )
        )
        if output.exists():
            raise FileExistsError(output)
        package.rename(output)
