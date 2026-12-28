# jimaku-cli

Download Japanese subtitles from [jimaku.cc](https://jimaku.cc) alongside local
videos. Choose releases interactively, then reuse the generated download command
for new episodes.

## Installation

Install with [uv](https://docs.astral.sh/uv/) (recommended). On Windows x64,
follow the [PowerShell instructions](#windows-powershell) below.

```sh
uv tool install jimaku-cli
```

Or with [pipx](https://pipx.pypa.io/):

```sh
pipx install jimaku-cli
```

Requires Python 3.12 or newer. On Python 3.15, some dependencies do not yet
have prebuilt wheels and must be compiled from source, which requires a C/C++
compiler. To install without compiling, pass `--python 3.14` to `uv` or `pipx`
(for example, `uv tool install --python 3.14 jimaku-cli`).

fzf is bundled for the interactive picker. [FFmpeg](https://ffmpeg.org/download.html)
is required only for `--sync`.

## Quick start

Generate an API key on your [Jimaku account page](https://jimaku.cc/account) and
export it as `JIMAKU_API_KEY` (add this to `~/.bashrc` or `~/.zshrc` to persist it
across sessions):

```sh
export JIMAKU_API_KEY='your-api-key'
```

In fish, use `set -Ux JIMAKU_API_KEY 'your-api-key'`.

Run `jimaku search` on a directory of videos (defaults to the current directory;
subdirectories are not scanned):

```sh
jimaku search --rename --download                  # current directory
jimaku search /path/to/series --rename --download  # specific directory
```

Choose the Jimaku entry and subtitles interactively, fast-forwarding past episodes
that already have a match in your selected release(s) and format(s). `search`
constructs a reusable `jimaku download` command and prints it to stdout. Use
`search --download` to run the download right away. Reuse the printed command
manually or from cron as new episodes arrive (existing subtitles are skipped; see
[Scripts and cron](#scripts-and-cron)):

```sh
jimaku download /path/to/series --id 123 --release Netflix --release NanakoRaws --format srt --rename
```

In mpv, set `sub-auto=fuzzy` in `mpv.conf` to auto-load renamed subtitles with a
release suffix, or pass `--no-release-tag` (see [Renaming](#renaming)).

## Usage

### Interactive search

```sh
jimaku search           # choose an entry and releases, then print a download command
jimaku search -rsd      # shorthand for --rename --sync --download
```

`search` queries jimaku.cc for anime and live action using the first video's parsed
title and opens fzf to pick an entry. Ctrl-R opens the full catalog, which also opens
by itself when nothing matches.

Starting with the first episode, you pick one or more subtitles. `search` records the
release and the format of each, then checks the remaining videos in order against
both lists. It prompts again only if it reaches an episode with no match, for example
one that has your release only in another format, letting you add a fallback (or
finish with what you have). The order of your picks sets the priority order; choosing
several does not enable `--all`. Esc goes back one step. Ctrl-X finishes with your
earlier picks, or accepts any release and format if there are none.

By default, `search` only prints the `jimaku download` command to stdout. Passing
`--download` also runs that download immediately (effectively `jimaku search | sh`,
except it still prints the command to stdout).

### Downloading and matching

For repeat downloads, run the command emitted by `search`, or supply a Jimaku entry
ID, release patterns and formats yourself (replace the example values):

```sh
jimaku download . --id 123 --release Netflix --release NanakoRaws --rename
jimaku download . --id 123 --release 're:^Show\.S01E\d+\.[^.]+$' --format srt
jimaku download . --id 123 --format srt --format ass  # ass only where there is no srt
```

Existing output files are skipped unless `--overwrite` is set.

- **Release patterns:** Ordered preferences; omit `--release` to accept any release.
  Plain names match the release group or streaming service parsed from the remote
  filename by [GuessIt](https://github.com/guessit-io/guessit) (after Unicode NFKC
  normalization, so `ＡＢＣ` and `ABC` are equivalent). Prefix a pattern with `re:`
  to search the original remote filename with a regex; `search` generates one
  automatically when GuessIt finds no release. Both forms ignore case.
- **Formats:** `--format` lists the only formats to download, in priority order;
  files are not converted. Omit it to accept any format. Release priority comes
  first: `--format` ranks the files within each release. Remaining ties go to the
  newest file.
- **Episode matching:** Each run fetches the entry's file list once and matches
  episode numbers locally. Entries flagged as movies on jimaku.cc skip episode
  matching, so every video is offered the entry's whole file list.
- **Season renumbering:** jimaku-cli applies Jimaku's anime-relations rules to
  remote files (matching the site's episode filter), so a per-season `- 01` can
  match an absolute-numbered remote file like `13`.

See [known issues][known-issues] for filename-matching, renumbering,
output-collision, and mixed-format limitations.

### Options

Options shared by `search` and `download` (booleans default to false unless noted):

- `--rename` / `-r` / `--no-rename`: rename subtitles to match their video files
  (see [Renaming](#renaming)).
- `--release-tag` / `--no-release-tag`: add a release suffix to renamed filenames
  (on by default); ignored without `--rename`.
- `--sync` / `-s` / `--no-sync`: synchronize timing to the video with ffsubsync
  (see [Syncing](#syncing)).
- `--ffsubsync-args`: extra ffsubsync options as one quoted string; ignored without
  `--sync`.
- `--overwrite` / `--no-overwrite`: overwrite existing output files instead of
  skipping them.
- `--all` / `--no-all`: download every match instead of the best one per episode.

Search-only options:

- `--download` / `-d` / `--no-download`: run the download after printing the command
  (print-only by default).

Download-only options:

- `--id`: Jimaku entry ID (required).
- `--release`: repeatable release pattern in priority order (omit to accept any).
- `--format`: repeatable subtitle format in priority order: `srt`, `ass`, `ssa`,
  `vtt`, or `sub`, case-insensitively. Other formats are never downloaded (omit to
  accept any).

Global options (work before or after the subcommand, e.g. `jimaku -q download ...`
or `jimaku download ... -q`):

- `--quiet` / `-q`: only print output for new downloads or errors (hides `skipped`
  and `missing` rows).
- `--verbose` / `-v`: add diagnostic log lines; cannot be combined with `--quiet`.

`search` accepts `-q` and `-v`, passes them on to a `--download` run, and never
writes them into the command it prints. Explicit CLI flags override
[search environment variables](#search-environment-variables).

Run `jimaku --help`, `jimaku search --help`, or `jimaku download --help` for full
details, or `jimaku --version` for the installed version.

### Renaming

`--rename` names each subtitle after its video file with a release suffix and `.ja`
language tag (for example, `Show - 01.netflix.ja.srt`, or `Show - 01.ja.srt` when no
release is parsed). Keeping `.ja` last works out of the box with Jellyfin (which
detects Japanese and uses the release suffix as the track title). In mpv,
auto-loading files with a release suffix requires `sub-auto=fuzzy` in `mpv.conf`
(the default `sub-auto=exact` skips them).

The release suffix keeps releases in separate files, so a higher-priority release
appearing later still downloads alongside an earlier fallback and `--all` can save
multiple releases per episode. Pass `--no-release-tag` to omit the suffix and write
`Show - 01.ja.srt`, which mpv auto-loads by default. Releases in the same format
then share one filename: an existing subtitle is skipped even if a higher-priority
release appears later (unless `--overwrite` is set), and `--all` keeps only the best
match in each format.

### Syncing

`--sync` runs [ffsubsync](https://github.com/smacke/ffsubsync) on each subtitle after
it downloads, modifying the downloaded subtitle in place. ffsubsync syncs against an
embedded text subtitle track when the video has one, and against the audio otherwise.
It needs `ffmpeg` on `PATH`; without it, the run stops before downloading anything.
To use an FFmpeg elsewhere, pass `--ffsubsync-args '--ffmpeg-path /path/to/bin'`.

jimaku-cli passes ffsubsync the video, the subtitle, the output, and one option,
`--skip-sync-on-low-quality`. That is ffsubsync's own check for unattended runs, and
jimaku-cli sets none of its limits. With ffsubsync's defaults, a result is rejected
when its score is negative, its offset is over 30 seconds, or its framerate scale is
more than 0.1 from 1. A rejected subtitle is kept as downloaded and reported as
`failed  E07  alignment failed (AlignError): ...`. `--verbose` shows ffsubsync's
reason.

jimaku-cli chooses no other ffsubsync option. Yours go in `--ffsubsync-args` as one
quoted string, split like a shell command line but never run by a shell, and
appended last so your value wins when an option is given twice. jimaku-cli does not
check the options you add. With sync on, `search` copies the string into its
generated command, including values from `JIMAKU_SEARCH_FFSUBSYNC_ARGS`.

- **A subtitle that really is more than 30 seconds off** is rejected until you raise
  the limit. ffsubsync also searches only 60 seconds each way, so past that raise
  both:
  `--ffsubsync-args '--max-offset-seconds 90 --quality-max-offset-seconds 90'`.
- **A signs-and-songs track can be taken as the reference.** The result is then
  wrong and can still pass the check. For such a series, name the dialogue track
  with `--ffsubsync-args '--reference-stream s:1'` (the second subtitle track; the
  count starts at 0 and includes image tracks). Or use
  `--ffsubsync-args '--max-framerate-deviation 0.01'`: it rejects the wrong result
  and the subtitle stays as downloaded, but it also rejects a real framerate
  correction larger than 1%.

### Output

A download prints a header naming the entry and the directory, one row per
operation, and a tally, all to stderr. Each row gives the outcome, the episode (or
the video's filename when it has no episode number), and a detail (such as the
remote filename, sync result, or reason):

```text
Show (https://jimaku.cc/entry/123) -> Season 01/
  skipped     E06  [NanakoRaws] Show - 06.srt
  downloaded  E07  [NanakoRaws] Show - 07.srt
  synced      E07  offset +1.204s, scale 1.000
  missing     E08  no subtitles

1 downloaded, 1 synced, 1 skipped, 1 missing
```

A `missing` row says `no subtitles match --release or --format` when the entry has
subtitles for the episode but none in the releases and formats you listed. A `failed`
row gives the reason first and keeps the filename, so `grep failed` finds everything.
With `--sync`, a terminal shows a `syncing` line with a spinner while aligning; it is
erased when the `synced` row is printed and never reaches a pipe or a log.

Failures exit nonzero; missing subtitles alone do not fail the run.

## Search environment variables

Each `search` option can read a default from its own environment variable. Explicit
command-line options take precedence; unset or empty variables use the built-in
defaults.

| Search option | Environment variable |
| --- | --- |
| `--download` / `-d` / `--no-download` | `JIMAKU_SEARCH_DOWNLOAD` |
| `--rename` / `-r` / `--no-rename` | `JIMAKU_SEARCH_RENAME` |
| `--release-tag` / `--no-release-tag` | `JIMAKU_SEARCH_RELEASE_TAG` |
| `--sync` / `-s` / `--no-sync` | `JIMAKU_SEARCH_SYNC` |
| `--ffsubsync-args` | `JIMAKU_SEARCH_FFSUBSYNC_ARGS` |
| `--overwrite` / `--no-overwrite` | `JIMAKU_SEARCH_OVERWRITE` |
| `--all` / `--no-all` | `JIMAKU_SEARCH_ALL` |

In bash (for example, in `~/.bashrc`):

```bash
export JIMAKU_SEARCH_RENAME=true
export JIMAKU_SEARCH_SYNC=true
jimaku search --no-sync
```

In fish (`-Ux` stores an exported universal preference):

```fish
set -Ux JIMAKU_SEARCH_RENAME true
set -Ux JIMAKU_SEARCH_SYNC true
jimaku search --no-sync
```

- **Boolean values:** `true`, `1`, `yes`, or `on`, and `false`, `0`, `no`, or `off`,
  case-insensitively.
- **`JIMAKU_SEARCH_RELEASE_TAG`:** Applies only when rename is on, through
  `JIMAKU_SEARCH_RENAME=true` or `--rename`. Set it to `false` to omit the release
  suffix (for example, `Show - 01.ja.srt`), and pass `--release-tag` to include it
  for one invocation.
- **`JIMAKU_SEARCH_FFSUBSYNC_ARGS`:** Takes an option string such as
  `--reference-stream s:1` and applies only when sync is on, through
  `JIMAKU_SEARCH_SYNC=true` or `--sync`. Pass `--ffsubsync-args ''` to clear it for
  one invocation.
- **Emitted commands:** `download` ignores `JIMAKU_SEARCH_*` variables and uses only
  its built-in defaults and explicit arguments. Besides the entry and your picks,
  `search` emits only flags that differ from `download`'s defaults (in the examples
  above, it emits `--rename` but neither `--sync` nor `--no-sync`).

## Scripts and cron

`search` writes only the POSIX-shell-quoted `jimaku download` command to stdout;
all prompts, diagnostics, progress, and download output stay on stderr. You can
copy the command directly or redirect stdout into a script or crontab. Replay
ignores `JIMAKU_SEARCH_*` variables, and requires `JIMAKU_API_KEY`, `jimaku`, and
the original media paths.

Use `download`, not interactive `search`, in cron. Set `JIMAKU_API_KEY` and include
the directories containing `jimaku` (`command -v jimaku`) and `ffmpeg` (if using
`--sync`) on `PATH`, then paste the command emitted by `search` with `-q` /
`--quiet`:

```cron
JIMAKU_API_KEY=your-api-key
PATH=/home/user/.local/bin:/usr/local/bin:/usr/bin

0 * * * * jimaku download '/path/to/series' --id 123 --release Netflix --format srt --rename --sync -q
```

With `-q`, runs that find nothing new produce no output, so cron only reports (or
mails) when new subtitles are downloaded or an error occurs.

## Windows (PowerShell)

On Windows x64, use Python 3.14 to avoid compiling dependencies. Save your
[Jimaku API key](https://jimaku.cc/account) for your Windows account with `setx`.

```powershell
uv tool install --python 3.14 jimaku-cli
setx JIMAKU_API_KEY "your-api-key"
```

`setx` does not change terminals that are already open. Open a new terminal
window, then search:

```powershell
jimaku search 'C:\Videos\My Series' --rename --download
```

`--download` starts the download without having to replay the printed command.
That command uses POSIX shell quoting and may need editing for PowerShell or
`cmd.exe`.

For `--sync`, put `ffmpeg.exe` on `PATH` or use forward slashes in the path,
for example `--ffsubsync-args "--ffmpeg-path C:/ffmpeg/bin"`.

To fetch subtitles for new episodes automatically, run the printed command from
Task Scheduler. Create a task that starts `cmd.exe` with these arguments, using
double quotes in place of the command's single quotes:

```bat
/c jimaku download "C:\Videos\My Series" --id 123 --release Netflix --format srt --rename --quiet 2>> "%USERPROFILE%\jimaku.log"
```

Downloads and errors are added to `jimaku.log` in your user folder.

Japanese names can stop `search` with a `UnicodeEncodeError` when you save its output
to a file, and appear in the log as codes such as `\u30ac`. Setting `PYTHONUTF8=1`
fixes both, and applies to every Python program on your account:

```powershell
setx PYTHONUTF8 1
```

Use PowerShell 7.4 or newer to save the command with `>`. Older versions, including
Windows PowerShell 5.1, garble Japanese text even with this setting.

## Development

```sh
git clone https://github.com/jtkehler/jimaku-cli
cd jimaku-cli
uv sync --locked
uv run jimaku --help
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run basedpyright --level error
uv lock --check
```

## Acknowledgements

jimaku-cli builds on these open-source projects:

- [Anitopy](https://github.com/igorcmoura/anitopy) and
  [GuessIt](https://github.com/guessit-io/guessit) for parsing video and subtitle
  filenames.
- [ffsubsync](https://github.com/smacke/ffsubsync) (and
  [FFmpeg](https://ffmpeg.org/)) for subtitle timing synchronization.
- [fzf](https://github.com/junegunn/fzf) (via
  [fzf-bin](https://github.com/Bing-su/pip-binary-factory)) for interactive entry and
  release selection.
- [Typer](https://github.com/fastapi/typer),
  [Rich](https://github.com/Textualize/rich), and
  [Requests](https://github.com/psf/requests) for the CLI, terminal output, and
  HTTP client.

## License

[GNU GPL v3 or later](https://github.com/jtkehler/jimaku-cli/blob/main/LICENSE).

[known-issues]: https://github.com/jtkehler/jimaku-cli/blob/main/docs/known-issues.md
