# Output, logging and exit status

The contract for everything jimaku-cli prints (`output.py`, `state.py`, `cli.py`), and the reasons
that the code does not show.

## A download run

A run is one header, one row per operation, and a summary, all on stderr
([example](../README.md#output)). `Report` in `output.py` and the `report.row()` calls in
`download.py` define the format. Keep these properties:

- Never wrap or truncate a row: cron mail would lose the end of the name, which tells episodes
  apart. Never print the name a subtitle was saved under: `--rename` derives it from the video's
  name the same way on every row, and it made rows about 200 columns wide.
- The detail is the remote filename, not the release label. Many names give no label, and with
  `--all` two formats of one release would print identical rows.
- A `failed` row gives the reason, then the remote filename if there is one, so `grep failed` finds
  everything.
- Rows and the summary use the same five outcome words. Counts are operations and include outcomes
  that quiet hides: a saved subtitle whose sync failed is one `downloaded` and one `failed`.

## Verbosity and errors

- `-q` hides `skipped` and `missing` rows. A run with nothing else prints nothing, so cron sends no
  mail. `-v` adds log lines. Neither changes what a row says or which files are processed.
- `-q` with `-v`, in any position, is a usage error (exit 2) before any file or API work.
- In `download`, `error:` is a fatal command error and a `failed` row is a per-file failure. In
  `search`, `error:` means that setup failed.

## Failure text

A `requests` message can hold the request path and query, and `InvalidHeader` quotes a malformed API
key. `describe()` therefore prints `timed out`, `connection failed` or the class name, and a
`JimakuError` prints `HTTP <status>`. Nothing printed or logged can carry a URL or the key, so there
is no redaction code. Do not add any: replacing the exact URL and matching URLs with a regex were
both tried, and both failed in tests.

- Log a transfer failure with `cause_chain()`, never a traceback: a traceback's last line is the
  unsafe message. `download` does this under `-v`. `search` prints only its `error:` line.
- An alignment failure prints its exception class and keeps its traceback under `-v`. That traceback
  holds only local paths.
- Never log signed URLs, headers or bodies.

## Logging

- Root stays at `WARNING`: at `DEBUG`, urllib3 logs request paths and queries.
- The handler passes only the loggers in `LOGGED`. A level is not enough: urllib3 logs the full URL
  at `WARNING` when a response has a malformed header, even if the request succeeds.
- Do not replace the handler with `logging.basicConfig`. Under pytest, root already has handlers, so
  it would silently do nothing in every test.
- No module configures logging at import time. ffsubsync calls `logging.basicConfig` when imported,
  which does nothing only because the root callback has already added a handler.

## The sync spinner

`Report.working()` draws one transient line, only in a default run on an interactive stderr. With
`-q`, `-v`, a pipe or `TERM=dumb`, the output is byte-identical to having no spinner. Each part of
`working()` fixes a trap measured on Rich 15.0.0:

| Part | Without it |
|---|---|
| `Console(file=sys.stderr)` | `Console(stderr=True)` looks up `sys.stderr` on every write, finds the redirect in `sync_subtitle`, and the line freezes. |
| `force_terminal=sys.stderr.isatty()` | With `FORCE_COLOR` set, animation frames reach a pipe or a log. |
| `disable=` | Each sync leaves a blank line on a pipe or under `TERM=dumb`, and log lines tear the frame under `-v`. |
| `redirect_stdout=False`, `redirect_stderr=False` | Rich moves stdout writes to stderr, and stdout carries the `search` command. |
| A `Text` label in a `RenderableColumn` | A `TextColumn` drops `[erai-raws]` as markup and raises `KeyError` on `{BD}`. |
| `no_wrap=True`, `overflow="ellipsis"` | A long filename wraps onto more rows. |
| `inline()` on the subject | Rich passes escape sequences through to the terminal. |

`sync_subtitle` redirects stderr because ffsubsync always draws its own progress bar. Log lines
still arrive, because the handler keeps the stream it was created with.

A percentage from ffsubsync's `progress_handler` was built and removed. It covers audio decoding
only, and there is none when the reference is an embedded subtitle track.

## Color

jimaku-cli adds no color of its own. Rows, the summary and errors are plain
`print(..., file=sys.stderr)`. Leave alone the color that Rich, Typer and fzf draw by themselves:
override no `rich_utils` style.

## Global options

- `state.py` defines `Quiet` and `Verbose` once. The root callback and every command declare them,
  so they work before or after the subcommand. A new command needs those two parameters and
  `ctx.obj`.
- Option callbacks only update a state that already exists. A context whose parsing fails is never
  closed, so a callback must not open or build anything.
- `--version` belongs to the root only and has no short form, because `-V` is one shift key from
  `-v`.
