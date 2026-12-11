#!/usr/bin/env bash
# Record the README's terminal GIFs into .github/assets/readme.
#
# Needs uv, VHS and Google Sans Code, plus the Core tools the commands run:
# on PATH, or named by CORPORA_EPUB_CHECK_BIN, CORPORA_EPUB_TO_TF_BIN,
# CORPORA_VALIDATE_BIN, CORPORA_CORE_PYTHON and CORPORA_REPORT_WORKER_BIN. The convert tape must run
# first: the others read the bundle it writes.
#
# `corpora tui` builds the terminal app with Cargo on first launch; set
# CORPORA_RATATUI_BIN to a built binary to skip that in the recording.
#
# The bundle path is printed in the recording, so pass a short, empty
# directory (conversion refuses an output that already exists):
#   generate.sh /Volumes/books
set -euo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$scripts/../../.." && pwd)
export CORPORA_DEMO_DIR=${1:-$(mktemp -d)}
export CORPORA_DEMO_BIN="$root/.venv/bin"
# Keep the terminal app's history out of the recording, and out of yours.
export XDG_STATE_HOME="$CORPORA_DEMO_DIR/.state"

cd "$root"
uv sync --locked
uv run --with ebooklib python "$root/.github/scripts/release-demos/sample_epub.py" \
    "$CORPORA_DEMO_DIR/field-guide.epub"
# The terminal app converts its own copy, in a folder with nothing else in it.
mkdir -p "$CORPORA_DEMO_DIR/library"
cp "$CORPORA_DEMO_DIR/field-guide.epub" "$CORPORA_DEMO_DIR/library/almanac.epub"

mkdir -p "$root/.github/assets/readme"
cd "$root/.github/assets/readme"
for tape in convert validate show explore tui; do
    vhs "$scripts/$tape.tape"
    test -s "$tape.gif"
done
