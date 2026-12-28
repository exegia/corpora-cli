# Corpora CLI agent guide

This repository contains the `corpora` Python CLI and the Homebrew tap that
distributes it. The CLI is a command-line and terminal-UI layer over
`corpora-core`: `convert` runs its EPUB, TEI and PDF converters (EPUB through the
sidecar job protocol), and `validate` and `show` run its `corpus-validate`
package. The sidecar's `.corpus` jobs and `corpora edit` call that package's
`detect`, `to_tei` and `build` for every format, so a source always becomes TEI,
is validated, and only then becomes a corpus. Keep conversion and archive packing
in Core. There is no `corpora-py` dependency; do not reintroduce one. The
`corpora-core` executables remain separate and optional; do not imply that this
package or the Homebrew formula bundles them. The same holds for Cargo
(`corpora tui`, Ratatui app in `src/corpora_cli/tui`): it is optional and
discovered on `PATH`.

The CLI owns local execution. Run CPU- or GPU-intensive conversion and validation
through Core tools in the terminal or the sidecar alongside the client app. Put
local MCP and Context-Fabric CLI integrations here. The sidecar produces job
progress and validation findings. The API owns authenticated access to recorded
job state and results. Keep the shipped commands and protocol documented separately
from planned integrations.

- `crates/corpora-core` is a git submodule of the private `corpora-core`, pinned to
  a commit of its `main`. This repository is public: never copy Core source, tests
  or fixtures out of the submodule into tracked files, logs, artifacts or the
  source distribution. The build and the tests must pass with the submodule
  directory empty, on the fakes; outside contributors cannot clone it. To move the
  pin, check out the new `main` commit inside the submodule and commit the changed
  gitlink in its own PR.
- `corpora-data` is a git submodule of the private `corpora-data`, pinned to a
  commit of its `dev`. It carries the authoritative Postgres schema and
  migrations the offline reference-linking port is checked against. The same
  rules as `crates/corpora-core` apply: never copy its contents into tracked
  files, logs, artifacts or the source distribution, everything must pass with
  the submodule directory empty, and a pin move is its own PR.
- `corpora-ref` is a git submodule of the private `corpora-ref` (MIT), pinned to
  a commit of its `main`. It is the reference-linking core: the `references`
  commands import `corpora_ref` lazily and fail with guidance when it is not
  installed. For development, initialise the submodule and install it into the
  environment (`uv pip install ./corpora-ref`); the reference tests skip when it
  is absent, so the suite still passes with the submodule directory empty. A pin
  move is its own PR. Each release attaches a wheel built from the committed pin
  to the public GitHub release (see release.yml); when the Homebrew formula
  returns, its corpora-ref resource points at that asset — corpora-ref itself is
  never published to PyPI.
- Work on a feature branch based on `dev`; do not commit directly to a release
  branch. Multiple feature branches are allowed only for related stacked PRs.
  Merge the current feature before starting an unrelated feature.
- Preserve the Homebrew formula and released installation path while migrating
  the CLI. Change release automation and its documentation together.
- Do not commit credentials, local environments, source corpora, or private data.
- After changing the terminal app, run `make tui-test` to run the Ratatui crate's
  Cargo tests.
- Tests live beside the code they cover, in each package's `tests` directory.
- Verify changes with focused tests, `uv run ruff check`, and
  `uv run ruff format --check`; use the full `make ci` when its Homebrew and
  network prerequisites are available. Report any checks that could not run.
- Keep protocol stdout machine-readable; logs belong on stderr. Treat cancellation,
  failed jobs, and incomplete cleanup as distinct outcomes.
- Consult the [CLI guide](https://docs.exegia.co/cli) when changing commands, options,
  limits, exit codes, installation or the sidecar protocol. Prepare the matching
  guide change in [corpora-docs](https://github.com/exegia/corpora-docs) alongside
  development. Whenever a new feature merges to production, update its CLI section
  with the released behavior and examples, link the production merge and verify the
  published page. Each release dispatches `cli-release` to corpora-docs, whose
  Update CLI guide workflow drafts that change as a PR; review it there. The Release demos workflow generates the preview archive. Use `make docs`
  for a local copy and use the released assets for central guide changes.
