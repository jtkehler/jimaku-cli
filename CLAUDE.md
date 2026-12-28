# jimaku-cli

Downloads Japanese subtitle files from [jimaku.cc](https://jimaku.cc) alongside local
anime and live-action videos.

The tool is used two ways, and both matter equally:

- **Interactively**, to find an entry and pick a subtitle release for a series the first time.
- **From cron**, to fetch subtitles for new episodes of an airing series without supervision.

This dual use drives most of what follows. An unattended run must be idempotent, must report
clearly enough that a mailed log is actionable, and must never require a prompt. Anything decided
interactively must be expressible as flags; search preferences may come from per-option environment variables.

## Commands

Root help summarizes the tool as `"Download Japanese subtitles from jimaku.cc."` and lists
`search` before `download` (workflow order via `app.add_typer` registration order, which also sets
shell-completion order). Both subcommands keep their options in a single flat "Options" panel
ordered by relevance: required or command-specific options first, then everyday file-handling
options with dependent modifiers paired directly beneath their parent (`--rename` then
`--release-tag`, `--sync` then `--ffsubsync-args`), then less common selection tweaks.

The root command and both subcommands accept `--help` / `-h`. The root command alone accepts
`--version`, which prints `jimaku-cli <version>` and exits 0. It has no short form (`-V` is one
shift key from `-v`) and is listed in the plain "Options" panel beside `--help`: "Global options"
means exactly `-q` and `-v`. After a subcommand it is a usage error like any unknown option.

The console script is `cli:run`, not `cli:app`, because only the call can pass
`windows_expand_args=False`. Without it, Typer expands arguments on Windows, and a directory named
`Show [1]` becomes its sibling `Show 1`.

### Global options

`--quiet` / `-q` and `--verbose` / `-v` belong to the root command and to every subcommand. They
are accepted before or after the subcommand name and are listed under a "Global options" panel in
every help page.

| Flag | Behavior |
|---|---|
| `--quiet` / `-q` | Show only `downloaded`, `synced` and `failed` rows, and errors. Skipped/missing-only runs stay silent. |
| `--verbose` / `-v` | Add diagnostic logs. `download` also logs the cause chain of each transfer failure and a traceback for each alignment failure. |

### `jimaku download [DIRECTORY]`

The core command. Walks the video files in a directory (default `.`), determines each one's
episode number, matches it against the entry's file listing (fetched once per run), picks the
subtitles matching the requested releases and formats, and writes them alongside the video.
Episodes that already have a subtitle are left alone. Non-interactive and safe to re-run.

| Flag | Behavior |
|---|---|
| `--id N` | Jimaku entry ID (required). |
| `--release PATTERN` | Repeatable in priority order. Matched case-insensitively against the parsed release group or streaming service in the remote filename (after NFKC normalization), or prefix with `'re:'` for a filename regex. Omit to accept any release. |
| `--format FORMAT` | Repeatable in priority order. The only formats to download, ranked within each release priority. Accepts `srt`, `ass`, `ssa`, `vtt`, and `sub`, case-insensitively. Omit to accept any format, newest first; no conversion. |
| `--rename` / `-r` | Rename subtitles to match their video files. Off by default, which keeps the remote filename apart from lowercasing its extension. |
| `--release-tag` / `--no-release-tag` | Add a release suffix to renamed filenames. On by default; ignored without `--rename`. `--no-release-tag` writes `<video stem>.ja.<ext>`, so with `--all` only the best match in each format is saved. |
| `--sync` / `-s` | Sync subtitle timing to the video with ffsubsync and ffsubsync's own quality gate. |
| `--ffsubsync-args ARGS` | One quoted string of extra ffsubsync options, split with `shlex.split()` (never run by a shell) and appended after jimaku-cli's own video, input and output operands and its gate flag, so the user's options win. Ignored without `--sync`. Not validated: the user is responsible for what it contains. |
| `--overwrite` | Overwrite existing output files instead of skipping them. |
| `--all` / `--no-all` | Download every matching subtitle instead of only the best match, each to its own file. Off by default. Later explicit boolean settings win. |

### `jimaku search [DIRECTORY]`

An interactive wizard, and the front door for a series being set up for the first time. Its job is
to **construct** the release and format lists that `download` needs, asking only about episodes
whose answer isn't already determined. The directory defaults to `.`.

A session:

1. Sort the directory's videos by episode number, with numberless videos last and filenames
   breaking ties.
2. Search anime and live action entries using the first video's parsed title; prompt to choose an
   entry or press Ctrl-R to browse the full catalog.
3. Fetch the chosen entry's listing once, list that episode's files, and use fzf to choose one or
   more, marking in priority order.
4. Record the chosen files' releases and formats in mark order, as two lists, deduplicating each
   without reordering and falling back to a regex synthesized from the filename when the release
   can't be parsed.
5. Advance through the remaining episodes, testing each against both lists so far. At the first
   episode where nothing matches, which includes a listed release only in an unlisted format, prompt
   again with every supported subtitle for that episode and append the chosen releases and formats
   as the next priorities. Continue to the end of the directory, or stop early with Ctrl-X; rows
   marked in that prompt are ignored, and download reports any episode still missing. Ctrl-X at the
   first prompt records nothing, so the command omits `--release` and `--format` and accepts any.
6. Emit the `jimaku download` command: the entry ID, the accumulated release list and then the
   format list, both in priority order, and the effective handling options. With `--download`, then
   call the existing downloader directly with those values; do not execute the emitted shell string.

Release prompts correspond to the distinct releases and formats the season actually needs, not the
number of episodes. Priority order is discovery order across prompts and mark order within each
prompt. Selecting multiple releases does not enable `--all` or require every release for every
episode; the existing any-match fast-forward and download ranking remain unchanged.

Entry selection is single-choice fzf; subtitle selection enables multi-choice. The picker header
gives context (`Results for …`, `All entries`, `E01 - Ao Haru Ride`) and the footer lists the keys.
Entry rows end in a dimmed `(anime movie) (2132)` to tell same-name adaptations apart. Use
Tab/Shift-Tab to mark releases, Enter to accept marks (or the highlighted item if none are marked),
and Ctrl-C to cancel; Esc also cancels in the entry picker. In title results only, Ctrl-R opens the
full catalog, even when the local fuzzy filter has no matches. In a release picker, Esc undoes the
previous accepted prompt, restoring the releases, formats and per-episode failures recorded before
it. At the first release prompt, Esc returns to the entry picker with the same results and filter
and no new API search; the next chosen entry's walk restarts from the first video. Use fzf's row
numbers (`--accept-nth={n}`) to map escaped labels back to original objects, not label equality or
filename parsing. The shared `choose()` helper returns the extra key pressed (empty for Enter),
those indices in mark order and the filter text; an extra key returns no indices. Search needs an
interactive terminal, but stdout can be redirected to save the command; `download` remains the
unattended interface.

`fzf-bin` installs the fzf executable in the environment's scripts directory, beside `jimaku`, and
has no Python module. `search.py` builds the path from `sysconfig.get_path("scripts")` and runs only
that executable: a system `fzf` on `PATH` is never used, and a missing executable is a launch error.
This works in any virtual environment, including those of `uv tool`, `uvx` and `pipx`. It does not
cover `uv run --with` or `pip install --user`, which put the executable in another directory. The
minimum is 0.76.0, the first fzf that matches composed and decomposed kana (`ガンダム`) with each
other. Its wheels need macOS 13, glibc 2.28 or musl 1.2; on other platforms the install compiles fzf
with Go.

Invoke it with `subprocess.run`, UTF-8 input, captured stdout, and inherited stderr so the UI stays
out of the command payload. `run()` drains the result while fzf is still running. Do not replace it
with a wrapper that waits before reading: a sufficiently large multi-selection fills the result pipe
and deadlocks.

Exclude `FZF_DEFAULT_OPTS` and `FZF_DEFAULT_OPTS_FILE` from the child's environment so shell
defaults cannot auto-accept entries or change the result protocol. Leave the parent environment
unchanged. Except for a picker's expected extra key (which fzf can report with exit 1 when its local
filter has no matches), cancellation, an empty selection, or a nonzero fzf exit aborts setup.
Executable launch errors go through `log_error`. No failed selection emits a command or starts
a download.

**Title search uses only GuessIt's title.** Jimaku searches anime and live action separately, so
`fetch_entries` queries both and interleaves the results, anime first. An empty query loads the full
catalog, sorted by name: when GuessIt finds no title, when neither search matches, or on Ctrl-R.

API/network errors and an empty catalog exit nonzero immediately; Typer handles Ctrl-C. This routing
applies to titles only: episode parsing still uses Anitopy with a GuessIt fallback, and named
releases still use GuessIt's group/service fields.

**`search` takes no `--release` or `--format`; it produces them.** It does take the shared handling
options (`--rename` / `-r`, `--release-tag`, `--sync` / `-s`, `--ffsubsync-args`, `--overwrite`,
`--all`), including their negative boolean forms, in the same order and with the same help text as
`download`. Every picked format is emitted, `srt` included.
Only nondefault resolved preferences are recorded in the command: compare against the shared
`DEFAULT_*` constants in `download.py`, emitting a positive or negative flag only when a boolean
differs from its default. Currently this omits `--release-tag` when true and the other handling
booleans when false. A modifier is emitted only with its parent: `--no-release-tag`
directly after `--rename`, and a nonblank `--ffsubsync-args` string, as given, when sync is on.
Immediate execution still passes every resolved setting directly to `download`, including false
values.
Selecting a file chooses its release and its format, not that exact file. The two lists are
independent, so together they can select another file than the one picked
(see [known issue 11](docs/known-issues.md)).

Verbosity is not a handling option. `search` accepts the global flags: `--verbose` shows
diagnostics during the search itself, `--quiet` leaves search's own prompts alone, and both reach
a `--download` run through the shared state. Neither is ever written into the emitted command.

| Flag | Behavior |
|---|---|
| `--download` / `-d` | Print the command, then run the download with the selected entry, releases, formats, and handling options. |
| `--no-download` | Print the command without downloading. This is the default. |

**The emitted command is the payload, and it is the whole of stdout.** One formatted `jimaku
download` invocation: the entry, the constructed release and format lists, the pass-through options,
absolute paths, correct POSIX shell quoting. Prompts, entry lists, progress, and download output
belong on stderr. Preserve literal argument data in the payload with `print()`; Typer's echo can
strip ANSI bytes on redirected stdout. A successful search prints no status lines; `--verbose` logs
each video prompted for or skipped for lack of subtitles.

To save and run the command only after successful setup:

```sh
uv run jimaku search --no-download > download-subtitles.sh && uv run sh download-subtitles.sh
```

An ordinary `search | sh` pipeline reports the consumer's status and can hide a setup failure.
Do not replay or pipe a command emitted with `--download` unless a second download pass is intended.
Failed or cancelled setup emits no command and starts no download. With `--download`, the command
is emitted and flushed before downloading begins, a blank line on stderr separates it from the
download's output, and download failures propagate a nonzero exit.
Videos without subtitles are skipped silently, but setup where no video has any exits nonzero.
Unreadable episode numbers are reported when the walk ends, and also exit nonzero.

## Authentication and search preferences

An API key is required for search and download; root help and `--version` remain available
without one, because both are eager. Read
`JIMAKU_API_KEY` on every root invocation, not at import time. An absent or empty value reports
how to set it and exits nonzero. No config file or other credential source is consulted, and
there is no `config` command.

Each search option declares its own native `typer.Option(envvar=...)`: `JIMAKU_SEARCH_DOWNLOAD`,
`JIMAKU_SEARCH_RENAME`, `JIMAKU_SEARCH_RELEASE_TAG`, `JIMAKU_SEARCH_SYNC`,
`JIMAKU_SEARCH_FFSUBSYNC_ARGS`, `JIMAKU_SEARCH_OVERWRITE`, and
`JIMAKU_SEARCH_ALL`. Typer reads values on each invocation. Explicit command-line options
take precedence over environment values, which take precedence over built-in defaults. Unset
or empty variables use defaults. Native boolean conversion applies. The ffsubsync
option string is forwarded unchanged, included in the generated command, and split only at
the ffsubsync call; an explicit `--ffsubsync-args ''` clears its environment preference.
The directory remains a positional argument,
and search constructs releases and formats rather than accepting preferences for them.

Keep all parsing, validation, help, and completion native to Typer. There is no command subclass,
custom environment parser, or private Click import. Keep Typer's default `show_envvar=True` on
these options: `show_envvar=False` also strips the environment variable name from invalid-value
error messages. Invalid environment values exit 2 before
work, unless an explicit CLI value overrides them. Boolean values accept `true`/`1`/`yes`/`on`
and `false`/`0`/`no`/`off`, case-insensitively. Use `env -u VARIABLE jimaku search` to ignore
one preference for an invocation.

Download's built-in option defaults live as `DEFAULT_*` constants at the top of `download.py`;
verbosity is global and has none.
Search imports the shared handling defaults; command emission compares resolved
values against those same constants, including emitting negative flags for false overrides of
true defaults. Search defaults to print-only. Download defaults currently accept any release and
format, with `--release-tag` true and the other handling booleans false.

Download reads neither search preferences nor config files: its built-in defaults and explicit
arguments are the entire handling contract. A generated command captures the picks and nondefault
resolved preferences and is POSIX-quoted with `shlex.join`; replay it with `sh`, including from
fish. Replay still needs the API key, executable, and original absolute media paths. Supply
credentials separately in cron's execution environment and keep them private.

## Behavioral rules

**Every video is considered.** Search sorts videos by episode number and keeps numberless
files last. `parse_episode` prefers a single decimal Anitopy token and falls back to an
integer from GuessIt. A list of episodes has no single number. Without a number,
`video_episode` raises `ValueError` with the original filename if GuessIt identifies an
episode. Report it and continue. Other numberless videos receive the whole listing.
Fractional episodes and numbered specials can still be read as ordinary episodes
(see [known issues 1 and 2](docs/known-issues.md)).

**The entry's type decides whether anything is read for an episode.** An entry flagged as a movie
has no episodes, so neither its videos nor its remote files are read for one: every video receives
the whole listing and is reported by its filename, whatever number its name holds. A filename
cannot settle this, because GuessIt types a name with a bracketed group and a CRC as an episode
with or without a number. Both commands ask `video_episode` in `parser.py`, which holds this
rule. For an entry not flagged as a movie, it classifies a video by its filename alone: GuessIt
also reads directories, and a parent such as `Season 1` would turn a movie into an episode with
an unreadable number.
`search` still sorts the directory by parsed number before any entry is chosen; that number orders
the walk and nothing else.

Numberless files need a defined position in that sort rather than an incidental one, because
`search` reads the first item in the list to derive its search title and its first prompt.

**Episodes are matched client-side, from one listing.** Jimaku's `/api` is rate limited (25
requests per 60 s), so a run requests each entry's listing once (download also fetches the entry)
and never uses the server's `?episode=` filter. `parser.Listing` reads each remote filename's
episode range with Anitopy, falling back to GuessIt only when Anitopy finds none, after Unicode
NFKC normalization, so it reads fullwidth names such as `＃01` that Jimaku's raw `?episode=`
filter does not. Files without an episode reach only numberless videos, and movie entries skip
matching. The reading is still a best-effort guess from remote filenames.

**Pass original basenames to the parsing functions in `parser.py`.** Both libraries receive
NFKC-normalized text for episodes, titles, type and release. Cache the library results for the
CLI process and treat them as read-only. Anitopy's key is the normalized name. GuessIt's key
also includes the movie flag. Keep display, file operations, errors and regex matching on the
original names. GuessIt's `name_only=True` keeps slashes introduced by NFKC inside a basename.

Anitopy 2.1.1 raises `AttributeError` on a name that ends in an episode or volume keyword
(`Show Ep.mkv`) and on some that end in a number after a bracket
(`Rozen_Maiden_(2013)_004.srt`). `_anitopy` returns no result for such a name, so GuessIt
alone reads it. No Anitopy release fixes either fault.

Use the same GuessIt options throughout. Ignore user configuration, prefer absolute episode
numbers and year-first dates, exclude country detection, recognize `エピソード` and treat
`sdh`, `cc` and `forced` as subtitle flags. Use `type="movie"` for movie listings.
Before entry selection and for other listings, let GuessIt infer the type so a numberless
OVA can still use the whole listing.

Pass `listing.movie` through release selection, filtering and renaming. `parse_release` uses
the group first, then the streaming service. Keep exact identities such as `Amazon` and
`Amazon Prime` distinct. Regex-only and unfiltered downloads skip release lookup unless
`--rename` with `--release-tag` needs the provider.

Absolute and per-season numbering meet through Jimaku's anime-relations rules, applied as the
server applies them: to each file's range, never to the video's number. A local `- 01` matches a
remote file numbered `13` when a rule moves 13 to 1; a local `- 13` does not match a remote
`S02E01`. Unlike the server, only rules that stay within the entry's own AniList ID apply. The
relations document is cached as `anime-relations.json` in `typer.get_app_dir("jimaku-cli")` and
revalidated by content hash on every run. When jimaku.cc is unreachable the cached copy is used;
without one, the listing fails. A failed cache write never fails a run.

**`--release` and `--format` are strict lists in priority order.** A file must match both, and a
listed release available only in an unlisted format is reported as missing, never downloaded.
Patterns are tried in the order given and the first that matches wins; with `--all`, every match is
kept, ordered by pattern priority and then by format order, recency (newest first), and filename.
Format order never outranks release priority. An omitted list accepts anything: without `--format`,
no format is preferred and recency ranks the files. `--release` is repeatable rather than
comma-separated, because regexes contain commas; `--format` is repeatable to match it.

**`search` and `download` must decide identically.** The wizard's fast-forward asks the same
question `download` asks (does any file for this episode match the releases and formats so far), and
the two have to answer it the same way, or the emitted command won't reproduce the session. One
matcher, used by both; episode matching is likewise shared through `parser.Listing`, and the
entry-type rule through `video_episode`.

**An unparseable release becomes a regex.** Jimaku's dominant naming, the parenthesized
`(CR 1920x1080 x264 AAC)` form, doesn't reliably resolve to a release group or streaming service, so
the wizard can't always name what the user just picked. When it can't, it synthesizes a `re:`
pattern from the filename instead. Either way the recorded pattern must be one the matcher will
match against the file it came from. Otherwise, the wizard re-prompts on every episode and the
emitted command downloads something other than what was chosen.

The fallback also covers labels starting with the reserved `re:` prefix. For a series, use the
selected remote file's own `parse_episode_range` before renumbering. Only a single episode
with one unambiguous, equal-valued decimal run in the original stem can become `\d+`.
Adjacent numbers separated only by spaces or commas, including fullwidth forms, are
ambiguous. Preserve season, codec, resolution and revision text. Movies, ranges and uncertain
stems stay exact. Allow a different subtitle extension in every case; `--format` decides which
formats are downloaded.

**Every request identifies the tool.** Jimaku asks API clients for a descriptive `User-Agent`
and logs it beside each request's IP. `JimakuClient` sets
`User-Agent: jimaku-cli/<version> (<repo URL>)` on its session, so `/api`, `/anime-relations`
and file downloads all carry it and no call site sets a header. The version is read from package
metadata (`jimaku_cli.__version__`), so `pyproject.toml` is the only place it is written. The
repository URL is a literal in `api.py`; `[project.urls]` carries the same URL for package
metadata and is not read at runtime. The header deliberately holds no library, Python, or OS
tokens.

**Not every file under an entry is a subtitle.** Entries also carry ZIP archives and stray
uploads. Candidates are restricted by extension.

**Output naming: the language tag goes last.** When `--rename` is on, a sidecar is the video's
stem, then the release, then the language; `--no-release-tag` leaves the release out. Media servers
scan suffix tokens right-to-left and take the first that resolves as a language, so anything after
the language tag breaks detection.
Release labels must never be two-letter abbreviations that collide with a language code or a
disposition flag: `cr` is a valid language code, and `hi`, `cc`, and `sdh` are hearing-impaired
flags. A colliding label produces a silently mislabeled track.

Use fullwidth slashes in the sidecar label so a normalized provider such as `My/Group`
stays within one filename. Keep the normalized provider for release matching.

Remote filenames are otherwise used as they are: Jimaku sanitizes them on import, including for
Windows, so jimaku-cli has no filename checks of its own.

**Skip-existing is by output path.** An episode is done if the file that would be written is
already there. `--overwrite` overwrites existing output files instead of skipping them. A changed
release label can give `--rename` a new path and trigger a download even when an older sidecar
exists. With `--no-release-tag` the path holds no release, so a higher-priority release that appears
after an episode's first download is skipped. `v2` re-releases are invisible to this check, which is
accepted for now.

**Downloads are atomic.** A run killed partway through must not leave a truncated subtitle behind,
since a truncated file counts as an existing subtitle and would be skipped forever after. A
post-processing rewrite is atomic on the same terms, and renames from a temporary unique to the call
rather than to the file, so two runs over one directory cannot cross their outputs. A name long
enough to be truncated to fit the filesystem otherwise loses exactly the tail that told it from its
neighbour.

**One bad file must not abort the batch.** The entry and its listing are fetched before any video;
failing that is a fatal `error:`. After that, unreadable episode numbers and download and
filesystem failures are handled per video and file: report, count it, continue to the next.
Post-processing failure likewise must not abort the batch or discard a subtitle that already
downloaded successfully; it still makes the run exit nonzero.

## Logging and exit status

**Download writes only to stderr.** Stdout is reserved for command payloads; the line
`--version` prints is that invocation's payload.
Default runs show every outcome. Use `--quiet/-q` for cron: a run with only
skipped/missing files stays silent, with no header and no summary. Downloads, alignments
and failures remain visible in quiet mode.

| Verbosity | Output |
|---|---|
| `-q` / `--quiet` | The header, `downloaded`, `synced` and `failed` rows, and the summary |
| Default | The header, a row for every outcome, and the summary |
| `-v` / `--verbose` | Also Jimaku requests/statuses, ffsubsync logs, transfer cause chains, and alignment tracebacks |

Verbosity changes which lines appear, never what a row says: `-q` hides `skipped` and
`missing` rows, and `-v` adds log lines.

**A run is one header, one row per operation, and a summary.**

```
Tai-Ari Deshita (https://jimaku.cc/entry/12215) -> Season 01/
  downloaded  E01  [NanakoRaws] Tai-Ari Deshita. S01E01 (AT-X TV 1080p HEVC AAC).srt
  synced      E01  offset +1.204s, scale 1.000
  skipped     E02  [NanakoRaws] Tai-Ari Deshita. S01E02 (AT-X TV 1080p HEVC AAC).srt
  failed      E04  timed out: [NanakoRaws] Tai-Ari Deshita. S01E04 (AT-X TV 1080p HEVC AAC).srt
  missing     E13  no subtitles

1 downloaded, 1 synced, 1 skipped, 1 missing, 1 failed
```

The header is `<entry name> (<entry URL>) -> <directory name>/`, using the directory's resolved
name because the default `.` has none. A default run prints it as soon as the entry is fetched,
before the listing request. A quiet run prints it with the first row it shows. A listing that
fails after the header prints the header, then `error:`, and no summary.

A row is two spaces, the outcome padded to 10, a subject, and a detail. The subject is `E%02d`,
or the video's filename when it has no episode number. Rows are never wrapped or truncated, and
the local filename is never printed: `--rename` maps it from the video's name the same way on
every row.

| Outcome | Detail |
|---|---|
| `downloaded`, `skipped` | The remote filename as Jimaku lists it |
| `synced` | `offset +1.204s, scale 1.000`; either part is omitted when ffsubsync does not report it |
| `missing` | `no subtitles`, or `no subtitles match --release or --format` when the entry has supported subtitles for the episode that the lists exclude; the text is the same whichever flag was given |
| `failed` | The reason, then the remote filename: `HTTP 503: <remote>`, `alignment failed (<class>): <remote>` |

Outcomes are those five plain strings, in that order; rows and the summary use the same words.
The summary follows a blank line, lists the nonzero counts, includes outcomes that quiet hides,
and is printed only if the header was. Counts describe operations: a saved subtitle with failed
alignment counts as one `downloaded` and one `failed`.
Any failed operation exits nonzero; skipped/missing files alone exit zero.
For download, `error:` reports a fatal command error and a `failed` row a per-file failure.
Search uses `log_error` only when setup fails; a title with no matches opens the catalog silently.

**Failure text never repeats a network message.** A `requests` exception's message can hold the
request path and query, and `InvalidHeader` quotes a malformed API key, so `describe()` in
`output.py` prints `timed out`, `connection failed`, or the exception's class name instead.
A `JimakuError` prints `HTTP <status>`; the server's text stays on its `message` attribute and
is never printed or logged. Anything else prints `str()`. Every place that catches a transfer
error uses it, including search's two transfer errors. An alignment failure prints its
exception class, not its message, which names the renamed local file or no file at all.
Under `-v`, a transfer failure logs `cause_chain()`, the class names found by following
`__cause__` or `__context__`, and never a traceback, whose last line is the unsafe message.
Alignment failures keep their traceback: it holds local paths only. There is no key redaction
and no URL sanitizer, because nothing printed or logged can carry either.

Both flags are booleans and are global. `state.py` defines the `Quiet` and `Verbose` options
once; the root callback and every command declare them, and a new command needs only those two
parameters and `ctx.obj`. `ctx.obj` is a `State` holding the client, `quiet` and `verbose`. The
root callback builds it from its own flags and enters `diagnostics()`. A flag given after
the subcommand is folded in by its option callback, which for `--verbose` also calls
`show_diagnostics()`. Option callbacks only update a state that already exists: a context whose
parsing fails is never closed, so they must not open or build anything. No command calls a setup
function.

Combining quiet and verbose, in any positions, is a usage error (exit 2), rejected before file
discovery or API requests. The root command's API-key prerequisite still applies. Verbosity never
changes which files are processed.

**Diagnostics are one handler on the root logger, owned by the root context.** `diagnostics()`
in `output.py` adds it and removes it when the command ends. It is muted until
`show_diagnostics()`, which also lowers `jimaku_cli`, `ffsubsync` and `srt` to `DEBUG` and does
nothing when no command is running. Root stays at `WARNING`: urllib3 at `DEBUG` logs request
paths and queries. The handler passes only those three namespaces, because urllib3 also logs a
request URL at `WARNING`. The handler carries the level as well as the loggers, because a child
logger with its own level bypasses its parent's. On exit the three namespaces return to
`NOTSET`; a level set on them before the command is not restored, which is right for a CLI
entry point. Log lines use standard level/name prefixes and are escaped line by line, tracebacks
included. API debug calls log the endpoint and parameters/status; transfers log the destination
filename, never signed URLs, headers, or bodies. No timing or byte-count bookkeeping.

No module configures logging at import time. ffsubsync calls `logging.basicConfig` when
imported, which does nothing once root has a handler, so it is a plain lazy import with no
guard. That relies on the root callback having run first.

**Alignment shows a transient spinner, and only on an interactive terminal.** `sync_subtitle`
always runs ffsubsync under `contextlib.redirect_stderr`, so its own tqdm bar is never shown.
`Report.working("syncing", subject)` draws the row to come with a spinner where its detail
will be, `  syncing     E01  ⠋`, and erases it before the `synced` or `failed` row is printed.
There is no bar and no percentage, and ffsubsync's `progress_handler` is not used. The line is
drawn only in a default run on an interactive stderr: quiet, verbose, redirected output and
`TERM=dumb` show nothing during alignment, so logs and cron mail are byte-identical to having no
indicator. There is no start line. The subject can be a video's filename, so it is escaped
with `inline()` and held in a Rich `Text`, which is never read as markup or as a format
string. That `Text` is cropped to one row: a filename wider than the terminal neither wraps
nor squeezes out the spinner. Each argument in `working()` answers a trap measured in the
[output redesign](docs/2026-11-28-output-redesign-design.md) (§4.6), and each
has a test; do not drop one without reading it.

**jimaku-cli adds no color of its own.** The entry picker only dims each category and ID.
Rows, the summary and `error:` lines are plain
`print(..., file=sys.stderr)`. Color a library draws by itself is left alone: the transient
line and Typer's help keep Rich's defaults, and the fzf pickers keep fzf's. No `rich_utils`
style is overridden and no `--color` or `--no-color` is passed to fzf; a fixed palette ignores
the terminal's theme. Rich and fzf both honour `NO_COLOR`. Control characters in human lines and
log lines are escaped with `inline()`, because filenames and API labels are untrusted.

## User-facing text and documentation

**Naming conventions.** Use consistent names across CLI copy, `README.md`, `CLAUDE.md`, and
`docs/`:

- **Tool:** always `jimaku-cli` in prose, including at the start of a sentence. Never write
  `Jimaku` or bare `jimaku` to refer to the CLI tool.
- **Website and service:** always `Jimaku` or `jimaku.cc` in prose, never lowercase `jimaku`.
- **Commands and executables:** code-format `` `jimaku` ``, `` `search` ``, `` `download` ``,
  `` `jimaku search` ``, `` `jimaku download` ``, and `` `ffmpeg` ``.
- **Third-party projects:** `uv`, `pipx`, `FFmpeg` (prose), `fzf`, `GuessIt`, `Anitopy`,
  `ffsubsync`, `fzf-bin`, `Typer`, `Rich`, and `Requests`.

**Prose style.** Write plain, direct technical prose. Avoid promotional clichés, vague hedging,
negative parallelisms, and filler. Do not use em dashes (`—`) in prose; use colons, semicolons,
commas, or parentheses instead. Hard-wrap Markdown prose in `README.md` at roughly 80 to 85
columns. Preserve intentional human-authored copy rather than normalizing it for style alone:
`pyproject.toml`'s `description`, `cli.py`'s missing-API-key message, `state.py`'s `--quiet`
help, and `download.py`'s shared `could not retrieve files for entry` error were reviewed and
intentionally kept as written.

**CLI `--help` text.** End command, argument, and option help descriptions with a trailing period,
and use sentence case for Rich help panel titles (`"Global options"`). Do not put raw Markdown
syntax (such as backticks) in terminal help strings; write `'re:'`, not `` `re:` ``. Avoid wording
that triggers 80-column Rich/Typer word truncation (for example, long hyphenated adverbs or long
quoted examples in option help). The positional `directory` argument help includes the action
(`"Directory of video files to subtitle."`) and matches identically in `search` and `download`.
All shared options (`--rename`, `--release-tag`, `--sync`, `--ffsubsync-args`, `--overwrite`,
`--all`) must keep identical wording and order across `download.py`, `search.py`, and `README.md`.

**`README.md` conventions.** Organize the README from first run to reference (progressive
disclosure): `Installation` (`uv` and `pipx` in separate code blocks linked to their official
sites, with no PyPI link), `Quick start` (API key persistence in `~/.bashrc`/`~/.zshrc` and fish
`set -Ux`, current-directory and explicit-path `search` examples, and cron reuse linking to
`Scripts and cron`), `Usage` (`Interactive search`, `Downloading and matching`, `Options`,
`Renaming`, `Syncing`, `Output`), `Search environment variables`, `Scripts and cron`,
`Windows (PowerShell)` (all Windows instructions, linked from `Installation`), `Development`,
`Acknowledgements` (direct open-source dependencies only), and `License`.

- Omit `.` in `jimaku search` examples targeting the current directory; keep explicit directory
  paths in `jimaku download` examples, since `download` is normally run with the path emitted by
  `search`. Use long flags in `Quick start` and introductory examples, and demonstrate bundled
  short flags (`-rsd`) once in `Interactive search`.
- Use realistic example values (`Netflix`, `NanakoRaws`, a `search`-generated regex such as
  `'re:^Show\.S01E\d+\.[^.]+$'`, `Show - 01.netflix.ja.srt`, and `--reference-stream s:1`), not
  placeholders such as `GroupA`/`GroupB` or `0:s:1`.
- Show a realistic crontab in `Scripts and cron` (setting `JIMAKU_API_KEY` and `PATH` at the top,
  with a pasted `jimaku download ... -q` command) rather than a shell-script redirect pipeline or
  fish-specific warning.
- Keep internal details and obsolete disclaimers out of `README.md`: no `User-Agent` header note,
  no `DEFAULT_*` contributor note, no Typer implementation mentions, no `anime-relations` cache
  path/revalidation details, no fzf keybinding table (the picker footer displays its own keys),
  and no leftover "configuration files are not read" text.

## Current state

`search` implements the wizard above, including the full catalog, release selection with Esc
back and Ctrl-X finish, and opt-in download execution.

`--sync` runs ffsubsync over the subtitle that just downloaded, replacing it in place. The
transient line says that a sync is running, not how far along it is: there is no percentage and
no progress callback.

jimaku-cli adds one ffsubsync option, `--skip-sync-on-low-quality`, and chooses no ffsubsync option
value. The gate's limits are ffsubsync's defaults: a score below 0, an offset over 30 s, or a
framerate scale more than 0.1 from 1. The flag has no off form, so `--ffsubsync-args` cannot
remove the gate. jimaku-cli passes no limit, so the limit options given there apply:
`--quality-max-offset-seconds` and `--max-framerate-deviation` change the limits, and
`--min-score` can only raise the score limit, because a negative score fails with or without
the gate. A rejected sync is ffsubsync returning
`sync_was_successful` false, the path a negative score already took: `AlignError`, the download
kept, a `failed` row, and under `-v` ffsubsync's own warning with the reason. jimaku-cli runs no
quality check of its own afterwards and has no score to check: `run()` returns only success, offset
and scale.

A wrong result inside ffsubsync's limits is still reported `synced`. A signs-only track taken
as the reference produces one (Super Cub E01: scale 1.042, +12.3 s, a positive score). That is
answered per series, with `--ffsubsync-args '--reference-stream s:1'` or
`'--max-framerate-deviation 0.01'`, and not with a jimaku-cli default: jimaku-cli neither chooses
the reference track nor tightens a limit.

`--ffsubsync-args` has no handling
around it: an option ffsubsync's parser rejects prints usage and ends the batch with exit 2.
`download --sync` exits 1 before fetching the entry when `ffmpeg` is not on `PATH`, unless the
string contains `--ffmpeg-path`; the path given there is not checked. Print-only search needs no
FFmpeg.
There is no `--dry-run`, no manual episode-number offset (absolute-vs-per-season numbering comes only from
anime-relations), no format conversion, and no structured output. Authentication and search
preferences are environment-only.

## Development

Use [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) for all
commit messages: `<type>[optional scope][!]: <description>`. Use `feat` for features and
`fix` for bug fixes; mark breaking changes with `!` or a `BREAKING CHANGE:` footer.

Use `uv run` for development and verification rather than separate package builds; do not create
`dist/` for routine checks:

```sh
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
```

Basedpyright checks types, not formatting. Report errors and warnings separately and compare
diagnostics against the baseline rather than changing unrelated code to silence them.

Use `src/jimaku_cli/download.py` as the style reference: commands before helpers, multiline
`Annotated` options, and useful explicit types. Use the shared fzf helper for
entry/release selection rather than a UI framework. Send custom diagnostics through `log_error`.
Prioritize simple, readable code over exhaustive filename edge-case handling. Test fzf with a real
PTY, including Japanese filtering, catalog navigation, multi-selection order, escaped-label
collisions, large selections exceeding pipe capacity, cancellation, Esc back and Ctrl-X
finish, and redirected-stdout payload isolation. Test the transient sync line with a real PTY and a
real pipe too: a test runner's captured stderr is never a terminal, so it cannot show a frame that
leaked. Keep PTY waits bounded and clean up child processes on failure. Distinguish
fixture-based API tests from live metadata checks.

Manage dependencies with `uv add`/`uv remove`, keep `uv.lock` synchronized, and check it with
`uv lock --check`. Retain `fzf-bin` for its executable and `ffsubsync` for lazy-loaded alignment,
even though neither has an ordinary top-level import. `rich` is declared because
`output.py` imports it for the transient sync line; Typer and ffsubsync already install it. Fuzzy selection comes from fzf;
search preferences use Typer's native `envvar` support and command quoting uses standard-library
`shlex`, so neither a separate Python fuzzy matcher, a config-directory dependency, nor a TOML library is needed.

## Releasing

Releases go to [PyPI](https://pypi.org/project/jimaku-cli/) as `jimaku-cli`. For the first
release, `pyproject.toml` already declares `0.1.0`. Confirm the
[pending Trusted Publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
is configured on PyPI and skip straight to tagging `v0.1.0`.

For subsequent releases, bump the version on `main` first.

```sh
uv version --bump patch   # or minor, major; rewrites pyproject.toml and uv.lock
git commit -m "chore: release $(uv version --short)" -- pyproject.toml uv.lock && git push
```

For every release, wait for CI to pass on the exact commit on `main` before tagging it.
Pushing the tag starts publication immediately.

```sh
git tag -a "v$(uv version --short)" -m "v$(uv version --short)"
git push origin "v$(uv version --short)"
```

Once the PyPI upload succeeds, create the GitHub release for the `Changelog` project URL.

```sh
gh release create "v$(uv version --short)" --verify-tag --generate-notes
```

`.github/workflows/release.yml` is uv's own
[publishing workflow](https://docs.astral.sh/uv/guides/integration/github/#publishing-to-pypi);
keep it in step with that guide rather than redesigning it. Pushing a version tag runs it: it
builds the sdist and wheel with `uv build`, runs `jimaku --version` from each, generates
PEP 740 attestations with `astral-sh/attest-action`, and uploads with `uv publish`. Only tags
shaped like `v0.1.0`, `v0.1.0rc1`, `v0.1.0a1` or `v0.1.0b1` start it. Nothing compares the tag
with the version: the upload is whatever `pyproject.toml` says at the tagged commit. A PyPI
version can be yanked but never uploaded again, so a bad release is fixed with a new version.

Authentication is PyPI Trusted Publishing: PyPI accepts the workflow's OIDC token for owner
`jtkehler`, repository `jimaku-cli`, workflow `release.yml` and environment `pypi`. There is no
API token and no repository secret. Renaming the workflow file or the environment breaks
publishing until the trusted publisher on PyPI is changed to match. The upload happens in its
own job, so the build never runs with `id-token: write`.

There is no `CHANGELOG` file. The README is the PyPI project page, where
relative links do not resolve: link to files in the repository with absolute
`https://github.com/jtkehler/jimaku-cli/blob/main/...` URLs. `LICENSE` reaches the sdist and the
wheel through `license-files`. Tests and `docs/` are in neither.

## Non-goals

Continuous library monitoring, a directory-to-entry database, per-directory state files,
related-entry or sequel discovery, a website-style bulk file browser, and a built-in scheduler.
Emitting or documenting a cron line is in scope; writing to the user's crontab is not.

Prefer the simplest implementation that satisfies the behavior above. When a design starts growing
knobs, trim the scope rather than generalize.
