# `jimaku search`

The contract for the wizard in `search.py`, and the reasons that the code does not show.

## The wizard

Its job is to construct the release and format lists that `download` needs. It asks only about
episodes that the lists so far do not cover, so the number of prompts follows the number of distinct
releases and formats, not the number of episodes.

- Videos sort by episode number, numberless last, then by filename. The first video supplies the
  title query. The first prompt is for the first video that has subtitles. Use the number read for
  sorting for nothing else: a movie entry ignores it.
- The title query uses GuessIt's title only. In a replay of 11,697 directories it found the entry
  for 8,928. Trying Anitopy's title next found 156 more and cost 1,401 extra queries.
- Jimaku searches anime and live action separately and returns no scores. So `fetch_entries` queries
  both and ranks all results by the closest of an entry's three names, because Jimaku matches the
  query against all three. In a replay of 3,032 Kitsunekko directories whose entry was found, that
  entry came first for 85.8%, against 74.8% when the two lists were interleaved. RapidFuzz's `ratio`
  also gave 85.8%, so `difflib` is enough.
- The full catalog opens when there is no title, when nothing matches, or on Ctrl-R.
- Each accepted prompt records the picked files' releases and formats as two lists without
  duplicates. Priority is prompt order, then mark order within a prompt.
- A later episode prompts again when no file matches both lists. A listed release available only in
  an unlisted format counts as no match. The prompt offers every supported subtitle.
- Picking several releases does not turn on `--all`, and does not require each release for every
  episode.
- A pick records a release and a format, not that exact file. The lists are independent, so together
  they can select another file ([known issue
  11](known-issues.md#11-separate-release-and-format-lists-can-override-a-pick)). This is accepted.

Keys that do more than their footer says:

- **Esc** in the release picker undoes the whole previous prompt. It restores the releases, formats
  and errors saved before that prompt, because walking back with the current picks would skip the
  prompt they came from: they already cover its episode. At the first prompt it returns to the entry
  picker with the same results and filter, without a new search.
- **Ctrl-X** keeps earlier picks and ignores the current marks. At the first prompt, the command
  then accepts any release and format.
- **Ctrl-R** works in title results only, even when the local filter matches nothing.

Failure handling:

- API errors and an empty catalog exit nonzero at once.
- Videos without subtitles are skipped silently. If no video has any, the exit is nonzero.
- Unreadable episode numbers are reported when the walk ends, and the exit is nonzero. Esc back past
  such a video discards its error. Ctrl-X only avoids the videos that come later: an error already
  recorded still fails the search.
- A failed or cancelled setup emits no command and starts no download.
- A successful search prints no status lines. `-v` logs each video that was prompted for or has no
  subtitles, but not those that earlier picks cover.

## Release patterns

Jimaku's most common naming, `(CR 1920x1080 x264 AAC)`, often resolves to neither a release group
nor a streaming service. `release_pattern` then builds a `re:` pattern from the filename. It does
the same when a label itself starts with `re:`.

**The recorded pattern must match the file it came from.** Otherwise the wizard prompts again on
every episode, and the command downloads something else.

The comments in `release_pattern` and `_episode_span` say which parts stay literal and why.

## The emitted command

One `jimaku download` invocation is the whole of stdout: the entry ID, the release list, the format
list, then the handling options, with absolute paths and POSIX quoting from `shlex.join`.

- Emit a handling option only when it differs from its `DEFAULT_*` constant in `download.py`, as a
  positive or negative flag. Emit every picked format, `srt` included.
- Emit a modifier only with its parent: `--no-release-tag` with `--rename`, and a nonblank
  `--ffsubsync-args` with `--sync`.
- Never emit `-q` or `-v`. They still apply to the search and to a `--download` run.
- With `--download`, flush the command, print a blank line on stderr, then call `download()`
  directly with every resolved value. Never execute the emitted string.

To save and run a command, use `jimaku search --no-download > get.sh && sh get.sh`. A pipe to `sh`
reports the exit status of `sh` and can hide a failed setup.

## Environment preferences

- Each search option declares its own `typer.Option(envvar=...)`. An explicit flag wins over the
  variable, and the variable wins over the default.
- Keep Typer's default `show_envvar=True`. Setting it to `False` also removes the variable's name
  from the error for an invalid value.
- `search` has no `--release` or `--format`, because it produces them. It takes no preference for
  them or for the directory.
- `download` reads no `JIMAKU_SEARCH_*` variable, so an emitted command replays the same way
  anywhere.

## Adding a shared option

1. Add a `DEFAULT_*` constant and the option in `download.py`.
2. Add the same option with an `envvar` in `search.py`, in the same position with the same help.
3. Add it to the command emission and to the direct `download()` call.
4. Add it to the options list and the environment variable table in `README.md`.

## fzf

Every picker goes through `choose()`. Extend it instead of adding a second fzf call or a UI
framework.

- An `fzf` on `PATH` is never used, only the one that `fzf-bin` installs beside `jimaku`. This works
  in any virtual environment, including those of `uv tool`, `uvx` and `pipx`. It does not cover
  `uv run --with` or `pip install --user`, which install the executable elsewhere.
- The minimum is 0.76.0, the first version that matches composed and decomposed kana (`ガンダム`) with
  each other.
- Keep stderr inherited, so the picker stays out of the command on stdout.
- Remove `FZF_DEFAULT_OPTS` and `FZF_DEFAULT_OPTS_FILE` from the child's environment. A user's
  defaults could accept a row by themselves or change the output format.
- Map results back by row number (`--accept-nth={n}`). Two escaped labels can be equal.
- Keep `--bind=enter:accept-non-empty`. With the plain `accept`, Enter on a filter without matches
  exits 1, which `choose()` treats as a cancelled search.
- Pass no `--color` or `--no-color`. A fixed palette ignores the terminal's theme. The only styling
  is the dimmed `(anime movie) (2132)` suffix that tells same-name entries apart.

## Planned: title languages with Ctrl-T

In the entry picker, Ctrl-T would cycle the shown and searchable title through romaji, Japanese and
English, with `entry.name` in place of a missing translation. It keeps the filter and needs no
request. Checked on the bundled fzf 0.76.0, with rows of four tab-separated fields (`name`,
`japanese_name`, `english_name` and the dimmed suffix):

```sh
--with-nth=1,4 --bind='ctrl-t:change-with-nth(2,4|3,4|1,4)'
```

Hidden columns do not help: fzf searches only the fields it shows.
