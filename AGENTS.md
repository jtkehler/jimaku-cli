# jimaku-cli

Downloads Japanese subtitles from [jimaku.cc](https://jimaku.cc) alongside local anime and
live-action videos. Two uses matter equally:

- `jimaku search`: an interactive wizard that prints a reusable `jimaku download` command.
- `jimaku download`: non-interactive, re-run from cron to fetch new episodes unattended.

## Commands

```sh
uv run pytest -q                                   # all tests
uv run pytest -q tests/test_parser.py -k movie     # one file, filtered
uv run pytest -q --ignore=tests/test_search_fzf.py --ignore=tests/test_sync_progress.py  # 2 s
uv run ruff check .
uv run ruff format --check .
uv run basedpyright --level error                  # what CI enforces
uv lock --check
```

- The 2-second run skips the PTY tests, which take most of a full run. Run all tests before you
  finish.
- Without `--level error`, basedpyright also prints about 1,000 known warnings. Do not change
  unrelated code to silence them.
- Verify with `uv run`; routine checks need no `uv build` or `dist/`.
- Manage dependencies with `uv add` and `uv remove`.

## Read before changing

These files hold the contract and its reasons. Read the one that covers your change first,
and update it in the same commit when the behavior changes.

| Changing | Read |
|---|---|
| `search.py`, the pickers, the emitted command, search environment variables | [docs/search.md](docs/search.md) |
| `parser.py`, `download.py`, `api.py`, `postprocess.py`: matching, naming, writing, sync | [docs/download.md](docs/download.md) |
| `output.py`, `state.py`, `cli.py`, or anything printed or logged | [docs/output.md](docs/output.md) |
| `README.md`, help text, or any user-facing wording | [docs/writing.md](docs/writing.md) |
| A wrong match, pick or output name | [docs/known-issues.md](docs/known-issues.md): numbered, some accepted on purpose |
| Anything for Windows | [docs/windows.md](docs/windows.md): open work and accepted limits |
| The options that `--sync` passes to ffsubsync | [docs/ffsubsync-benchmark.md](docs/ffsubsync-benchmark.md): measurements |
| The version, a tag, or `release.yml` | [docs/releasing.md](docs/releasing.md) |

Designs that are implemented are not kept in `docs/`. Git history has them.

## Invariants

- **`search` prints exactly one command to stdout, and nothing else.** `download` writes only to
  stderr. Prompts, progress, errors and logs always go to stderr.
- **`download` never prompts and is safe to re-run.** Anything chosen in `search` must be
  expressible as `download` flags.
- **`search` and `download` must decide identically**, or the emitted command does not reproduce
  the session. Both use `filter_release`, `parser.Listing` and `video_episode`; extend those
  rather than adding a second matcher.
- **Never print or log the message of a `requests` exception or `JimakuError.message`.** They can
  hold URLs or the API key. Use `describe()` and `cause_chain()` from `output.py`.
- **Filenames and API labels are untrusted.** Print them through `Report`, a logger, or `log_error()`
  for fatal errors, which all escape them. Call `inline()` yourself only for fzf text. Never escape
  the command on stdout: it is literal data.
- **One bad file must not abort the batch.** Report a `failed` row and continue. Any failure exits
  nonzero; skipped or missing files alone exit 0.
- **Write files atomically**, through a temporary unique to the call. A truncated subtitle would
  count as existing and be skipped forever.
- **Fetch an entry's listing once per run** and match episodes locally. The API allows 25 requests
  per 60 seconds.

## Gotchas

- `search.py` and `download.py` each declare `directory` and the shared options (`--rename` to
  `--all`). Keep their order and help text identical, and keep the README list in the same order. To
  add one, follow [the checklist](docs/search.md#adding-a-shared-option).
- `fzf-bin` and `ffsubsync` look unused at import level. `search.py` runs the fzf executable, and
  `postprocess.py` imports ffsubsync lazily, because it is slow to load and configures root logging
  when imported. Keep both, and keep the import lazy.
- Only `parser.py` imports GuessIt and Anitopy. Pass its functions original basenames.
- Keep option parsing, validation and environment variables native to Typer: no command subclass
  and no private Click import.
- Test the fzf pickers and the sync spinner on a real PTY, as `tests/test_search_fzf.py` and
  `tests/test_sync_progress.py` do. A test runner's captured stderr is never a terminal.
- When you report an API check, say whether it used fixtures or the live site.

## Style

- `download.py` is the style reference: commands before helpers, multiline `Annotated` options.
- Prefer simple, readable code over exhaustive filename edge cases. When a design starts growing
  knobs, trim the scope.
- In prose, the tool is `jimaku-cli` and the site is `Jimaku` or `jimaku.cc`. Do not use em dashes.
- Commits follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/).

## Non-goals

Library monitoring, a built-in scheduler, writing to the user's crontab, a directory-to-entry
database, per-directory state files, sequel discovery, a bulk file browser, config files,
`--dry-run`, a manual episode offset, format conversion, and structured output.
