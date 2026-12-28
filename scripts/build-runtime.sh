#!/usr/bin/env bash
# Build the CLI runtime bundle for this host: the CLI and its sidecar, Core's tools,
# and one embedded CPython. Desktop clients ship it as is and start `bin/corpora`.
#
#   scripts/build-runtime.sh [OUT_DIR]     (default: target/runtime)
#
# Layout of corpora-runtime-<platform>-<arch>/:
#   runtime.json   versions, Core commit, Python, protocol and capabilities
#   bin/           corpora, corpora-validate, epub-to-tf, pdf-to-tf, tei-to-tf,
#                  corpora-report-worker (launchers) and Core's Rust tools
#   python/        CPython with the CLI and Core's validator (Core's Python)
#   envs/<tool>/   packages for each converter whose pins differ from the validator's
#
# Core is the private submodule at crates/corpora-core (`make core`). The bundle holds
# Rust binaries and Python bytecode compiled from it, never its sources.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CORE="$ROOT/crates/corpora-core"
OUT_DIR="${1:-$ROOT/target/runtime}"
PYTHON_VERSION="3.13.15"
PY_MINOR="3.13"

fail() { printf 'build-runtime: %s\n' "$*" >&2; exit 1; }
for tool in cargo uv git tar shasum; do
    command -v "$tool" >/dev/null 2>&1 || fail "'$tool' is required."
done
[ -f "$CORE/Cargo.toml" ] || fail "crates/corpora-core is empty. Run 'make core' first."

case "$(uname -s)" in
    Darwin) PLATFORM="macos" ;;
    Linux) PLATFORM="linux" ;;
    *) fail "the runtime bundle supports macOS and Linux only." ;;
esac
case "$(uname -m)" in
    arm64|aarch64) ARCH="aarch64" ;;
    x86_64|amd64) ARCH="x86_64" ;;
    *) fail "unsupported CPU architecture '$(uname -m)'." ;;
esac

NAME="corpora-runtime-$PLATFORM-$ARCH"
CLI_VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION")"
CORE_COMMIT="$(git -C "$CORE" rev-parse HEAD)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/corpora-runtime.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/$NAME"
mkdir -p "$STAGE/bin" "$STAGE/envs"

printf '==> Core Rust tools (%s)\n' "${CORE_COMMIT:0:12}"
CARGO_TARGET_DIR="$ROOT/target/core-cargo" cargo build --quiet \
    --manifest-path "$CORE/Cargo.toml" --locked --release \
    -p corpora-convert --bin corpora-epub-check \
    -p corpora-pdf --bin corpora-pdf-extract
# The segmenter sits behind a feature, so it gets its own build.
CARGO_TARGET_DIR="$ROOT/target/core-cargo" cargo build --quiet \
    --manifest-path "$CORE/Cargo.toml" --locked --release \
    -p corpora-core --features segment --bin corpora-segment
for binary in corpora-epub-check corpora-pdf-extract corpora-segment; do
    install -m 755 "$ROOT/target/core-cargo/release/$binary" "$STAGE/bin/$binary"
done

printf '==> CPython %s\n' "$PYTHON_VERSION"
uv python install "$PYTHON_VERSION" --install-dir "$WORK/python-install" --no-bin --quiet
PYTHON_HOME="$(find "$WORK/python-install" -mindepth 1 -maxdepth 1 -type d -name "cpython-$PYTHON_VERSION-*" -print -quit)"
[ -n "$PYTHON_HOME" ] || fail "uv did not install CPython $PYTHON_VERSION."
cp -R "$PYTHON_HOME" "$STAGE/python"
PY="$STAGE/python/bin/python$PY_MINOR"
[ -x "$PY" ] || fail "the embedded CPython has no python$PY_MINOR."
# Packages go into the embedded interpreter itself, not a virtual environment.
rm -f "$STAGE"/python/lib/python"$PY_MINOR"/EXTERNALLY-MANAGED

# Locked third-party requirements of a project, without the project or its path dependencies.
requirements() {
    uv export --quiet --project "$1" --locked --no-dev --no-emit-project --no-emit-local \
        --no-header --format requirements-txt --output-file "$2"
}
install() { uv pip install --quiet --python "$PY" --link-mode copy "$@"; }

printf '==> CLI and Core validator (Core Python)\n'
requirements "$ROOT" "$WORK/cli.txt"
requirements "$CORE/packages/corpus-validate" "$WORK/validate.txt"
install -r "$WORK/cli.txt" -r "$WORK/validate.txt"
# corpus-validate converts every format through the other Core packages; its export
# holds what they need, but not the packages themselves.
install --no-deps "$ROOT" "$CORE/packages/source-reconcile" "$CORE/packages/corpus-validate" \
    "$CORE/packages/epub-to-tf" "$CORE/packages/pdf-to-tf" "$CORE/packages/tei-to-tf" "$CORE/packages/to-tei"

# Each converter keeps its own pins (Text-Fabric, Context-Fabric) in envs/<tool>.
tool_env() {
    local tool="$1"; shift
    printf '==> %s\n' "$tool"
    requirements "$CORE/packages/$tool" "$WORK/$tool.txt"
    install --target "$STAGE/envs/$tool" -r "$WORK/$tool.txt"
    install --target "$STAGE/envs/$tool" --no-deps "$CORE/packages/$tool" "$@"
}
# epub-to-tf imports tei-to-tf and to-tei, Core packages its export leaves out.
tool_env epub-to-tf "$CORE/packages/tei-to-tf" "$CORE/packages/to-tei"
# pdf-to-tf depends on tei-to-tf, so one environment serves both.
tool_env pdf-to-tf "$CORE/packages/tei-to-tf"
tool_env report-worker "$CORE/generated/python"

# A launcher runs the embedded CPython isolated (-I: no PYTHON* variables, user
# site or working directory), with the tool's own packages first on sys.path.
# PYTHONPATH carries them to Python children the tool starts (`python -m doc4cf`).
launcher() {
    local name="$1" module="$2" function="$3" env="${4:-}" export_path=""
    [ -n "$env" ] && export_path="PYTHONPATH=\"\$root/envs/$env\"; export PYTHONPATH"
    cat > "$STAGE/bin/$name" <<SH
#!/bin/sh
root=\$(CDPATH= cd -- "\$(dirname -- "\$0")/.." && pwd -P)
$export_path
exec "\$root/python/bin/python$PY_MINOR" -I -c 'import sys
env = sys.argv.pop(1)
if env:
    sys.path.insert(0, env)
sys.argv[0] = "$name"
from $module import $function
sys.exit($function())' "${env:+\$root/envs/$env}" "\$@"
SH
    chmod 755 "$STAGE/bin/$name"
}
launcher corpora corpora_cli.cli main
launcher corpora-validate corpus_validate.cli main
launcher epub-to-tf epub_to_tf main epub-to-tf
launcher tei-to-tf tei_to_tf.cli main pdf-to-tf
launcher pdf-to-tf pdf_to_tf.cli main pdf-to-tf
launcher corpora-report-worker corpora_report_worker main report-worker

# Nothing in the bundle installs packages, runs CPython's own tests or opens Tk.
rm -rf "$STAGE"/python/lib/python"$PY_MINOR"/{test,idlelib,tkinter,turtledemo,ensurepip} \
    "$STAGE"/python/lib/python"$PY_MINOR"/site-packages/pip "$STAGE"/python/lib/python"$PY_MINOR"/site-packages/pip-*.dist-info \
    "$STAGE"/python/lib/{tcl,tk,itcl,thread}* "$STAGE"/python/lib/python"$PY_MINOR"/lib-dynload/_tkinter*
rm -f "$STAGE"/python/bin/{pip,pip3,pip$PY_MINOR,idle3,idle$PY_MINOR,pydoc3,pydoc$PY_MINOR}

printf '==> Bytecode\n'
# Hash-checked bytecode stays valid when copies reset mtimes, so Python never
# rewrites a signed bundle.
"$PY" -I -m compileall -q -f -j 0 --invalidation-mode unchecked-hash \
    "$STAGE/python/lib" "$STAGE/envs" >/dev/null
# Core's packages ship as bytecode only (#175: its source stays private).
CORE_PACKAGES="corpora_reconcile corpus_validate epub_to_tf tei_to_tf pdf_to_tf to_tei corpora_report_worker corpora_schema_types"
for package in $CORE_PACKAGES; do
    find "$STAGE/python/lib" "$STAGE/envs" -type d -name "$package" -not -path '*/__pycache__/*' |
        while IFS= read -r directory; do
            "$PY" -I -m compileall -q -f -b --invalidation-mode unchecked-hash "$directory" >/dev/null
            find "$directory" -name '*.py' -delete
            find "$directory" -name '__pycache__' -type d -prune -exec rm -rf {} +
        done
done
# A Core package missing from that list would ship its source, so look at what is left:
# every module installed from Core must be gone as .py.
while IFS= read -r module; do
    source_left="$(find "$STAGE/python/lib" "$STAGE/envs" -path "*/site-packages/$module/*" -name '*.py' -print -quit
        find "$STAGE/envs" -mindepth 2 -path "$STAGE/envs/*/$module/*" -name '*.py' -print -quit)"
    [ -z "$source_left" ] || fail "Core source would ship in the bundle: ${source_left#"$STAGE"/}"
done < <(find "$CORE"/packages/*/src "$CORE/generated/python" -mindepth 1 -maxdepth 2 -name __init__.py \
    -exec dirname {} \; | xargs -n 1 basename | sort -u)

cat > "$STAGE/runtime.json" <<JSON
{"cli_version":"$CLI_VERSION","core_commit":"$CORE_COMMIT","python_version":"$PYTHON_VERSION","platform":"$PLATFORM","architecture":"$ARCH","protocol":1,"capabilities":["epub_to_tf","detect","source_to_corpus","source_to_tei","tei_to_corpus","corpus_query"]}
JSON

printf '==> Smoke tests\n'
"$ROOT/scripts/smoke-runtime.sh" "$STAGE"

mkdir -p "$OUT_DIR"
rm -rf "${OUT_DIR:?}/$NAME"
tar -C "$WORK" -czf "$OUT_DIR/$NAME.tar.gz" "$NAME"
(cd "$OUT_DIR" && shasum -a 256 "$NAME.tar.gz" > "$NAME.tar.gz.sha256")
mv "$STAGE" "$OUT_DIR/$NAME"
# The relocated copy must still start, from its new path.
"$ROOT/scripts/smoke-runtime.sh" "$OUT_DIR/$NAME" --quick
printf 'Runtime bundle: %s\n' "$OUT_DIR/$NAME.tar.gz"
cat "$OUT_DIR/$NAME.tar.gz.sha256"
