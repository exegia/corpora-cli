# Ratatui terminal app

```sh
corpora tui
```

The first launch builds the locked crate with Cargo in the user cache. Set
`CORPORA_RATATUI_BIN` to an existing release binary to skip that build.

The app invokes the shared CLI for source listing, conversion, history,
validation, saved jobs and dataset browsing. Core supplies the conversion and
dataset operations. The app uses Ratatui widgets and Crossterm keyboard, mouse
and paste events.

| Where | Controls |
| --- | --- |
| Anywhere outside a text field | 1 Import, 2 Queue, 3 Completed, t theme, ? help. At the top of a pane, ↑ focuses the numbered tabs. Use ←/→ to switch tabs and ↓ to enter the section. Ctrl+C cancels a running conversion or exits the app. |
| Import | Arrows and Space select files. o browses a directory, p edits a path with Tab completion, v shows options, c converts. |
| Queue | Follow the current phase and log. l toggles the log, r retries a failed job. |
| Completed | Arrows select a conversion. Enter opens a successful dataset, v validates it, p validates another path, j looks up a saved job, d downloads a bundle. |
| Dataset | Arrows browse the tree. Enter expands a node. r shows reading text, h shows the node's TEI, f shows features. On macOS, w opens the selected node's top-level division, rendered from the TEI, in a WebKit window. Drag across text to see the owning Core element IDs in the preview and highlight their visible tree rows. Right on a leaf focuses its preview; Left returns to the same node. Tab also switches panes. Escape returns to Completed. |

## Local measurements

These figures compare Ratatui with the OpenTUI app it replaced, which has since
been removed from this repository; they are kept as the record of that choice.

Median of seven warm launches per renderer on an Apple M4 Max running macOS
27.3. Both used the Python launcher, the same 128×40 pseudoterminal, the same
converted EPUB bundle, and the same isolated history record.
The harness varied the run order. Dependency installation and compilation
preceded the timed runs.

| Measurement | OpenTUI | Ratatui |
| --- | ---: | ---: |
| Launch to first visible theme control | 287.93 ms | 81.11 ms |
| Keypress to changed theme label | 15.56 ms | 4.38 ms |
| Keypress to Queue content | 16.36 ms | 7.65 ms |
| Open selected dataset to first visible tree entry | 215.09 ms | 228.49 ms |
| Idle CLI and renderer process-tree RSS | 189.1 MiB | 37.8 MiB |

Ratatui responded faster for startup and local UI changes and used less idle
memory here. OpenTUI displayed the first dataset tree entry about 13 ms sooner.
Opening the tree includes history lookup and the shared dataset helper. These
figures measure terminal output arrival, not physical display refresh, and
the two layouts emit different amounts of text. RSS sums per-process readings
and can count shared pages more than once. The comparison measures these two
applications; it does not isolate the rendering libraries.

To measure the app after launching it once, use absolute paths to the CLI
and a local EPUB export. The benchmark creates a temporary history database.
Its optional `--bundle` argument enables the real dataset-opening test.

```sh
uv run --no-project --with pyte python benchmarks/tui_response.py \
  /absolute/path/to/corpora /path/to/workspace --bundle /path/to/book-tf --runs 7
```

Run `make tui-test` for the crate's tests. The ignored tests read a real
`corpora-epub-to-tf/3` bundle named by `CORPORA_TEST_EPUB_BUNDLE`. Build it from
the synthetic EPUB in `tests/make_test_epub.py` (three short chapters of invented
text with a nav TOC); the WebKit gestures in `src/preview.rs` select phrases from
its first chapter, and the tests find their nodes from the page rows. Converting
needs Core's EPUB checker, `epub-to-tf` and segmenter, and the tests need the
checkout CLI on PATH and `CORPORA_CORE_PYTHON` set to Core's corpus-validate
interpreter:

```sh
export CORPORA_CORE_PYTHON=/path/to/corpus-validate/.venv/bin/python
python src/corpora_cli/tui/tests/make_test_epub.py /tmp/synthetic.epub
CORPORA_EPUB_CHECK_BIN=/path/to/corpora-epub-check \
CORPORA_EPUB_TO_TF_BIN=/path/to/epub-to-tf \
CORPORA_SEGMENT_BIN=/path/to/corpora-segment \
  uv run corpora convert /tmp/synthetic.epub -o /tmp/synthetic-bundle
CORPORA_TEST_EPUB_BUNDLE=/tmp/synthetic-bundle PATH="$PWD/.venv/bin:$PATH" \
  cargo test --locked --manifest-path src/corpora_cli/tui/Cargo.toml -- --ignored
```

The two `webkit_*` tests run only on macOS. They open native WebKit windows in a
logged-in desktop session, one at a time, and cannot run headless.
