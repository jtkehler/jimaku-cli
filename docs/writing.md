# User-facing text

## Names

- **Tool:** `jimaku-cli` in prose, also at the start of a sentence. Never `Jimaku` or bare `jimaku`.
- **Site and service:** `Jimaku` or `jimaku.cc`, never lowercase `jimaku`.
- **Commands and executables:** code format, for example `` `jimaku search` `` and `` `ffmpeg` ``.
- **Other projects:** `uv`, `pipx`, `FFmpeg`, `fzf`, `fzf-bin`, `GuessIt`, `Anitopy`, `ffsubsync`,
  `Typer`, `Rich` and `Requests`.

## Prose

Write plain, direct technical prose without promotion, hedging, filler or "not X but Y" contrasts. Use
colons, semicolons, commas or parentheses instead of em dashes. Wrap `README.md` at 80 to 85 columns.

These texts were reviewed and are kept as written, even where they differ from the rules above:

- `description` in `pyproject.toml`
- the missing API key message in `cli.py`
- the `--quiet` help in `state.py`
- `could not retrieve files for entry` in `download.py` and `search.py`

## Help text

- End each command, argument and option description with a period.
- Use sentence case for panel titles. "Global options" holds exactly `-q` and `-v`; every other
  option is in "Options".
- Use no Markdown. Write `'re:'`, not a backticked form.
- Check the page at 80 columns. Long hyphenated words and long quoted examples get truncated.
- List `search` before `download`, which is their order of use. `app.add_typer` order sets it.
- Order options by relevance: required and command-specific options, then everyday file handling with
  each modifier after its parent (`--rename`, `--release-tag`, `--sync`, `--ffsubsync-args`), then
  rarer ones.

## README

The README is also the PyPI page, where relative links break. Link to repository files with
`https://github.com/jtkehler/jimaku-cli/blob/main/...`.

- Order sections from first run to reference. Keep all Windows instructions in `Windows (PowerShell)`
  and link there from `Installation`. Acknowledge direct open-source dependencies only.
- Leave out `.` in `jimaku search` examples. Give `jimaku download` examples a path, because the
  command that `search` emits has one.
- Use long flags in introductory examples. Show bundled short flags (`-rsd`) once, in
  `Interactive search`.
- Use realistic values such as `Netflix`, `NanakoRaws`, `'re:^Show\.S01E\d+\.[^.]+$'` and
  `--reference-stream s:1`, not placeholders such as `GroupA`.
- Show cron as a real crontab with `JIMAKU_API_KEY` and `PATH` at the top and a pasted
  `jimaku download ... -q` command.
- Leave out internals: the `User-Agent`, `DEFAULT_*` constants, Typer, the anime-relations cache, and
  a table of fzf keys (the picker's footer shows them).
