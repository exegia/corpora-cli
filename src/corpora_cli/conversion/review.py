"""Local TEI review and signed imports of a new version into an existing corpus."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

import typer

from corpora_cli import ui
from corpora_cli.conversion.handoff import HandoffError, RemoteError, digest, request
from corpora_cli.sidecar.jobs import DOCUMENT_TYPES, JobError, run_review_job
from corpora_cli.validation import archive, core

edit_app = typer.Typer(name="edit", help="Review TEI locally, rebuild and publish a new version.")
MAX_BYTES = 200_000_000


def _progress(event: dict) -> None:
    if event["type"] == "progress" or (
        event["type"] == "diagnostic" and event.get("code") == "console"
    ):
        ui.note(event["message"])
    elif event["type"] == "diagnostic" and event["severity"] != "info":
        (ui.error if event["severity"] == "error" else ui.warn)(event["message"])


def _run(
    operation: str,
    source: Path,
    output: Path | None = None,
    document_type: str | None = None,
) -> dict:
    """Run one job until it succeeds; report anything else and exit."""
    source = source.expanduser()
    if not source.is_file():
        raise ui.fail(f"Source file not found: {source}")
    try:
        result = run_review_job(
            operation,
            source,
            output.expanduser() if output is not None else None,
            _progress,
            expected_sha256=digest(source) if operation == "tei_to_corpus" else None,
            document_type=document_type,
        )
    except JobError as exc:
        raise ui.fail(exc.message) from exc
    except OSError as exc:
        ui.error(f"Cannot run the review job: {exc}")
        raise typer.Exit(1) from exc
    if result["outcome"] == "cancelled":
        raise typer.Exit(130)
    if result["outcome"] != "succeeded":
        error = result["error"]
        ui.error(error["message"])
        if "staging_path" in error:
            ui.error(f"Inspect staging directory: {error['staging_path']}")
        raise typer.Exit(1)
    return result


@edit_app.command()
def detect(source: Path) -> None:
    """Print the document type Core proposes for a source, with its evidence, as JSON."""
    print(json.dumps(_run("detect", source)["detection"], ensure_ascii=False, indent=2))


@edit_app.command()
def prepare(
    source: Path,
    output: Annotated[Path, typer.Option("-o", "--output")],
    document_type: Annotated[
        str | None,
        typer.Option(
            "--type", help=f"Document type, instead of detecting it: {', '.join(DOCUMENT_TYPES)}."
        ),
    ] = None,
) -> None:
    """Write a new TEI folder. Edit text.xml and keep the accompanying reports."""
    if document_type is not None and document_type not in DOCUMENT_TYPES:
        raise ui.fail(f"--type must be one of {', '.join(DOCUMENT_TYPES)}.")
    print(_run("source_to_tei", source, output, document_type)["outputs"][0]["path"])


@edit_app.command()
def build(folder: Path, output: Annotated[Path, typer.Option("-o", "--output")]) -> None:
    """Build and validate a new .corpus from the reviewed folder without replacing it."""
    print(_run("tei_to_corpus", folder / "text.xml", output)["outputs"][0]["path"])


def _publish(
    path: Path,
    api: str,
    token: str,
    corpus: UUID,
    revision: int,
    sequence: int,
    parent: str,
    operation: UUID,
) -> dict:
    # Validate, hash and stream the very same bytes, even if the user replaces the file.
    with tempfile.TemporaryDirectory(prefix="corpora-version-") as tmp:
        snapshot = Path(tmp) / path.name
        shutil.copyfile(path, snapshot)
        size = snapshot.stat().st_size
        if not 0 < size <= MAX_BYTES:
            raise HandoffError("The archive must contain 1 to 200,000,000 bytes.")
        if archive.validate(snapshot).get("valid") is not True:
            raise HandoffError("Core validation failed. Nothing was uploaded.")
        uploads = api + "/v1/corpus-uploads"
        meta = {"filename": path.name, "size": size, "sha256": digest(snapshot)}
        ticket = request("POST", uploads, token=token, payload=meta)
        upload_id = str(UUID(ticket["upload_id"]))
        if ticket["state"] != "pending" or any(ticket[k] != v for k, v in meta.items()):
            raise HandoffError("The upload ticket does not match the validated archive.")
        # Only the signed URL authorizes this PUT. Never forward the user's bearer token.
        request("PUT", ticket["upload_url"], file=snapshot)
        url = f"{uploads}/{upload_id}"
        stored = request("POST", url + "/complete", token=token)
        if (
            stored["state"] != "uploaded"
            or stored["upload_id"] != upload_id
            or any(stored[k] != v for k, v in meta.items())
        ):
            raise HandoffError("Storage did not confirm the validated archive.")

    imports = f"{api}/v1/corpora/{corpus}/imports"
    payload = {
        "operation_id": str(operation),
        "expected_revision": revision,
        "upload_id": upload_id,
        "expected_sequence": sequence,
        "expected_parent_sha": parent,
    }
    try:
        receipt = request("POST", imports, token=token, payload=payload)
    except HandoffError as exc:
        if isinstance(exc, RemoteError) and exc.status < 500:
            raise
        receipt = request("GET", f"{imports}/{operation}", token=token)
    if receipt["operation_id"] != str(operation) or receipt["corpus_id"] != str(corpus):
        raise HandoffError("The import receipt has the wrong identity.")
    if receipt["state"] != "completed":
        raise HandoffError(
            f"Import {operation} is {receipt['state']}. Check {imports}/{operation}."
        )
    if receipt["sequence"] != sequence + 1:
        raise HandoffError("Unexpected version number in the import receipt.")
    try:
        request("POST", url + "/verified", token=token)
    except (HandoffError, ValueError):
        ui.warn("Version saved, but reporting local validation failed. Do not publish again.")
    return receipt


@edit_app.command()
def publish(
    corpus_file: Path,
    corpus_id: Annotated[UUID, typer.Option(help="Existing corpus UUID.")],
    revision: Annotated[int, typer.Option(min=1, help="Metadata revision before editing.")],
    sequence: Annotated[int, typer.Option(min=1, help="Version number before editing.")],
    parent: Annotated[str, typer.Option(help="Commit SHA of the version you edited.")],
    operation_id: Annotated[
        UUID | None, typer.Option(help="Reuse only for identical retries.")
    ] = None,
    api_url: Annotated[str, typer.Option(help="Corpora API origin.")] = "https://api.exegia.co",
) -> None:
    """Validate and upload a new version using CORPORA_USER_TOKEN. Print the JSON receipt."""
    token = os.environ.get("CORPORA_USER_TOKEN")
    if not token:
        raise ui.fail("Set CORPORA_USER_TOKEN to your signed-in user's access token.")
    if not re.fullmatch("[0-9a-f]{40}", parent):
        raise ui.fail("Use the 40 lowercase hex characters of the version commit.")
    path = corpus_file.expanduser()
    if path.suffix != ".corpus" or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ui.fail("Choose a nonempty .corpus file up to 200,000,000 bytes.")
    operation = operation_id or uuid4()
    ui.note(f"Operation ID: {operation}")
    try:
        receipt = _publish(
            path, api_url.rstrip("/"), token, corpus_id, revision, sequence, parent, operation
        )
    except (core.CoreUnavailableError, core.CoreRequestError) as exc:
        raise ui.fail(str(exc)) from exc
    except (core.CoreFailureError, HandoffError, OSError) as exc:
        if isinstance(exc, RemoteError) and exc.status == 409:
            ui.error("Version conflict. Check the current head and metadata before retrying.")
        else:
            ui.error(str(exc))
        raise typer.Exit(1) from exc
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        ui.error("Invalid upload response. Check the operation status before retrying.")
        raise typer.Exit(1) from exc
    print(json.dumps(receipt))
