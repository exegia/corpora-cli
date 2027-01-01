<p align="center">
  <img src="https://docs.exegia.co/images/cli/git-banner.png" alt="corpora">
</p>

<h1 align="center">corpora-cli</h1>

<p align="center">
  <b>Turn an EPUB, TEI or PDF into a text corpus you can check, read and explore, from the terminal.</b>
</p>

<p align="center">
  <a href="https://github.com/exegia/corpora-cli/releases"><img src="https://img.shields.io/github/v/release/exegia/corpora-cli?sort=semver&display_name=tag&style=for-the-badge&color=%23d2a24c" alt="Latest release"></a>
  <a href="https://github.com/exegia/corpora-cli/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/exegia/corpora-cli/release.yml?style=for-the-badge" alt="Release workflow"></a>
  <img src="https://img.shields.io/badge/python-3.13%2B-black?style=for-the-badge" alt="Python 3.13 or newer">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-black?style=for-the-badge" alt="MIT license"></a>
</p>

<p align="center">
  <a href="https://docs.exegia.co/cli">Docs</a> ·
  <a href="https://docs.exegia.co/cli/commands">Commands</a> ·
  <a href="https://docs.exegia.co/cli/sidecar-protocol-v1">Sidecar protocol</a>
</p>

![Convert an EPUB in the terminal app, then open the result and read a chapter](.github/assets/readme/tui.gif)

## What it is

`corpora` is a command line for building text corpora.

It converts a book or a scholarly edition into a
[Text-Fabric](https://github.com/annotation/text-fabric) bundle, checks that
the bundle loads, and lets you read it by chapter or by node.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/exegia/corpora-cli/main/install.sh | bash
```

You need Python 3.13 or newer. The script builds `corpora` into `~/.corpora`
and links it into `~/.local/bin`.

```bash
corpora --help
```

Pin a release, or remove it:

```bash
curl -fsSL https://raw.githubusercontent.com/exegia/corpora-cli/main/install.sh | bash -s -- --version vX.Y.Z
curl -fsSL https://raw.githubusercontent.com/exegia/corpora-cli/main/install.sh | bash -s -- --uninstall
```

Converting, validating and browsing also need the
[Core tools](#core-tools), which are installed separately.

## What you can do

### Convert a source

**Problem:** your text is an EPUB, a TEI edition or a PDF, and your analysis
tools want a corpus.

```bash
corpora convert book.epub                      # writes ./book-tf
corpora convert book.epub -o out --repair      # EPUB: apply Core's repair policy
corpora convert edition.xml -- --choice edited # TEI; options after -- go to the converter
corpora convert scan.pdf -- --languages eng+heb
```

![corpora convert writes a Text-Fabric bundle from an EPUB](.github/assets/readme/convert.gif)

The bundle path is the only line on standard output, so it pipes cleanly.

### Validate the result

**Problem:** a conversion can finish and still produce a corpus that will not
load, or that two readers disagree about.

```bash
corpora validate book-tf
corpora validate book-tf --json    # the verdict as one JSON object
```

![corpora validate loads the bundle and prints its checks](.github/assets/readme/validate.gif)

It loads the corpus with Text-Fabric and with Context-Fabric and compares what
they see. Exit code 0 means valid, 1 means not valid.

### Explore and graph it

**Problem:** you need to know which features a corpus has and how its parts
connect before you query it.

```bash
corpora explore book-tf -o inventory                   # inventory.json: node types and features
corpora explore book-tf -o pages --report markdown     # a site plus Markdown feature pages
corpora graph book-tf -o graph                         # a site with a diagram and knowledge_graph.json
```

![corpora explore writes an inventory and corpora graph writes a browsable site](.github/assets/readme/explore.gif)

Open `graph/index.html` in a browser to read the result. Each command writes
to a new directory and prints its path.

### Read it

**Problem:** you want to see what is inside without writing a script.

```bash
corpora show book-tf                    # sections and node types
corpora show book-tf --ref chapter_1    # the text of a section
corpora show book-tf --node 105         # one node and its features
```

![corpora show lists the sections and structure of a bundle](.github/assets/readme/show.gif)

### Do all of it in one window

**Problem:** you have a folder of books and do not want to type a command per
file.

```bash
corpora tui
```

Pick files, convert them in a queue, then open, validate or retry each result.
The recording at the top of this page shows it. The first launch builds the
app with [Cargo](https://rustup.rs). Press `?` inside for the keys.

### More commands

| Command | Use it to |
| --- | --- |
| `corpora schema book.epub` | Extract the structure a source claims to have |
| `corpora reconcile book-tf --schema book.schema.json` | Report what the conversion lost against that structure |
| `corpora sidecar` | Serve conversion jobs to the desktop app ([protocol](https://docs.exegia.co/cli/sidecar-protocol-v1)) |

Every option is in the [command reference](https://docs.exegia.co/cli/commands).

## Core tools

`corpora` finds each tool on `PATH`, or through the variable beside it.

| For | Tools | Variables |
| --- | --- | --- |
| EPUB | `corpora-epub-check`, `epub-to-tf`, `corpora-segment` | `CORPORA_EPUB_CHECK_BIN`, `CORPORA_EPUB_TO_TF_BIN`, `CORPORA_SEGMENT_BIN` |
| Desktop jobs and `corpora edit`, every format | Core's Python, `corpora-segment`; for EPUB `corpora-epub-check`; for PDF `corpora-pdf-extract`, Tesseract and Poppler | `CORPORA_CORE_PYTHON`, `CORPORA_SEGMENT_BIN`, `CORPORA_EPUB_CHECK_BIN`, `CORPORA_PDF_EXTRACT_BIN` |
| TEI | `tei-to-tf`, `corpora-segment` (only for TEI without `w` elements) | `CORPORA_TEI_TO_TF_BIN`, `CORPORA_SEGMENT_BIN` |
| PDF | `pdf-to-tf`, `corpora-pdf-extract`, `corpora-segment` | `CORPORA_PDF_TO_TF_BIN`, `CORPORA_PDF_EXTRACT_BIN`, `CORPORA_SEGMENT_BIN` |
| `validate`, `show` | `corpora-validate` | `CORPORA_VALIDATE_BIN`, `CORPORA_CORE_PYTHON` |

If a tool is missing, the command says which and exits with code 2.
For EPUB and TEI, `--max-slots` limits the number of words (word slots).

`schema` and `reconcile` use Core’s optional `source-reconcile` package.
The desktop runtime includes it. In a development checkout with Core access,
run `make core` and `uv pip install ./crates/corpora-core/packages/source-reconcile`.
Regenerate older EPUB schemas before comparing character slots.

## Edit a local source and publish a new version

Use the runtime bundle or configure Core’s validator, segmenter, report worker
and the reader for your source. The CLI uses the same `detect`, `source_to_tei`
and `tei_to_corpus` jobs as the desktop sidecar. Every format takes one route
through Core: source, TEI, validation against TEI P5, then the corpus. Core
does not build a corpus from invalid TEI.

```bash
corpora edit detect notes.md          # the document type Core proposes, and why
corpora edit prepare notes.md -o review   # add --type letter to choose it yourself
# Edit the files in review/parts, one for each chapter or book, and review/text.xml,
# which has the header. Keep report.json and detection.json beside them.
corpora edit build review -o revised.corpus
```

A short text has no `parts` folder, and a folder from an earlier version works as it
is. `text.xml` names each file in its place, so don't rename or remove one. What is
not valid TEI is reported with its file and line.

`prepare` and `build` require new destinations. The original and the review folder
stay on disk. To append to an existing corpus, set `CORPORA_USER_TOKEN` in
your environment. Use the corpus UUID, metadata revision, sequence and commit
you recorded before editing. A stale version returns a conflict.

```bash
corpora edit publish revised.corpus --corpus-id "$CORPUS_ID" \
  --revision "$REVISION" --sequence "$SEQUENCE" --parent "$COMMIT_SHA"
```

The CLI validates the exact snapshot before requesting a signed upload
(up to 200,000,000 bytes). Success prints a JSON receipt. Check the operation
ID on stderr before retrying an uncertain result. Use `--operation-id` only
to retry the same bytes and parent.

## Develop

```bash
uv sync
uv run pytest
make tui-test    # the terminal app's Cargo tests
```

`crates/corpora-core` is a git submodule of the private corpora-core repository,
pinned to a commit of its `main` branch. You do not need it: a plain `git clone`
leaves the directory empty, and the build and every test run on fakes. A
`git clone --recursive` fails on that submodule unless your account can read the
private repository. With access, `make core` fetches the pinned commit and
`make core-status` shows it.

The Release demos workflow records the CLI against the pinned Core and
reference tools. The release stays in draft until `corpora-cli-demos.zip`, the runtime, its checksum
and the reference wheel are attached. To record
locally, run `make docs` with VHS, ttyd, ffmpeg, Google Sans Code (Regular and
Medium), corpora-ref and the three EPUB tools available (`corpora-epub-check`,
`epub-to-tf` and `corpora-segment`). Notes on the terminal app are in
[its README](src/corpora_cli/tui/README.md).

## Thanks to

- [Dirk Roorda](https://github.com/annotation/text-fabric) for Text-Fabric,
  the corpus format everything here writes and reads.
- [Cody Kingham](https://github.com/Context-Fabric/context-fabric) for
  Context-Fabric, the engine that loads and queries each corpus.
- [Tony Jurg](https://github.com/tonyjurg/Doc4CF) for Doc4CF, which builds
  the inventory, the browsable site and the knowledge graph.
- [Will McGugan](https://github.com/Textualize/rich) for Rich, which draws
  every line this CLI prints.
- [Sebastián Ramírez](https://github.com/fastapi/typer) for Typer, which
  parses the commands.
- The [Ratatui](https://github.com/ratatui/ratatui) maintainers for the
  library behind the terminal app.
- [Charm](https://github.com/charmbracelet/vhs) for VHS, which recorded the
  GIFs.

## License

[MIT](LICENSE)
