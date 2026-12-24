#!/usr/bin/env bash
# Generate assets in a disposable workspace, then publish the complete ZIP.
set -euo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$scripts/../../.." && pwd)
archive=${1:-$(mktemp -d)/corpora-cli-demos.zip}
archive_dir=$(cd "$(dirname "$archive")" && pwd)
archive="$archive_dir/$(basename "$archive")"
work=$(mktemp -d "$archive_dir/.corpora-release-demos.XXXXXX")
trap 'rm -rf "$work"' EXIT
export CORPORA_DEMO_DIR="$work/fixture"
export CORPORA_DEMO_OUTPUT="$work/assets"
export CORPORA_DEMO_BIN="$root/.venv/bin"
mkdir -p "$CORPORA_DEMO_DIR" "$CORPORA_DEMO_OUTPUT"

cd "$root"
uv sync --locked --inexact
if [[ -f corpora-ref/pyproject.toml ]]; then uv pip install ./corpora-ref; fi
uv run python "$scripts/record.py"
uv run --with pillow python "$scripts/record_reference_demo.py"
uv run --with ebooklib python "$scripts/sample_epub.py" "$CORPORA_DEMO_DIR/field-guide.epub"

cd "$CORPORA_DEMO_OUTPUT"
vhs "$scripts/convert.tape"
test -s "$CORPORA_DEMO_DIR/field-guide-tf/manifest.json"
test -s "$CORPORA_DEMO_DIR/field-guide-tf/tei-to-tf/tf/otype.tf"
files=(corpora-{help,convert-help,sidecar-convert-help,validate,show}.svg
    corpora-{convert,references}.gif reference-demo.txt)
for file in "${files[@]}"; do test -s "$file"; done
zip -q "$work/demos.zip" "${files[@]}"
mv "$work/demos.zip" "$archive"
printf '%s\n' "$archive"
