# Corpora terminal app

The [OpenTUI](https://opentui.com/) app behind `corpora tui` runs the CLI's conversion, validation and browsing commands. The launcher stages the app in `~/.cache/corpora/tui-<version>/` (or `CORPORA_TUI_DIR`), installs the dependencies from `bun.lock` once for that source revision and starts the renderer with `bun run start`.

## Prerequisites

1. Install [Bun](https://bun.sh/) on `PATH` or set `CORPORA_BUN_BIN` to its executable for `corpora tui`.
2. Run `uv sync` at the repository root. `uv run` puts this checkout's `corpora` first on `PATH`.
3. Install the Core executables for the actions you use. See the [conversion guide](../../../README.md#conversion-and-corpus-workflow).

## Run in development

```bash
make tui-dev                        # run the source app with hot reload
make tui-dev TUI_CWD="$HOME/books"  # resolve typed paths against this directory
make tui                            # exercise the installed CLI launcher
```

The launcher supplies these environment variables. When developing from source, use `TUI_CWD` or pass the variables directly.

| Variable | Purpose |
| --- | --- |
| `CORPORA_TUI_CWD` | Directory typed paths are read against. Unset, paths are used as typed. |
| `CORPORA_TUI_SOURCES` | JSON list of `{"name", "size"}` shown as shortcuts in **Import**, e.g. `'[{"name":"book.epub","size":1048576}]'`. |
| `CORPORA_TUI_VERSION` | Version shown in the header. |
| `CORPORA_USER_TOKEN` | Signed-in user's access token; enables **Save progress and ZIP to my Corpora account**. |
| `REX_BLOCK` / `REX_SESSION` | Set by Rex; enable **Run in a Rex pane**. |

## Check and test

```bash
make tui-check   # install locked dependencies and type-check the app
make tui-test    # run the type-check and the Bun tests
```

In Zed, `task: spawn` lists these targets as tasks (`.zed/tasks.json` at the
repository root).

## Layout

| Path | Contents |
| --- | --- |
| `App.tsx` | Header, workspace tabs, key bindings, status and footer. |
| `App.test.tsx` | Tests for the command lines and result parsing. |
| `package.json`, `bun.lock` | Renderer dependencies and development scripts. |
| `src/store.ts` | App state and the actions that run `corpora` and read its results. |
| `src/commands.ts` | `corpora` argument lists and result parsing; pure functions, no process or UI. |
| `src/environment.ts` | Reads what `corpora tui` passes through the environment. |
| `src/paths.ts` | Source path completion and the folder browser's state. |
| `src/layout.ts` | Sizes that follow the terminal window. |
| `src/components.tsx` | Shared controls: tabs, fields and options with `[!]` hints, actions. |
| `src/ContextPane.tsx` | The active workspace’s file list, conversion queue, completed attempts or corpus hierarchy. |
| `src/MainPanel.tsx`, `src/Inspector.tsx` | The main panel and the details beside it. |
| `src/screens/` | Import, Queue and Completed screens, nested validation and browsing, and the folder picker. |

Keep logic that does not need the UI in `src/commands.ts`, where
`App.test.tsx` can test it directly.

In **Completed**, click a successful conversion or highlight it and press Enter. For a local Core EPUB v2 bundle, the tree shows the documents and elements in the Core export, with their TF node IDs. Use ↑/↓ to select a row and ←/→ to collapse or expand it. Click a branch to toggle it. **Show more…** continues a long list. Other datasets open the section, passage and node views provided by Core.

The preview shows the selected node’s Core reading text. **Show HTML** displays retained XHTML at the source location recorded by Core, including original attributes and nested elements. Repaired source is labeled separately. **Node features** shows values from Core’s node reader. Install `corpora-validate` on PATH or set `CORPORA_CORE_PYTHON` to its Python interpreter. Text and markup previews show up to 4,000 characters. **← Completed** returns to the conversion details.

In **Completed**, choose a converted dataset and press **Validate dataset** in its details to run the core loader checks. **Validation** shows the verdict, checks, statistics, and any reasons for failure. Click **Validate a corpus…** in the footer or press **F4** to choose a bundle directory, TF ZIP or `.corpus` archive, or paste its path. **Back** returns to your previous selection. Completed persists TUI attempts in `$XDG_STATE_HOME/corpora/tui` (default `~/.local/state/corpora/tui`). To look up a saved EPUB job while signed in, enter its ID in Completed and press Enter.
