# Corpora terminal app

The [NSH](https://nsh.dev) app behind `corpora tui`. It runs the `corpora`
command for every action and reads its results; it has no conversion or
validation code of its own. Users reach it through `corpora tui`, which copies
these sources to `~/.cache/corpora/tui-<version>/` (or `CORPORA_TUI_DIR`) and
runs `nsh run App.tsx --target tui` there.

## Prerequisites

- `nsh` on `PATH` (or `CORPORA_NSH_BIN` set for `corpora tui`). Run
  `nsh component` to check that the `tui` runtime is installed; commands that
  need it add it themselves.
- The CLI's development environment: `uv sync` at the repository root, so
  `uv run` puts this checkout's `corpora` first on `PATH`.
- Core executables (`epub-to-tf`, `corpora-validate`, …) only for the actions
  that call them. See the main [README](../../../README.md#conversion-and-corpus-workflow).

## Run in development

Run the app from its sources to get hot reload on every save. From the
repository root:

```bash
make tui-dev                        # typed paths resolve against the repository root
make tui-dev TUI_CWD="$HOME/books"  # ...or against another directory
make tui-dev NSH_ARGS="--fps -v"    # extra nsh flags: frame timings, host logs
```

This runs the following, which you can also run by hand:

```bash
cd src/corpora_cli/tui
CORPORA_TUI_CWD="$PWD" uv run nsh run App.tsx --target tui
```

`uv run` puts the checkout's `corpora` on `PATH`; the app's `nsh.json` only
allows it to execute `corpora`. `corpora tui` normally sets these variables
itself, so set them by hand when running the app directly:

| Variable | Purpose |
| --- | --- |
| `CORPORA_TUI_CWD` | Directory typed paths are read against. Unset, paths are used as typed. |
| `CORPORA_TUI_SOURCES` | JSON list of `{"name", "size"}` shown as shortcuts in **Import**, e.g. `'[{"name":"book.epub","size":1048576}]'`. |
| `CORPORA_TUI_VERSION` | Version shown in the header. |
| `CORPORA_USER_TOKEN` | Signed-in user's access token; enables **Save progress and ZIP to my Corpora account**. |
| `REX_BLOCK` / `REX_SESSION` | Set by Rex; enable **Run in a Rex pane**. |

Any variable the app reads must also be listed under
`capabilities.process.env` in `nsh.json`.

To check the app as users get it, stage and launch it from the CLI instead (no
hot reload, since it runs a copy):

```bash
make tui    # same as: uv run corpora tui
```

NSH writes
its build state to `.nsh/` here; it is ignored by Git and not staged by
`corpora tui`.

## Check and test

```bash
nsh check   # type check
nsh test    # headless tests in *.test.tsx
```

Or, from the repository root, `make tui-check` (type check only) and
`make tui-test` (both). Run both after any change to the app. `nsh test --filter <name>` runs a subset.

In Zed, `task: spawn` lists these targets as tasks (`.zed/tasks.json` at the
repository root).

## Layout

| Path | Contents |
| --- | --- |
| `App.tsx` | Header, workspace tabs, key bindings, status and footer. |
| `App.test.tsx` | Tests for the command lines and result parsing. |
| `nsh.json` | App id, allowed executables and environment, theme colors. |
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

In **Completed**, choose a converted dataset and press **Validate dataset** to run the core loader checks. **Validation** shows the verdict, checks, statistics, and any reasons for failure. Use **Validate another corpus** in Completed to enter a bundle directory, TF ZIP or .corpus file. Completed persists TUI attempts in `$XDG_STATE_HOME/corpora/tui` (default `~/.local/state/corpora/tui`). Saved EPUB jobs can be reopened by ID while signed in.
