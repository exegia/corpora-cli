"""Private storage and owner-job lookup for the Completed pane."""

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from corpora_cli.conversion.handoff import (
    HandoffError,
    digest,
    exclusive_handoff,
    read_owner_job,
    request,
)


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    path = Path(base) / "corpora/tui"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def current_owner(api: str) -> str:
    token = os.environ.get("CORPORA_USER_TOKEN")
    if not token:
        return ""
    return str(request("GET", api + "/v1/auth/me", token=token)["user_id"])


def local_owner(row: dict, api: str) -> str:
    if not row.get("job"):
        return ""
    path = Path(row["path"])
    receipt = path.with_name("." + path.name + ".handoff") / "receipt.json"
    try:
        identity = json.loads(receipt.read_text())["identity"]
        if identity["url"] == f"{api}/v1/sidecar/epub/jobs/{row['job']}":
            return identity["owner"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ""


def retry_request(row: dict, api: str) -> dict:
    options = dict(row["request"])
    if not options.get("save") or not row.get("owner"):
        return options
    if row["owner"] != current_owner(api):
        raise HandoffError("Sign in as the original job owner to retry")
    job = UUID(row["job"])
    remote = read_owner_job(job, api, None)
    if remote["status"] not in ("failed", "cancelled"):
        return options  # Interrupted handoffs resume their original upload.
    path = Path(row["path"])
    state = path.with_name("." + path.name + ".handoff")
    with exclusive_handoff(state):
        receipt = state / "receipt.json"
        if receipt.is_file():
            saved = json.loads(receipt.read_text())
            if (
                saved["identity"]["url"] != f"{api}/v1/sidecar/epub/jobs/{job}"
                or saved["identity"]["owner"] != row["owner"]
            ):
                raise HandoffError("Another saved job now uses this output")
            if saved.get("cleanup") or path.exists():
                raise HandoffError(
                    "Inspect the existing output or staging directory before retrying"
                )
            # Terminal owner jobs cannot transition back to running. Keep their receipt
            # while allowing the next conversion to register a new ID at the same output.
            receipt.rename(state / f"receipt-{job}.json")
        return {**options, "id": ""}


def import_receipts(db: sqlite3.Connection, api: str) -> None:
    """Recover terminal handoff receipts beside outputs in the launch directory."""
    workspace = os.environ.get("CORPORA_TUI_CWD")
    if not workspace:
        return
    for path in Path(workspace).glob(".*.handoff/receipt.json"):
        try:
            if path.is_symlink() or path.parent.is_symlink():
                continue
            saved = json.loads(path.read_text())
            identity = saved["identity"]
            outcome = saved["status"]
            owner = str(UUID(identity["owner"]))
            job = str(UUID(identity["url"].rsplit("/", 1)[-1]))
            if identity["url"] != f"{api}/v1/sidecar/epub/jobs/{job}":
                continue
            if outcome not in ("failed", "cancelled", "succeeded"):
                continue
            target = path.parent.with_name(path.parent.name[1 : -len(".handoff")])
            source = identity["source"]
            req = dict(
                source=source,
                output=str(target),
                save=True,
                repair=identity["repair"],
                maxSlots=identity["max_slots"],
                id=job,
            )
            cleanup = (saved.get("cleanup") or {}).get("staging_path")
            row = dict(
                id=str(uuid4()),
                recovered=True,
                source=source,
                path=str(target),
                request=req,
                outcome=outcome,
                stage="",
                job=job,
                owner=owner,
                remote=False,
                reason=f"Incomplete cleanup: {cleanup}" if cleanup else "",
                time=datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(
                    timespec="seconds"
                ),
            )
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        # Do not turn a receipt for a previously recorded attempt into a second row.
        existing = db.execute(
            """SELECT id,data FROM attempts WHERE json_extract(data,'$.owner')=?
               AND json_extract(data,'$.job')=? ORDER BY json_extract(data,'$.remote') LIMIT 1""",
            (owner, job),
        ).fetchone()
        if not existing:
            db.execute("INSERT INTO attempts VALUES (?,?)", (row["id"], json.dumps(row)))
        elif json.loads(existing[1]).get("remote"):
            remote = json.loads(existing[1])
            row.update(id=existing[0], outcome=remote["outcome"], receipt=remote["receipt"])
            if "validation" in remote:
                row["validation"] = remote["validation"]
            db.execute("UPDATE attempts SET data=? WHERE id=?", (json.dumps(row), existing[0]))


# Core's unpacked archive limit (corpus_validate.validator.MAX_UNPACKED_BYTES).
MAX_DATASET_BYTES = 1_500_000_000


def _dataset_dir(bundle: zipfile.ZipFile) -> Path:
    """The folder holding the bundle's TF features: the shallowest one with otype.tf."""
    folders = [Path(name).parent for name in bundle.namelist() if Path(name).name == "otype.tf"]
    if not folders:
        raise ValueError("Saved bundle has no otype.tf")
    return min(folders, key=lambda folder: len(folder.parts))


def dataset_archive(bundle: Path) -> Path:
    """Stage the same TF features as a local bundle, leaving its full owner ZIP intact."""
    dataset = bundle.with_suffix(".tf.zip")
    with tempfile.TemporaryDirectory(dir=bundle.parent) as temp:
        pending = Path(temp) / "dataset.zip"
        with (
            zipfile.ZipFile(bundle) as source,
            zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED) as target,
        ):
            dataset_dir = _dataset_dir(source)
            members = [
                m
                for m in source.infolist()
                if Path(m.filename).parent == dataset_dir and m.filename.endswith(".tf")
            ]
            # Match Core's archive limits before reading compressed members.
            if sum(m.file_size for m in members) > MAX_DATASET_BYTES or len(members) > 3_000:
                raise ValueError("Saved dataset exceeds Core's TF archive limits")
            for member in members:
                with (
                    source.open(member) as reader,
                    target.open(Path(member.filename).name, "w") as writer,
                ):
                    shutil.copyfileobj(reader, writer)
        pending.replace(dataset)
    return dataset


def history(action: str, value: str, api: str) -> dict:
    directory = state_dir()
    with closing(sqlite3.connect(directory / "history.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        if action == "list":
            db.execute("BEGIN IMMEDIATE")
            import_receipts(db, api)
            db.commit()
            rows = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT data FROM attempts ORDER BY "
                    "julianday(json_extract(data,'$.time')) DESC, rowid DESC"
                )
            ]
            owner = ""
            warning = ""
            if any(r.get("remote") for r in rows):
                try:
                    owner = current_owner(api)
                except (HandoffError, OSError) as error:
                    warning = f"Saved job history unavailable: {error}"
            return {
                "rows": [r for r in rows if not r.get("remote") or r["owner"] == owner],
                "warning": warning,
            }
        if action == "record":
            row = json.loads(value)
            row.update(owner=local_owner(row, api), remote=False)
            db.execute("BEGIN IMMEDIATE")
            imported = db.execute(
                """SELECT id, data FROM attempts
                   WHERE (json_extract(data,'$.remote') = 1 OR json_extract(data,'$.recovered') = 1)
                   AND json_extract(data,'$.owner') = ? AND json_extract(data,'$.job') = ?
                   AND json_extract(data,'$.outcome') = ?""",
                (row["owner"], row["job"], row["outcome"]),
            ).fetchone()
            if imported:
                prior = json.loads(imported[1])
                row.update({k: prior[k] for k in ("validation", "receipt") if k in prior})
                db.execute("DELETE FROM attempts WHERE id=?", (imported[0],))
        elif action == "lookup":
            job = UUID(value)
            receipt = read_owner_job(job, api, None)
            if receipt["status"] not in ("succeeded", "failed", "cancelled"):
                return receipt
            owner = current_owner(api)
            if not owner:
                raise HandoffError("Sign in to reopen a saved job")
            # Serialize lookup and insertion so concurrent sessions share one imported row.
            db.execute("BEGIN IMMEDIATE")
            found = db.execute(
                """SELECT data FROM attempts WHERE json_extract(data,'$.job') = ?
                   AND json_extract(data,'$.owner') = ? AND json_extract(data,'$.outcome') = ?
                   ORDER BY rowid DESC LIMIT 1""",
                (str(job), owner, receipt["status"]),
            ).fetchone()
            if found:
                row = {**json.loads(found[0]), "receipt": receipt}
                db.execute("UPDATE attempts SET data=? WHERE id=?", (json.dumps(row), row["id"]))
                return {**receipt, "row": row}
            row = dict(
                id=str(uuid4()),
                job=str(job),
                source="",
                path="",
                remote=True,
                owner=owner,
                outcome=receipt["status"],
                reason="",
                stage="",
                receipt=receipt,
            )
        elif action in ("open", "verdict", "retry"):
            data = json.loads(value)
            found = db.execute("SELECT data FROM attempts WHERE id=?", (data["id"],)).fetchone()
            if not found:
                raise ValueError("History entry no longer exists")
            row = json.loads(found[0])
            if row["remote"] and row["owner"] != current_owner(api):
                raise HandoffError("Sign in as the saved job owner")
            if action == "retry":
                return {"request": retry_request(row, api)}
            if action == "verdict":
                db.execute(
                    "UPDATE attempts SET data=json_set(data,'$.validation',json(?)) WHERE id=?",
                    (json.dumps(data["validation"]), row["id"]),
                )
                return {}
            if row["path"] and Path(row["path"]).exists():
                return {"path": row["path"]}
            if not row["job"]:
                raise ValueError(f"Local dataset no longer exists at {row['path']}")
            if not row["owner"] or row["owner"] != current_owner(api):
                raise ValueError("Local dataset unavailable. Reopen the saved job as its owner.")
            job = UUID(row["job"])
            receipt = read_owner_job(job, api, None)
            archive = directory / (str(job) + "-" + str(UUID(row["owner"])) + ".zip")
            if not archive.exists() or digest(archive) != receipt["bundle_sha256"]:
                with tempfile.TemporaryDirectory(dir=directory) as temp:
                    verified = Path(temp) / "bundle.zip"
                    read_owner_job(job, api, verified)
                    verified.replace(archive)
            return {"path": str(dataset_archive(archive))}
        else:
            raise ValueError("Unknown history operation")
        row.setdefault("time", datetime.now(UTC).isoformat(timespec="seconds"))
        db.execute("INSERT INTO attempts VALUES (?,?)", (row["id"], json.dumps(row)))
        return {"row": row, "status": row["outcome"]}
