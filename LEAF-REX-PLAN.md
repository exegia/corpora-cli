# Compare an EPUB with its Core export in Rex

Start with one local Rex tab. On the left, open the untouched EPUB in Leaf. On the right, open Core’s existing QA page in Leaf’s browser. A reviewer can read the book normally or use the QA page’s chapter selector to compare archived XHTML with a reconstruction from Text-Fabric (TF). Add SQLite when the question becomes “which exported nodes, notes or assets belong to this chapter?”

## What works today

| Component | Verified behavior | Integration limit |
| --- | --- | --- |
| Leaf EPUB reader | Installed `leaf-reader` 0.20.3 opened the upstream sample in a disposable terminal, displayed “Hello from an epub in leaf” and exited cleanly. Use `leaf open /absolute/book.epub`. Outline, search and page jumps are interactive. | Its remote interface exposes title, reader kind and a small command set. No documented command reads or sets a chapter, href, CFI, TF node or scroll position. Resizing can change pagination. [EPUB tests](https://github.com/DeepanshuMishraa/leaf/blob/6fecc78c45e65086fda2418158fc6ef4faf92678/src/pdf.rs#L2363-L2406) · [Remote commands](https://github.com/DeepanshuMishraa/leaf/blob/6fecc78c45e65086fda2418158fc6ef4faf92678/src/remote.rs#L48-L122) |
| Leaf web preview | On macOS 13+, `leaf browser /absolute/index.html` uses WebKit’s file loader and grants access to the containing directory. A local HTML fixture loaded in a disposable Kitty-compatible terminal, emitted 800×512 frames, and fetched its image from a loopback listener. A local page can therefore initiate HTTP requests. The in-terminal renderer requires Kitty graphics outside tmux. | Use a dedicated preview directory. Visual layout and nested Core assets still need an attached Rex client. Overlay mode uses a separate window over the pane. Rex’s own URL action opens the default external app. [File loader](https://github.com/DeepanshuMishraa/leaf/blob/6fecc78c45e65086fda2418158fc6ef4faf92678/src/browser.swift#L1228-L1262) · [Graphics check](https://github.com/DeepanshuMishraa/leaf/blob/6fecc78c45e65086fda2418158fc6ef4faf92678/src/browserview.rs#L960-L998) · [Rex URL action](https://www.superlogical.com/rex/docs/reference/mac-actions#action-client-url-open) |
| Leaf SQL explorer | `leaf open /absolute/bookshop.db` displayed the fixture’s tables and rows in a disposable terminal. Local SQLite opens read-only. Press `x` to enter SQL and Ctrl-R to run one statement. | No documented startup query, table selector or row-selection event. Provide named views for common comparisons. [Database controls](https://github.com/DeepanshuMishraa/leaf/blob/6fecc78c45e65086fda2418158fc6ef4faf92678/README.md#L86-L94) · [Read-only connection](https://github.com/DeepanshuMishraa/leaf/blob/6fecc78c45e65086fda2418158fc6ef4faf92678/src/database.rs#L185-L231) |
| Rex panes | Installed skill (`rex __internal skill`) and live API, Rex 1.0.1 revision 31, expose atomic horizontal window creation, listing, focus and closure by block ID. On an isolated server, two sleep panes were created. A retry returned identical IDs, focus selected their window, and closing both IDs left a sentinel shell running. | Corpora’s existing workspace script creates a fresh tab on each call. Rex’s short-lived idempotency key handles immediate retries. Later reuse needs recorded ownership. The bundled Rex helper is outside this shell’s PATH and can be selected via `CORPORA_REX_BIN`. [Workspace script](src/corpora_cli/rex/workspace.lua) · [Binary lookup](src/corpora_cli/workspace.py) · [Rex API](https://www.superlogical.com/rex/docs/reference/api#sessionnew_window) |

## Mapping the two sides

Use a local unpacked `corpora-epub-to-tf/2` bundle. Match the input EPUB to the manifest’s source SHA-256. Identify the particular export as well, since repairs or converter settings can change the result for identical input bytes. [Core manifest writer](https://github.com/exegia/corpora-core/blob/c5e1c0f18c52e2c8a3497686aa0c02acbb85a980/packages/epub-to-tf/src/epub_to_tf/__init__.py#L507-L546)

| Source location | Dataset counterpart |
| --- | --- |
| Linear spine item in the original EPUB | Join ordered `manifest.documents` OPF ID to one-based `documents/NNNN.json`, its archive `member`, and `graph.node_ids["document:"+id]`. `tf/*.tf` drives the semantic HTML. Node IDs belong to one export. |
| XHTML element in that member | Element key and parent identify the TF node. `source_byte` addresses validated XHTML bytes. `reading_start` and `reading_end` slice normalized text. Preserve exact source text separately. When repaired, label the validated view and offer the original explicitly. |
| Notes, non-linear resources and assets | Follow the separately numbered note/nonlinear records and manifest asset references. Keep note fragments, parent IDs and empty ranges. A note body or an image can occupy a different scope from the reading text. |

The CLI dataset-browser branch resolves node IDs to XHTML and reading excerpts. Core’s QA builder independently compared both texts successfully on its Unicode fixture (`OEBPS/chapter.xhtml`, document node 12 in that export). Its shared selector addresses a spine member. TOC fragments and scrolling do not synchronize the two frames. Core emits no SQLite database in this conversion. [CLI mapping](https://github.com/exegia/corpora-cli/blob/79cbe93978ec1924fe192c5f61bc826f24a9bf6f/src/corpora_cli/tui_dataset.py) · [Core fixture](https://github.com/exegia/corpora-core/blob/c5e1c0f18c52e2c8a3497686aa0c02acbb85a980/packages/epub-to-tf/tests/test_conversion.py#L34-L84) · [QA builder](https://github.com/exegia/corpora-core/blob/c5e1c0f18c52e2c8a3497686aa0c02acbb85a980/packages/epub-to-tf/tools/qa_browser.py#L42-L139)

## Milestones and acceptance

1. **First runnable slice · ½ day.** Use a public two-chapter fixture, local Core tools and a fresh output directory. Run the commands below, then launch the last two commands as argv arrays in a horizontal Rex layout. The QA builder currently requires a Core checkout. Pass when the reader shows the book, the right pane renders both chapters’ archived and TF views, and the shared selector updates both frames. Compare a known heading, Unicode passage and image. Record native reader position as manual.
2. **Repeatable open and close · ½–1 day.** Lock per local server/session/export, record full host, session, window and block IDs, then reconcile against live placement and child identity. Focus the existing comparison, recreate only a missing owned pane, and close only matching owned blocks. Pass on concurrent open, relaunch, manual pane closure, moved/replaced panes, partial startup failure and repeated close with an unrelated shell still running. Report cleanup failures. [Block inventory](https://www.superlogical.com/rex/docs/reference/api#sessionlist_blocks) · [Block closure](https://www.superlogical.com/rex/docs/reference/api#blockclose)
3. **SQL inspection · 1 day.** Build a disposable SQLite projection from a validated bundle. Include document ID, member, node, parent, source byte, reading range and text. Add views for chapters, notes and assets. Open it on demand in its own owned pane. Pass when counts match the manifest, a query returns the chosen passage and note, a write is refused, and hashes of the input and bundle are unchanged.
4. **Location and privacy acceptance · ½–1 day.** For exact selection, let Corpora own both preview locations. Use export identity + member + element key to display validated XHTML alongside its TF excerpt. Test duplicate headings, Unicode, empty elements and repair with shifted source bytes. Reject a mismatched export. Native two-way sync would require a Leaf location event and seek API. For a private run, exercise the offline checks below before opening a private book.

## Run the first slice

From the CLI worktree in a local Mac Rex pane, set `CORE` to your Core checkout. Put `leaf`, `rex`, `uv`, and the Core EPUB checker and converter on PATH. The CLI also accepts the [Core binary overrides](README.md#convert), and the launcher accepts `CORPORA_REX_BIN`. Use a trusted local export for this experimental viewer.

```sh
WORK=$(mktemp -d)
python3 examples/leaf-rex/make_demo_epub.py "$WORK/Harbor and Garden.epub"
uv run corpora convert "$WORK/Harbor and Garden.epub" -o "$WORK/bundle"
python3 examples/leaf-rex/open_comparison.py "$WORK/bundle" "$WORK/qa" --core "$CORE"
```

Outside Rex, pass `--session SESSION_ID --client CLIENT_ID` to the last command with a Mac Rex window open. Get the IDs from `rex ls --json` and `rex client ls --json`. The first run needs a fresh preview directory. Later runs with the same bundle and preview reuse it. The preview pane serves only that generated directory on an ephemeral IPv4 loopback port while Leaf runs. The temporary files stay available after closing it.

In the right pane, expand **Publication table of contents** and select **The Night Garden**. Both Core frames update and display the moon illustration. The native EPUB on the left remains independently navigable. This was checked in the Mac Rex client with Leaf 0.20.3 and Rex 1.0.1. Opening the QA HTML directly from disk displayed alt text in both sandboxed frames, which is why the launcher uses loopback.

## Reuse, repair, and close

Run the same launcher again from the same Rex session. Its JSON includes the window ID, ordered reader and preview IDs, and the roles it created. An empty `created` list means the existing comparison was focused. If one pane has closed, the launcher places its replacement beside the surviving pane. If both are gone, it opens a new comparison tab. To close the comparison, use the same paths:

```sh
python3 examples/leaf-rex/open_comparison.py "$WORK/bundle" "$WORK/qa" --close
```

The launcher keeps a locked private record under `$XDG_STATE_HOME/corpora/leaf-rex` (default `~/.local/state/corpora/leaf-rex`), keyed by local Rex host, server instance, session and bundle path. For a live first-slice comparison, pass `--adopt-receipt /path/to/window.json` once with the JSON previously printed by that launcher. Both original pane IDs, their placement, and the running commands for the requested book and preview must match.

Close checks the recorded window, full block ID and child identity immediately before each individual Rex close. Moved or repurposed panes are skipped; a shell added to the tab stays open. The lock serializes launcher processes. Rex exposes separate inspect and close operations, so a simultaneous manual move between those calls remains a race. Closing leaves the generated preview on disk for reopening.

## Inspect the SQLite projection

From the same Rex session, add `--sql` to the comparison command. On the first open, pass `--core "$CORE"` to build the HTML preview as usual. Leaf opens a **SQLite explorer** pane below the preview. Subsequent `--sql` calls reuse it. The launcher prints its `sql_block_id` and the absolute `database` path. The existing `--close` action includes the SQL pane in its ownership checks.

```sh
python3 examples/leaf-rex/open_comparison.py "$WORK/bundle" "$WORK/qa" --sql
```

Press **x** in the explorer, **Ctrl-U** to clear the draft and **Ctrl-R** to run one query. For example:

```sql
SELECT c.ordinal, c.document_id, c.reading_text, a.target_member, a.bytes
FROM chapters AS c LEFT JOIN assets AS a ON a.scope_node = c.node
ORDER BY c.ordinal, a.occurrence;
```

The projection retains linear chapters, non-linear resources, note bodies and note references. The `passages` view exposes element and parent TF nodes, source bytes, and text sliced by Unicode reading offsets. Each row in `assets` records one reference, including the bundle-relative file, byte count and SHA-256. The asset bytes remain in the Core bundle. Both the chapter and asset views join on Core's scope node; `note_references` links marker nodes to `notes.node`.

The derived file lives outside the bundle and web preview in the launcher's private state directory. Its filename incorporates the export checksum inventory. The launcher validates the projected records and assets on reuse and publishes new databases atomically with owner-read-only permissions. Leaf opens the SQLite file read-only.

## Select matching XHTML and TF content

Click text or an image in either preview, or use Tab to focus a passage. Both frames outline the same exported element. Drag across text within a matching element to mirror a character range. If normalization changed that element’s text, the counterpart highlights the whole element. The location line shows its EPUB member, TF node and validated byte offset. The native Leaf reader remains independently navigable.

For repaired books, **Show original XHTML** opens the archived member for inspection. Switch back to **validated XHTML** to resume synchronization. Core’s offsets identify the validated bytes. The launcher checks the export and rendered-page digests before pairing frames. For a preview generated before provenance records existed, pass `--core "$CORE"` once to rebuild the QA pages privately.

To reproduce the fourth-slice fixture in a new working directory:

```sh
WORK=$(mktemp -d)
python3 examples/leaf-rex/make_repaired_demo_epub.py "$WORK/duplicate.epub"
uv run corpora convert "$WORK/duplicate.epub" --repair -o "$WORK/bundle"
python3 examples/leaf-rex/open_comparison.py "$WORK/bundle" "$WORK/qa" --core "$CORE"
```

In chapter two, select each **Moon 🪴** heading in turn. They have different node IDs. Select just the plant emoji, then select the moon illustration. The illustration has an empty text range and its own node. Select the original XHTML and confirm that the validated highlight clears. To repeat the WebKit assertions on macOS, run `swift tests/verify_leaf_selection.swift URL` with the loopback URL from the Leaf browser address bar.

**Local requests.** The native reader starts under macOS `sandbox-exec` with network access denied and a workspace-local Leaf data directory. The WebKit browser uses an ephemeral IPv4 loopback server. It receives passive XHTML, script-free content-frame responses and a policy that permits local styles, fonts and media from that server. Off-origin image loads and connections are blocked. Because WebKit can delegate networking to other processes, the reader’s process sandbox alone would not protect the browser. Core rendering uses preinstalled tools offline.

The fixture’s CSS attempts to fetch `http://127.0.0.1:49271/leaf-external-probe.png`, a different origin from the preview. A listener on that port can record an unprotected CSS positive control followed by the protected book open and chapter switch. The expected book request count is zero. This checks book-triggered traffic; Rex sharing, WebKit’s persistent website store and unrelated host traffic have separate lifecycles. Closing the comparison removes its derived selection preview when ownership is intact. User-provided EPUBs, bundles and QA output remain available.
