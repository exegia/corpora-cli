"""Build a Core QA preview and open it beside the archived EPUB in local Rex."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lifecycle import Comparison, locked_record, save
from projection import project
from selection import prepare_selection, qa_identity


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="unpacked local Core EPUB v2 bundle")
    parser.add_argument(
        "preview", type=Path, help="new directory for the generated HTML and assets"
    )
    parser.add_argument("--core", type=Path, help="local Core checkout for a new preview")
    parser.add_argument(
        "--sql", action="store_true", help="inspect the export in a Leaf SQLite pane"
    )
    parser.add_argument("--close", action="store_true", help="close only owned comparison panes")
    parser.add_argument("--adopt-receipt", type=Path, help="saved JSON output from the first slice")
    parser.add_argument("--session", default=os.getenv("REX_SESSION") or os.getenv("REX_BLOCK"))
    parser.add_argument("--client", help="attached Mac client ID to show the new tab")
    args = parser.parse_args()
    if not args.session:
        parser.error("pass --session or run inside a Rex pane")

    rex = shutil.which(os.getenv("CORPORA_REX_BIN") or "rex")
    if not rex:
        parser.error("install Rex or set CORPORA_REX_BIN")
    bundle = args.bundle.resolve()
    preview = args.preview.resolve()
    server = json.loads(subprocess.check_output([rex, "whoami", "--json"]))
    if not server["endpoint"].startswith("unix://"):
        parser.error("select the local Rex Unix-socket server to open files on this Mac")
    client = [rex, "-S", server["endpoint"]]
    session = json.loads(
        subprocess.check_output([*client, "session", "inspect", args.session, "--json"])
    )["session_id"]
    with locked_record(server, session, bundle) as directory:
        record = directory / "state.json"
        state = json.loads(record.read_text()) if record.exists() else {"panes": {}}
        comparison = Comparison(client, session, server["host_id"], directory, state)
        if state.get("preview", str(preview)) != str(preview):
            parser.error(f"this comparison uses preview directory {state['preview']}")
        if args.close:
            if args.adopt_receipt:
                parser.error("adopt the first-slice comparison before closing it")
            result = comparison.close() if record.exists() else {"closed": [], "skipped": []}
            if result["skipped"]:
                state["retain_preview"] = True
                save(directory, state)
            if state.get("protected_preview") and not state.get("retain_preview"):
                for name in ("protected_preview", "private_qa"):
                    path = state.pop(name, None)
                    if path and Path(path).parent == directory and Path(path).is_dir():
                        shutil.rmtree(path)
                save(directory, state)
        else:
            original = bundle / "sources/original.epub"
            manifest_data = (bundle / "manifest.json").read_bytes()
            manifest = json.loads(manifest_data)
            if manifest.get("format") != "corpora-epub-to-tf/2":
                parser.error("expected a Core EPUB v2 export")
            with original.open("rb") as stream:
                if (
                    hashlib.file_digest(stream, "sha256").hexdigest()
                    != manifest["source"]["sha256"]
                ):
                    parser.error("archived EPUB differs from the source recorded in the bundle")
            if preview.is_relative_to(bundle):
                parser.error("choose a preview directory outside the input bundle")
            export = hashlib.sha256(manifest_data).hexdigest()
            if state.get("export", export) != export:
                parser.error(
                    "the export has changed; use a separate bundle path for a new comparison"
                )
            leaf = shutil.which("leaf")
            if not leaf:
                parser.error("install leaf on PATH")
            commands = {
                "reader": [leaf, "open", str(original)],
                "preview": [
                    sys.executable,
                    str(Path(__file__).resolve().with_name("preview.py")),
                    leaf,
                    str(preview),
                ],
            }
            state.update(export=export, preview=str(preview))
            if not record.exists() and args.adopt_receipt:
                if not (preview / "index.html").is_file():
                    parser.error("the first-slice preview is missing")
                comparison.adopt(json.loads(args.adopt_receipt.read_text()), commands)
            elif not record.exists() or not (preview / "index.html").is_file():
                build_preview(bundle, preview, args.core)
                save(directory, state)
            rendering = preview
            if not (preview / "corpora-export.json").is_file():
                # First-slice QA folders predate provenance records. Re-render privately;
                # never claim an unverified legacy page belongs to this bundle.
                rendering = directory / f"core-qa-{export}"
                if not rendering.exists():
                    build_preview(bundle, rendering, args.core)
                state["private_qa"] = str(rendering)
            protected = prepare_selection(bundle, rendering, directory)
            sandbox = Path("/usr/bin/sandbox-exec")
            if not sandbox.is_file():
                parser.error("this local Mac preview requires sandbox-exec for the EPUB reader")
            if state.get("protected_preview") != str(protected):
                comparison.close({"reader", "preview"})
                state["protected_preview"] = str(protected)
                save(directory, state)
            commands["preview"][-1] = str(protected)
            commands["reader"] = [
                "/usr/bin/env",
                f"XDG_DATA_HOME={directory / 'reader-data'}",
                str(sandbox),
                "-p",
                "(version 1)(allow default)(deny network*)",
                *commands["reader"],
            ]
            if args.sql:
                database = project(bundle, directory)
                if (
                    state.get("database", str(database)) != str(database)
                    and "sql" in state["panes"]
                ):
                    parser.error(
                        "the projected export changed; close the previous comparison first"
                    )
                state["database"] = str(database)
                commands["sql"] = [leaf, "open", str(database)]
            result = comparison.open(commands)
            if args.sql:
                result.update(database=str(database), sql_block_id=result["block_ids"][-1])
        print(json.dumps(result), flush=True)
        if args.client and not args.close:
            subprocess.run(
                [
                    *client,
                    "-C",
                    args.client,
                    "do",
                    "session.select",
                    f"session_id={session}",
                    f"window_id={result['window_id']}",
                ],
                stdout=sys.stderr,
                check=True,
            )
    return 0


def build_preview(bundle, preview, core):
    if preview.exists():
        raise ValueError(
            "preview directory already exists; use the original launcher receipt "
            "to adopt an existing comparison, or choose a fresh preview directory"
        )
    if not core:
        raise ValueError("pass --core to build a new comparison preview")
    project = core.resolve() / "packages/epub-to-tf"
    with TemporaryDirectory(dir=preview.parent) as staging:
        output = Path(staging) / "qa"
        output.mkdir(mode=0o700)
        subprocess.run(
            [
                "uv",
                "run",
                "--offline",
                "--no-sync",
                "--project",
                project,
                "python",
                project / "tools/qa_browser.py",
                bundle,
                output,
            ],
            stdout=sys.stderr,
            check=True,
        )
        (output / "corpora-export.json").write_text(json.dumps(qa_identity(bundle, output)))
        output.rename(preview)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(str(exc))
