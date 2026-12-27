#!/usr/bin/env bash
# Check a runtime bundle starts and works from where it is, with a bare environment.
#
#   scripts/smoke-runtime.sh BUNDLE_DIR [--quick]
#
# Quick: every launcher answers and the sidecar advertises its capabilities.
# Full: a Markdown, an EPUB and a TEI file, and a PDF where Tesseract and Poppler are
# installed, each go through Core by both routes: straight to a .corpus, and as a TEI
# folder that is validated and then built. The corpus reader answers for each archive.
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
for capability in epub_to_tf detect source_to_corpus source_to_tei tei_to_corpus corpus_query; do
    case "$ready" in *"\"$capability\""*) ;; *) fail "sidecar lacks $capability: $ready" ;; esac
done
[ "$QUICK" = "--quick" ] && { printf 'smoke-runtime: quick checks passed\n'; exit 0; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/corpora-smoke.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
printf '# Notes\n\nA first line.\nA second line.\n' > "$WORK/notes.md"
bare "$BUNDLE/bin/corpora" schema "$WORK/notes.md" -o "$WORK/notes.json" >/dev/null
test -s "$WORK/notes.json"
# The PDF reader runs `tesseract` and Poppler from PATH, as it does for a user.
pdf_path=""
if command -v tesseract >/dev/null 2>&1 && command -v pdftoppm >/dev/null 2>&1; then
    pdf_path=":$(dirname "$(command -v tesseract)"):$(dirname "$(command -v pdftoppm)")"
else
    printf 'smoke-runtime: no Tesseract or Poppler here, so no PDF is converted\n'
fi
bare TMPDIR="$WORK" PATH="/usr/bin:/bin$pdf_path" "$BUNDLE/python/bin/python3.13" -I \
    "$(dirname "$0")/smoke_runtime.py" "$BUNDLE/bin/corpora" "$WORK" ${pdf_path:+--pdf}
printf 'smoke-runtime: full checks passed\n'
