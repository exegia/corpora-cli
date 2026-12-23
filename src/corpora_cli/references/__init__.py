"""Offline reference validation/retrieval; no database or publication authority.

The core is `corpora_ref.linking` (the corpora-ref submodule): identity is a
revision-pinned CTS URN and a snapshot is one named stream of text, built from
a CEX corpus or supplied directly. The core returns typed failures; this layer
maps them to the documented exit codes: a stale, missing or ambiguous
selection is exit 1 with no stdout (nothing is relocated), malformed input is
exit 2.
"""

import json
from pathlib import Path
from typing import Annotated

import typer

from corpora_cli import ui

app = typer.Typer(
    name="references",
    help="Select text, create a manual link, check JSON or retrieve an exact passage offline.",
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _core():
    try:
        import corpora_ref
    except ImportError as exc:
        raise ui.fail(
            "The reference-linking core is missing. Initialise the corpora-ref "
            "submodule and install it (uv pip install ./corpora-ref), or "
            "reinstall corpora-cli."
        ) from exc
    return corpora_ref


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ui.fail(f"cannot read input: {path}") from exc


def _write(payload: str, output: Path | None):
    if output is None:
        typer.echo(payload)
        return
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            stream.write(payload + "\n")
    except OSError as exc:
        raise ui.fail(f"cannot create {output}; existing files are never overwritten") from exc


def _snapshot(core, path: Path):
    try:
        value = json.loads(_read(path))
        return core.TextSnapshot(
            urn=core.CtsUrn.from_string(value["urn"]),
            stream_id=value["stream_id"],
            text=value["text"],
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise ui.fail("invalid snapshot JSON") from exc


def _endpoint(core, path: Path):
    try:
        value = json.loads(_read(path))
        if not isinstance(value, dict):
            raise ValueError("an endpoint is a JSON object")
        return core.Endpoint.from_dict(value)
    except (ValueError, KeyError, TypeError) as exc:
        raise ui.fail("invalid endpoint JSON") from exc


def _stale(core, result):
    """Exit 1 on a stale, missing or ambiguous selection; never relocate."""
    if isinstance(result, (core.QuoteNotFound, core.AmbiguousQuote)):
        ui.log("Quote is missing or ambiguous. Supply exact --start and --end bounds.")
        raise typer.Exit(1)
    if isinstance(result, core.StaleSelection):
        ui.log("Selection is stale, ambiguous or unavailable. Nothing was relocated.")
        raise typer.Exit(1)
    if isinstance(result, core.LinkFailure):
        raise ui.fail(result.message)
    return result


@app.command("select")
def select(
    snapshot: Annotated[Path, typer.Option("--snapshot", help="Trusted full text snapshot JSON.")],
    quote: Annotated[
        str | None, typer.Option("--quote", help="Exact quote; must be unique without bounds.")
    ] = None,
    start: Annotated[
        int | None, typer.Option("--start", help="Zero-based Unicode-scalar start offset.")
    ] = None,
    end: Annotated[
        int | None, typer.Option("--end", help="Exclusive Unicode-scalar end offset.")
    ] = None,
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="New endpoint JSON file; default stdout.")
    ] = None,
):
    """Select an exact passage in a pinned stream; ambiguous quotes fail."""
    core = _core()
    value = _snapshot(core, snapshot)
    endpoint = _stale(core, core.select(value, quote=quote, start=start, end=end))
    _write(json.dumps(endpoint.to_dict(), ensure_ascii=False), output)


@app.command("create")
def create(
    source: Annotated[Path, typer.Option("--source", help="Selected source endpoint JSON.")],
    target: Annotated[
        Path,
        typer.Option("--target", help="Target endpoint JSON; unknown targets remain unresolved."),
    ],
    source_snapshot: Annotated[
        Path, typer.Option("--source-snapshot", help="Trusted source stream snapshot.")
    ],
    creator: Annotated[
        str, typer.Option("--creator", help="Local creator attribution; not authenticated review.")
    ],
    target_snapshot: Annotated[
        Path | None, typer.Option("--target-snapshot", help="Required to verify a text target.")
    ] = None,
    relationship: Annotated[
        str, typer.Option("--relationship", help="Relationship type.")
    ] = "core:related",
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="New reference JSON file; default stdout.")
    ] = None,
):
    """Create a stable-ID manual link; review stays pending and publication draft."""
    core = _core()
    reference = _stale(
        core,
        core.create(
            source=_endpoint(core, source),
            target=_endpoint(core, target),
            source_snapshot=_snapshot(core, source_snapshot),
            target_snapshot=(
                _snapshot(core, target_snapshot) if target_snapshot is not None else None
            ),
            relationship=relationship,
            creator=creator,
        ),
    )
    if reference.resolution == "unresolved":
        ui.warn("Target retained as unresolved; exact passage or work identity is unverified.")
    _write(reference.to_json(), output)


@app.command("check")
def check(reference: Annotated[Path, typer.Argument(help="Reference JSON file.")]):
    """Validate fields and lifecycle invariants; print unchanged reference JSON.

    This checks the model, not whether a target exists or a reviewer approved it.
    """
    core = _core()
    value = core.check(_read(reference).decode("utf-8", errors="replace"))
    if isinstance(value, core.LinkFailure):
        raise ui.fail("invalid reference JSON or lifecycle fields")
    typer.echo(value.to_json())


@app.command("retrieve")
def retrieve(
    endpoint: Annotated[Path, typer.Argument(help="Exact text endpoint JSON file.")],
    snapshot: Annotated[Path, typer.Option("--snapshot", help="Trusted full text snapshot JSON.")],
):
    """Verify pinned identity, offsets, quote and context; print selected text JSON."""
    core = _core()
    text = _stale(
        core,
        core.retrieve(_endpoint(core, endpoint), _snapshot(core, snapshot)),
    )
    typer.echo(json.dumps({"text": text}, ensure_ascii=False))
