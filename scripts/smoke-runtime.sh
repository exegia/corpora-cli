#!/usr/bin/env bash
# Check a runtime bundle starts and works from where it is, with a bare environment.
#
#   scripts/smoke-runtime.sh BUNDLE_DIR [--quick]
#
# Quick: every launcher answers and the sidecar advertises its capabilities.
# Full: a Markdown source becomes a validated .corpus through the sidecar, and the
# corpus reader answers an overview of it.
set -euo pipefail

BUNDLE="$(cd "$1" && pwd -P)"
QUICK="${2:-}"
fail() { printf 'smoke-runtime: %s\n' "$*" >&2; exit 1; }
bare() { env -i HOME="$HOME" PATH=/usr/bin:/bin TMPDIR="${TMPDIR:-/tmp}" "$@"; }

for tool in corpora corpora-validate epub-to-tf tei-to-tf pdf-to-tf corpora-report-worker; do
    bare "$BUNDLE/bin/$tool" --help >/dev/null 2>&1 || fail "$tool --help failed."
done
if bare "$BUNDLE/bin/corpora-epub-check" >/dev/null 2>&1; then
    fail "corpora-epub-check accepted an empty invocation."
fi
[ -x "$BUNDLE/bin/corpora-segment" ] || fail "corpora-segment is missing."
if bare "$BUNDLE/bin/corpora-segment" >/dev/null 2>&1; then
    fail "corpora-segment accepted an empty invocation."
fi
ready="$(printf '' | bare "$BUNDLE/bin/corpora" sidecar --protocol 1 | head -n 1)"
for capability in epub_to_tf source_to_corpus corpus_query; do
    case "$ready" in *"\"$capability\""*) ;; *) fail "sidecar lacks $capability: $ready" ;; esac
done
[ "$QUICK" = "--quick" ] && { printf 'smoke-runtime: quick checks passed\n'; exit 0; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/corpora-smoke.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
printf '# Notes\n\nA first line.\nA second line.\n' > "$WORK/notes.md"
bare "$BUNDLE/bin/corpora" schema "$WORK/notes.md" -o "$WORK/notes.json" >/dev/null
test -s "$WORK/notes.json"
bare TMPDIR="$WORK" "$BUNDLE/python/bin/python3.13" -I "$(dirname "$0")/smoke_runtime.py" \
    "$BUNDLE/bin/corpora" "$WORK/notes.md" "$WORK/notes.corpus"
printf 'smoke-runtime: full checks passed\n'
