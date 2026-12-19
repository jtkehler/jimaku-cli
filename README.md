# jimaku-cli

Download Japanese subtitles from [jimaku.cc](https://jimaku.cc) alongside local videos. Choose releases interactively, then reuse the generated download command for new episodes.

## Installation

Install from [PyPI](https://pypi.org/project/jimaku-cli/) with uv (recommended) or pipx:

```sh
uv tool install jimaku-cli
pipx install jimaku-cli
```

Requires Python 3.12 or newer.

The interactive picker bundles fzf on supported platforms, with a system `fzf`
fallback. [FFmpeg](https://ffmpeg.org/download.html) is required only for `--sync`.

## Setup

Generate an API key on your [Jimaku account page](https://jimaku.cc/account).
Authentication comes only from `JIMAKU_API_KEY`. Each search option can also read
its own environment variable; configuration files are not read.

```bash
export JIMAKU_API_KEY='your-api-key'
export JIMAKU_SEARCH_RENAME=true
export JIMAKU_SEARCH_SYNC=true
jimaku search . --no-sync
```

Bash preferences can go in `~/.bashrc`. In fish:

```fish
set -gx JIMAKU_API_KEY 'your-api-key'
set -Ux JIMAKU_SEARCH_RENAME true
set -Ux JIMAKU_SEARCH_SYNC true
jimaku search . --no-sync
```

Fish's `-Ux` stores an exported universal preference. The API-key examples export
into the current shell; supply `JIMAKU_API_KEY` separately in cron's execution
environment. Keep credentials private.

Typer reads these values on every search invocation. Explicit command-line
options take precedence; unset or empty variables use the built-in defaults.

| Search option | Environment variable |
|---|---|
| `--download` / `--no-download` | `JIMAKU_SEARCH_DOWNLOAD` |
| `--anime` / `--no-anime` / `--drama` | `JIMAKU_SEARCH_ANIME` |
| `--prefer-format` | `JIMAKU_SEARCH_PREFER_FORMAT` |
| `--all` / `--no-all` | `JIMAKU_SEARCH_ALL` |
| `--rename` / `-r` / `--no-rename` | `JIMAKU_SEARCH_RENAME` |
| `--overwrite` / `--no-overwrite` | `JIMAKU_SEARCH_OVERWRITE` |
| `--sync` / `-s` / `--no-sync` | `JIMAKU_SEARCH_SYNC` |
| `--ffsubsync-args` | `JIMAKU_SEARCH_FFSUBSYNC_ARGS` |

Boolean values accept `true`, `1`, `yes`, or `on`, and `false`, `0`, `no`, or
`off`, case-insensitively. Format values are `srt`, `ass`, `ssa`, `vtt`, or `sub`,
also case-insensitively. Set `JIMAKU_SEARCH_PREFER_FORMAT=ass`, not `--prefer-format ass`.
`JIMAKU_SEARCH_FFSUBSYNC_ARGS` takes an option string such as `--reference-stream 0:s:1`
and applies only when sync is on, through `JIMAKU_SEARCH_SYNC=true` or `--sync`. Pass
`--ffsubsync-args ''` to clear it for one invocation. The directory stays on the command line,
and the wizard still constructs release priorities.

To ignore the two example preferences for one invocation:

```sh
env -u JIMAKU_SEARCH_RENAME -u JIMAKU_SEARCH_SYNC jimaku search .
```

In the examples above, the generated download command includes `--rename` but
neither `--sync` nor `--no-sync`: the final sync value equals download's false
default. A final `srt` format preference is likewise omitted. Only preferences
that differ from download's defaults are emitted. Download uses only its built-in
defaults and explicit arguments, never search preferences.

## Usage

Run these in a directory containing videos, or replace `.` with its path.
Subdirectories are not scanned.

```sh
jimaku search . --rename --download  # choose an entry and releases, then download
jimaku search . --no-anime           # search live action instead of anime (or --drama)
jimaku search . --no-download        # print a reusable command without downloading
```

Type to filter and Enter to accept. In the entry picker, Ctrl-R starts a new search
with a manually entered title if none of the results is right. Use Tab/Shift-Tab to
mark releases in priority order. In a release picker, Esc returns to the entry list
and discards the releases chosen for that entry. Once a release is chosen, later
release pickers accept Ctrl-X to finish with the releases chosen so far, for example
when a new episode has no upload from them yet; rows marked in that picker are
ignored. Ctrl-C cancels, as does Esc in the entry picker. Search asks for fallback
releases only when needed; choosing several does not enable `--all`.

For repeat downloads, use the generated command or supply a Jimaku entry ID and
release names yourself (replace the example values):

```sh
jimaku download . --id 123 --release "GroupA" --release "GroupB" --rename
```

Release patterns are ordered preferences. Plain names match the parsed release
exactly after Unicode NFKC normalization, so `ＡＢＣ` and `ABC` are equivalent.
Prefix a pattern with `re:` to search the original filename with a regex.
Both forms ignore case.
Existing output files are skipped unless `--overwrite` is set.

Each run fetches the entry's file list once and matches episode numbers locally.
An entry that jimaku flags as a movie skips episode matching, so every video is offered
the entry's whole file list.
jimaku's anime-relations rules renumber remote files as the site's own episode filter
does, so a per-season `- 01` also matches a remote file numbered `13`. The video's
number is not renumbered: an absolute `- 13` does not find a remote `S02E01`, and where
a rule's ranges overlap one number can match two episodes (see
[known issues][known-issues], #8). The rules are cached in
the app directory (`~/.config/jimaku-cli/anime-relations.json` on Linux) and
revalidated on each run; the cached copy is used while jimaku is unreachable.

Options shared by `search` and `download`:

- `--rename` / `-r` / `--no-rename`: name subtitles after the video, adding the release and `.ja` tag.
- `--prefer-format`: prefer `srt` (default), `ass`, `ssa`, `vtt`, or `sub` within
  each release. Other formats remain eligible; files are not converted.
- `--all` / `--no-all`: download every match instead of the best one per episode.
- `--overwrite` / `--no-overwrite`: re-download existing targets.
- `--sync` / `-s` / `--no-sync`: synchronize timing to the video with ffsubsync. See
  [Syncing](#syncing).
- `--ffsubsync-args`: extra ffsubsync options as one quoted string, split like a shell
  command line but never run by a shell; ignored without `--sync`. Jimaku does not
  check the options you add. With sync on, search copies the string into its generated
  command, including values from `JIMAKU_SEARCH_FFSUBSYNC_ARGS`.

All shared booleans default to false. Search alone accepts `--anime` / `--no-anime` / `--drama`
(anime by default) and `--download` / `--no-download` (print-only by default).
Explicit negative flags override enabled search preferences.

Syncing modifies downloaded subtitles in place. See
[known issues][known-issues] for filename-matching and output-collision
limitations. Use `jimaku search --help` or `jimaku download --help` for all options.
`-h` is available alongside `--help` on the root command and both subcommands.
`jimaku --version` prints the installed version and needs no API key.

Every request to jimaku.cc identifies itself as
`User-Agent: jimaku-cli/<version> (https://github.com/jtkehler/jimaku-cli)`,
as jimaku's API documentation asks of clients.

### Syncing

`--sync` runs ffsubsync on each subtitle after it downloads. ffsubsync syncs against an
embedded text subtitle track when the video has one, and against the audio otherwise.
It needs `ffmpeg` on `PATH`; without it, the run stops before downloading anything. To use
an FFmpeg elsewhere, pass `--ffsubsync-args '--ffmpeg-path /path/to/bin'`.

Jimaku passes ffsubsync the video, the subtitle, the output and one option,
`--skip-sync-on-low-quality`. That is ffsubsync's own check for unattended runs, and
jimaku sets none of its limits. With ffsubsync's defaults, a result is rejected when its
score is negative, its offset is over 30 seconds, or its framerate scale is more than
0.1 from 1. A rejected subtitle is kept as downloaded and reported as
`failed  E07  alignment failed (AlignError): ...`. `--verbose` shows ffsubsync's reason.

Jimaku chooses no other ffsubsync option. Yours go in `--ffsubsync-args`. They come
last, so your value wins when an option is given twice.

- **A subtitle that really is more than 30 seconds off** is rejected until you raise the
  limit. ffsubsync also searches only 60 seconds each way, so past that raise both:
  `--ffsubsync-args '--max-offset-seconds 90 --quality-max-offset-seconds 90'`.
- **A signs-and-songs track can be taken as the reference.** The result is then wrong
  and can still pass the check. For such a series, name the dialogue track with
  `--ffsubsync-args '--reference-stream s:1'` (the second subtitle track; the count
  starts at 0 and includes image tracks). Or use
  `--ffsubsync-args '--max-framerate-deviation 0.01'`: it rejects the wrong result and
  the subtitle stays as downloaded, but it also rejects a real framerate correction
  larger than 1%.

## Scripts and cron

Search writes only the POSIX-shell-quoted command to stdout; all prompts,
diagnostics, progress, and download output stay on stderr. Replay ignores
all `JIMAKU_SEARCH_*` variables and config files, but still requires `JIMAKU_API_KEY`, the
`jimaku` executable, and the original media paths.
To save and run it only after successful setup:

```sh
jimaku search . --rename --no-download > download-subtitles.sh && sh download-subtitles.sh
```

Fish users should also replay this POSIX payload with `sh`, not fish.

Do not replay a command emitted with `--download` unless you want a second pass.
Use `download`, not interactive `search`, for cron:

```cron
0 * * * * /absolute/path/to/jimaku download "/path/to/series" --id 123 --release "GroupA" --rename --quiet
```

Replace the example values; `command -v jimaku` gives the executable path. Make
`JIMAKU_API_KEY` available in cron's execution environment, and FFmpeg available on
`PATH` if aligning.

A download prints a header naming the entry and the directory, one row per operation,
and a tally. Each row gives the outcome, the episode (or the video's filename when it has
no episode number) and the remote filename:

```text
Show (https://jimaku.cc/entry/123) -> Season 01/
  skipped     E06  [GroupA] Show - 06.srt
  downloaded  E07  [GroupA] Show - 07.srt
  synced      E07  offset +1.204s, scale 1.000
  missing     E08  no subtitles

1 downloaded, 1 synced, 1 skipped, 1 missing
```

A `missing` row says `no subtitles match --release` when the entry has subtitles for the
episode but none from the releases you listed. A `failed` row gives the reason first and
keeps the filename, so `grep failed` finds everything. With `--sync`, a terminal shows a
`syncing` line with a spinner while aligning; it is erased when the `synced` row is printed
and never reaches a pipe or a log.

`--quiet` / `-q` and `--verbose` / `-v` are global options: they work before or after
the subcommand (`jimaku -q download ...` or `jimaku download ... -q`). Quiet hides
`skipped` and `missing` rows, so a run with nothing new prints nothing at all. Verbose
adds diagnostic log lines and cannot be combined with quiet mode. `search` accepts both,
passes them on to a `--download` run, and never writes them into the command it prints.
Download output goes to stderr. Failures exit nonzero; missing subtitles alone do
not fail the run.

## Development

```sh
git clone https://github.com/jtkehler/jimaku-cli
cd jimaku-cli
uv sync --locked
uv run jimaku --help
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
uv lock --check
```

Download's built-in option defaults are the `DEFAULT_*` constants near the top of
`src/jimaku_cli/download.py`. Search shares them for its handling defaults and
generated-command comparisons, including negative flags when overriding a true
default. Change the constants rather than duplicating values across commands.

[GNU GPL v3 or later](https://github.com/jtkehler/jimaku-cli/blob/main/LICENSE).

[known-issues]: https://github.com/jtkehler/jimaku-cli/blob/main/docs/known-issues.md
