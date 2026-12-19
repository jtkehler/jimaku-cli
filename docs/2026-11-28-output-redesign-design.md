# Download output redesign

**Status:** design approved by Jack on 2026-11-28, then revised twice that day at his
direction: §4.6 (a transient progress line replaces "no progress display"), and the
corrections from a two-model review ([§9](#panel-review)). Neither revision has had his
read of the final text. Implemented on 2026-11-28 as written. Revised a third time on
2026-11-29 at his direction and implemented that day: the transient line is the row's
subject and a spinner, with no progress bar (§4.6). Text that the third revision replaced
is described in §4.6 and §6; the measurements behind it stay in §9.
**Date:** 2026-11-28. **Base:** `df10c0f` (Python 3.14, Typer 0.29.2, Rich 15.0.0,
ffsubsync 0.5.1, tqdm 4.70.0, requests 2.34.2, urllib3 2.8.0).
**Scope:** what `jimaku download` prints and how diagnostics are logged, including the
in-process `download()` call from `search --download`. Search's wizard and its stdout payload
are unchanged, with two exceptions that follow from shared code: its `error:` lines lose
their color with everyone else's (§4.5), and its two transfer-error messages take the safe
wording of §4.4.

This supersedes the September 10 output design and the 2026-11-14 WIP draft. It would replace
the "Logging and exit status" section of `CLAUDE.md` (see
[Contract changes](#7-contract-changes)). The September 10 design has since been deleted; it
is in git history at `f8b076c` as `docs/superpowers/specs/2026-09-10-output-verbosity-design.md`.

Three choices were put to Jack and are settled: rows show the remote filename (§4.1), no
color is added to the rows for now (§4.5), and a sync shows a transient Rich line only in an
interactive terminal (§4.6). The alternatives stay in the document as a record.

Bracketed numbers cite [Sources](#sources). Every external guide cited here, including
clig.dev and the gh Primer, is a reference that informed a choice. None is a rule the design
has to follow, and where the design departs from one the reason is given. "Measured" means
a probe run in this repository's virtualenv on 2026-11-28; the probes are listed in
[§9](#9-evidence).

---

## 1. Summary

- One header line per run names the entry and the directory. Each row is then
  `outcome  episode  remote filename`. The renamed local filename is no longer printed.
- Rows and the summary share five past-tense words: `downloaded`, `synced`, `skipped`,
  `missing`, `failed`. `-q` hides `skipped` and `missing` rows. `-v` adds log lines and
  changes no row.
- A network failure is reported in plain words, by its HTTP status or by its exception
  class, never by its message or the server's text. That closes known issue 7 and removes
  the need for key redaction.
- Logging is one handler on the root logger, filtered to jimaku-cli's three namespaces and
  muted unless `-v`. The three-logger swap and restore, the key redaction and the ffsubsync
  import guard are deleted. Log lines keep their control-character escaping.
- No color is added to rows or the summary, as a compromise for less code. Color that a
  library draws by itself, such as Rich's spinner, is left alone.
- ffsubsync's own progress bar is always captured. In an interactive terminal a transient
  Rich line shows the row's subject and a spinner instead, and is erased before the
  `synced` or `failed` row is printed. Logs, pipes, `-q` and `-v` never see it.
- `output.py` shrinks from 170 lines to 140, measured on a runnable assembly of the
  sketches as they stood on 2026-11-28 (§9); it is 146 as implemented. That figure
  includes three things the module does not do today: the transient line, `describe()`
  and `cause_chain()`. `postprocess.py` loses both of its ffsubsync adapters.

## 2. Problem

Today's line is `[tag] remote-name -> local-name message`. With `--rename` on a media-server
library it is about 200 characters and wraps to two or three terminal rows, so the tag column
stops lining up:

```
[download] [NanakoRaws] Tai-Ari Deshita. S01E01 (AT-X TV 1080p HEVC AAC).srt → Young Ladies Dont Play Fighting Games (2026) - S01E01 - 001 - Im Done With Fighting Games [CR][WEBDL-1080p][AAC 2.0][JA][x264 8bit]-VARYG.nanakoraws.ja.srt downloaded
```

Two thirds of that line is the local filename, which tells the reader nothing new. Without
`--rename` it equals the remote name. With `--rename` it is the video's stem plus
`.<release>.ja.<ext>`, the same shape on every row.

The code behind the line has also collected machinery a single-shot CLI does not need:

| Machinery | Where | Why it exists |
|---|---|---|
| Swap and restore handlers, level and `propagate` on three loggers | `output.diagnostic_session` | Keep root logging untouched |
| API-key redaction after formatting | `output._DiagnosticFormatter` | Scrub the key from tracebacks |
| Temporary root `NullHandler` during import | `postprocess._load_ffsubsync` | ffsubsync calls `logging.basicConfig` at import, 11 times across 10 modules |
| Rebinding of `ffsubsync.speech_transformers.tqdm` | `postprocess._silence_native_progress` | Hide the bar outside a terminal |
| Color table, `NO_COLOR`/`TERM` checks, `dim` | `output.write_stderr`, `Reporter.record` | `typer.echo` strips color only on a non-TTY [9] |
| A second line format with quiet-dependent detail | `Reporter.step`, `Reporter.aligned` | Alignment is not an outcome today |

## 3. What it looks like

Default, in a terminal or a log:

```
$ jimaku download '/mnt/media/…/Season 01' --id 12215 --release NanakoRaws --rename
Tai-Ari Deshita (https://jimaku.cc/entry/12215) -> Season 01/
  downloaded  E01  [NanakoRaws] Tai-Ari Deshita. S01E01 (AT-X TV 1080p HEVC AAC).srt
  downloaded  E02  [NanakoRaws] Tai-Ari Deshita. S01E02 (AT-X TV 1080p HEVC AAC).srt
  skipped     E03  [NanakoRaws] Tai-Ari Deshita. S01E03 (AT-X TV 1080p HEVC AAC).srt
  missing     E13  no subtitles
2 downloaded, 1 skipped, 1 missing
```

The same directory from cron with `-q`, in a week when one episode arrived. A week when
nothing arrived prints nothing at all:

```
Tai-Ari Deshita (https://jimaku.cc/entry/12215) -> Season 01/
  downloaded  E07  [NanakoRaws] Tai-Ari Deshita. S01E07 (AT-X TV 1080p HEVC AAC).srt
1 downloaded, 6 skipped, 6 missing
```

With `--sync`, alignment is its own row directly under the download it belongs to:

```
  downloaded  E01  [NanakoRaws] Tai-Ari Deshita. S01E01 (AT-X TV 1080p HEVC AAC).srt
  synced      E01  offset +1.204s, scale 1.000
```

While ffsubsync runs, an interactive terminal shows a transient line where the `synced`
row will go. It is erased when alignment ends, so scrollback, logs and cron mail only ever
hold the two rows above (§4.6):

```
  downloaded  E01  [NanakoRaws] Tai-Ari Deshita. S01E01 (AT-X TV 1080p HEVC AAC).srt
  syncing     E01  ⠏
```

A failure puts the reason first and keeps the filename on the same row, so `grep failed`
returns everything needed:

```
  failed      E04  timed out: [NanakoRaws] Tai-Ari Deshita. S01E04 (AT-X TV 1080p HEVC AAC).srt
  failed      E05  HTTP 503: [NanakoRaws] Tai-Ari Deshita. S01E05 (AT-X TV 1080p HEVC AAC).srt
  failed      E06  alignment failed (AlignError): [NanakoRaws] Tai-Ari Deshita. S01E06 (AT-X TV 1080p HEVC AAC).srt
```

A video with no episode number (a movie, an OVA, `NCOP`) is identified by its own filename:

```
  downloaded  Kimi no Na wa (2016).mkv  [Group] Kimi no Na wa (BD 1080p).srt
```

A fatal error keeps today's shape: `error: could not retrieve files for entry 12215: HTTP 401`.
If the listing fails after a default run has printed its header, that line follows the
header and the run exits 1 with no summary.

## 4. Decisions

### 4.1 Row content: the remote filename and nothing else

**Decided.** A row is two spaces, the outcome padded to 10, a subject, and a detail.
The subject is `E%02d`, or the video's filename when it has no episode number. For
`downloaded` and `skipped` the detail is the remote filename exactly as Jimaku lists it.

**Why.**

- The typical row is about 85 columns instead of 200. The two columns the eye scans (outcome
  and episode) are fixed-width and come first, so a long tail no longer breaks alignment.
- It is the pattern Cargo uses: a status word in a fixed-width column, then one message.
  Cargo right-aligns the word in 12 columns and pads without truncating [1], and its
  contributor guide says to "Keep the normal output brief" [2]. Left- or right-aligning is
  one format spec. Left-aligned lowercase is used so the row and the summary share the
  identical string.
- It satisfies Heroku's rule that human output be "grep-parseable": a value that differs
  between rows stays on the row, and a header may only carry what is the same for every row [3].
  clig.dev asks for the same thing: "a user should be able to pipe output to `grep` and it
  should do what they expect" [13].
- Every row is one line that jimaku-cli never wraps or truncates. clig.dev calls for a `--plain`
  mode only when human formatting breaks "one piece of data per line" [13], and the gh Primer
  truncates in a terminal but lists "No truncation" for piped output [15]. With one record per
  line there is one format for the terminal and for cron mail, and no second mode to build.
- The remote filename is never ambiguous, and it is what you look for on Jimaku when a
  download looks wrong.

**What is given up.** The local filename in default output. `-v` logs the destination
filename when the transfer starts, as it does today.
With `--rename` the file written is not named like the file downloaded, and the row no
longer shows that. clig.dev's advice for this case is to tell the user, "particularly if
the result doesn't directly map to what the user requested" [13]. The design departs from
it because the mapping is fixed and the header names the directory.

**Not chosen: the release label** (the WIP's layout).

```
  downloaded  E01  NanakoRaws
```

This is the tidiest picture and fits in 30 columns. It has three costs the WIP did not count:

- `parse_release` often returns nothing. `CLAUDE.md` already records that Jimaku's dominant
  `(CR 1920x1080 x264 AAC)` naming "doesn't reliably resolve to a release group or streaming
  service". Those rows need a fallback, and the only honest one is the filename, so the
  listing mixes short and long rows.
- With `--all`, two files from one release in different formats print identical rows.
- `failed` rows need the filename on a continuation line, which is a second row shape and
  makes `grep failed` incomplete without `-A1`. Heroku's guide replaced a header-grouped
  listing because it broke grep in the same way [3].

### 4.2 Header

`<entry name> (https://jimaku.cc/entry/<id>) -> <directory name>/`, chosen by Jack.

- **It is one context line.** The gh Primer says headers "quickly set context for what the
  user is seeing and where they are" [14]. The line reads left to right as source, then
  destination: the entry and where to look at it, an arrow, and the directory the files land
  in. The trailing slash marks the last part as a directory. The arrow is ASCII.
- **It is not a sentence.** gh phrases its headers as sentences (`Showing 4 of 4 open pull
  requests in cli/cli`). That is gh's house style. What is common across tools is a short
  context line before per-item output, and its wording varies: `git status` prints `On
  branch …` and `docker pull` prints `latest: Pulling from library/ruby` (both quoted in
  clig.dev [13]), while Heroku uses a title, `=== myapp Releases` [3]. The compact form says
  the same thing in fewer words and does not claim an action, so it reads correctly above a
  run where every row is `skipped`.
- **Default runs print it early; quiet runs print it lazily.** Without `-q` it is printed as
  soon as `get_entry` returns, before the listing is fetched and before any download.
  clig.dev: "Responsive is more important than fast", and "If you're making a network
  request, print something before you do it so it doesn't hang and look broken" [13]. With
  `-q` it is printed just before the first row that is shown, so a quiet run with nothing to
  show still prints nothing. A default run that reaches the videos shows a row for each,
  so a header with nothing under it has one cause: the listing failed after `get_entry`
  succeeded. That run prints the header, then the fatal `error:` line, and exits 1 with no
  summary; under `-q` it prints the `error:` line alone. Printed early, the header also confirms the right
  entry before anything is written; the Primer says its `gh pr create` header "reassures the
  user that they're creating the correct pull request" [14].
- **The entry name** is the romaji `name` that `download` already fetches.
- **The entry URL** replaces `jimaku #12215`. It is clickable in a terminal and in a mail
  client, which is where you go next when a row says `missing`. The gh Primer's principle is
  "Bias towards terminal, but make it easy to get to the browser" [16]. The URL format was
  checked against the live site.
- **The directory** is the last component of its resolved path, so the default `.` prints
  the directory's real name. When that is as generic as `Season 01`, the entry
  name beside it carries the identity. The full path would wrap the header on most
  libraries, and cron mail already carries the command line in its subject when the crontab
  entry calls `jimaku` directly.
- **Rows are indented under it.** The Primer: use indentation "to create hierarchy and
  visual rhythm" [15]. The indent also makes `grep '^  '` select rows only.

A cron script that runs several series back to back gets one header for each series that
printed something. Today's output cannot tell them apart.

### 4.3 Vocabulary, counting and the summary

| Word | Meaning | Shown with `-q` | Exit status |
|---|---|---|---|
| `downloaded` | Subtitle installed atomically at its output path | yes | |
| `synced` | ffsubsync aligned it and the result replaced it atomically | yes | |
| `skipped` | Output path already exists and `--overwrite` is off | no | |
| `missing` | No subtitle for this video, or none matching `--release` | no | |
| `failed` | Episode parsing, download or alignment failed | yes | nonzero |

- **One row per operation.** A saved subtitle whose alignment fails is one `downloaded` row
  and one `failed` row, as today. `synced` becomes a counted outcome and replaces the
  uncounted `ffsubsync: complete` step line. The `ffsubsync: aligning…` start line is dropped.
- **The summary** is the nonzero counts in the order above, with no prefix:
  `12 downloaded, 12 synced, 1 missing`. It is printed only if the header was. It comes
  last, with `failed` last inside it, because clig.dev says to "Put the most important
  information at the end of the output" [13]. It includes hidden outcomes, so a quiet cron
  mail that reports one download also says `6 skipped, 6 missing`. That is the simplest
  rule to implement and the most informative. Whether to keep zero counts is a judgement
  call; the research found no verified convention either way.
- **`missing` says which kind.** `no subtitles` when the entry has none for the episode, and
  `no subtitles match --release` when it has some. The first is normal for an airing
  series. The second means the release list needs another look. Today the row says
  `no matching release` whenever `--release` is given, even when the entry has nothing for
  the episode. "Has some" means supported subtitle files, not ZIPs or stray uploads, so
  the test is `filter_release(candidates, [])`: the existing extension filter with no
  release patterns. It runs only when a `--release` run comes up empty. There is no count
  in the message.
- **Messages state what is wrong and stop.** Lowercase, no trailing period, no inline advice.
  This is the rustc and Cargo convention [5]. clig.dev goes further and wants the fix in the
  message: "Can't write to file.txt. You might need to make it writable by running 'chmod +w
  file.txt'" [13]. The sources disagree, and neither is binding. This design writes plain words
  where they cost nothing (§4.4 rewrites network errors, and the missing-key error already
  says which variable to set) and adds no hint where one would need per-error text. The entry
  URL in the header is the pointer for every `missing` row.
- **Words, not level labels.** clig.dev: "Don't treat `stderr` like a log file", and "Don't
  print log level labels (`ERR`, `WARN`, etc.) or extraneous contextual information, unless
  in verbose mode" [13]. Outcome words are states, and `LEVEL name:` prefixes appear only
  under `-v`. With no color, the state has to be written out anyway; the gh Primer does the
  same when its output is piped ("State is explicitly written, not implied from color") [15].
- **There is no empty state to design.** The gh Primer asks for a message when a command has
  nothing to show [14]. A default run always prints a row for every video, and a directory
  with no videos is already a fatal `error:`. The one silent case is `-q` with nothing new,
  which is the point of `-q`.
- **Verbosity changes less.** `-q` hides two kinds of row and `-v` adds log lines. Neither
  changes what a row says; today quiet also strips the offset and scale from alignment.
- **Cron.** `-q` must stay completely silent when nothing was downloaded or failed, and any
  failure must exit nonzero. Both are unchanged, and both are what `chronic -e` relies on:
  it treats any stderr output as a reason to mail [4]. A flag drives this, not TTY
  detection: clig.dev recommends "a `-q` option to suppress all non-essential output" for
  scripts [13].

### 4.4 Failure text: never print a network exception's message

`requests` puts the request path and query string in its exception messages. Measured with a
dummy signed URL:

```
ConnectionError  HTTPConnectionPool(host='127.0.0.1', port=9): Max retries exceeded with url: /files/sub.srt?X-Signature=SECRETSIG&expires=1 (Caused by …
ConnectTimeout   HTTPConnectionPool(host='10.255.255.1', port=80): Max retries exceeded with url: /files/sub.srt?X-Signature=SECRETSIG (Caused by …
```

Today that text is interpolated into `download failed: {e}` at every verbosity, which is
known issue 7. The diagnostic formatter does not help, because it replaces only the API key
and only on log lines. The key has a leak of its own: `requests.InvalidHeader` quotes a
malformed header value, so a key with a stray space or newline is printed by
`error: could not retrieve files …: {e}` (measured).

**Rule:** neither the message of a `requests.RequestException` nor text sent by the server
is ever printed. The two common cases get plain words, the rest get the class name, and
anything that is not a `RequestException` prints `str(e)`.

```python
def describe(exc: Exception) -> str:
    """A failure summary that cannot contain a URL or a header value."""
    if isinstance(exc, requests.Timeout):
        return "timed out"
    if isinstance(exc, requests.ConnectionError):
        return "connection failed"
    if isinstance(exc, requests.RequestException):
        return type(exc).__name__
    return str(exc)


def cause_chain(exc: BaseException | None) -> str:
    """The class names behind a failure; requests chains through __context__."""
    names: list[str] = []
    while exc is not None:
        names.append(type(exc).__name__)
        exc = exc.__cause__ or exc.__context__
    return " <- ".join(names)
```

`Timeout` is tested first because `ConnectTimeout` is both. The two phrases follow
clig.dev's "Catch errors and rewrite them for humans" [13] and cover nearly every real
failure. `connection failed` is deliberately broad: `SSLError` and `ProxyError` are
`ConnectionError` subclasses, and requests raises a plain `ConnectionError` when a
download stalls partway through its body (all measured or read from requests 2.34.2), so
"could not connect" would be wrong for them. The `-v` cause chain says which it was. The
class-name fallback (`InvalidHeader`, `ChunkedEncodingError`, `TooManyRedirects`) is
still readable to this tool's audience, and the rule needs no sanitizer. Known issue 7
records that exact-URL replacement and URL regexes both failed probes.

**`JimakuError` prints its status and nothing else.** Today its string is
`HTTP <status>: <text>`, where the text is the `error` field of the response body or the
HTTP reason phrase. Both come from the server or a proxy, and known issue 7 asks for
"status summaries" instead of "reason phrases, or response bodies". The change is one line
in `api.py`: the exception's string becomes `HTTP <status>`. The server's text stays on its
`message` attribute and is not printed or logged.

**The rule covers every place a transfer error is caught,** not only `download()`:

- `search.py` interpolates `{exc}` into `could not search entries: …` and `could not
  retrieve files for entry …`. Both call `describe()`. Measured today: `jimaku search` with
  a key that has a leading space prints the key.
- `parser.py` logs a traceback when it falls back to the cached anime relations. It logs
  the cause chain instead.

Under `-v`, a transfer failure logs the class names of its cause chain instead of a
traceback. Measured for a DNS failure: `ConnectionError <- MaxRetryError <-
NameResolutionError <- gaierror`. The walk follows `__cause__` or `__context__`, because
requests raises inside an `except` block without `from`; `__cause__` alone yields only
`ConnectionError` (measured). The traceback's frames are all inside requests and urllib3,
and its last line is the unsafe message. Alignment failures keep their traceback: they come
from ffsubsync, ffmpeg and parsers, the stack is useful, and they hold local paths only.
Tracebacks stay behind `-v` in every case; clig.dev lists "not printing scary-looking stack
traces" as part of feeling robust [13]. An uncaught programming error still prints its
traceback, which is the bug report.

**An alignment failure names its exception class and the remote file.** The row is
`alignment failed (<class>): <remote filename>`, for example `(AlignError)` when ffsubsync
ran and produced nothing, or `(PermissionError)` when the synced file could not replace
the original. The exception's
message is not printed. `AlignError`'s message holds the renamed local subtitle name and
the video name, which would bring back the 200-column line of §2, and other messages name
no file at all, so two failures on one episode under `--all` would print identical rows.
The message and traceback are in the `-v` log.

**What is given up.** The free-form message for network and alignment errors, and the
server's own error text (a row says `HTTP 404` without the server's explanation). In return the key
redaction and its tests go away, and no row or `error:` line can carry a URL or a header
value. §4.7 covers the log lines.

### 4.5 Color: none added for now

**Decided.** Print plain text with `print(..., file=sys.stderr)`. Typer's own docs
recommend `print()` or Rich over `typer.echo` [10].

**Why.** The outcome word sits in a fixed first column and the summary ends the run, so a
failure is findable without color. Dropping color removes the color table, `write_stderr`,
both environment checks, and the test for them.

**The rule is "add none", not "suppress all".** Jack's decision is that jimaku-cli does not
add color formatting of its own for now, and does not switch off what a library draws by
default. The transient sync line (§4.6) therefore keeps Rich's default spinner color.
Rich decides when to drop it. Measured with the §5 sketch: colors on an ordinary
terminal, downgraded to the 16-color set when the terminal does not advertise more, and no
color or style codes at all under `NO_COLOR=1`, where the line still animates. Nothing
colored can reach a log, because the line is never drawn outside an interactive terminal.

**If color is added later: color the outcome word through Rich.** Two references are
useful here. clig.dev: "Use color with intention", and disable it when the stream is not a TTY, when
`NO_COLOR` is set and non-empty, when `TERM` is `dumb`, or on `--no-color` [13]. The gh
Primer: "Only use color to enhance meaning, not to communicate meaning" [15]. The words
already carry the meaning, so color would be an addition, not a dependency.

Rich is already a hard dependency of Typer 0.29. A `Console(stderr=True)` honours
`NO_COLOR`, `TERM=dumb` and a non-TTY by itself [8], which `typer.echo` does not [9] (both
measured). The cost is about six lines plus four traps, each needing a keyword and a test:

| Trap (measured on Rich 15.0.0) | Effect if missed | Fix |
|---|---|---|
| Console markup | `[x]` in a filename is swallowed as a tag | Build a `Text`, never a markup string |
| Wrapping at 80 columns on a non-TTY | Newlines inserted mid-row in cron mail | `soft_wrap=True` |
| Automatic highlighting | Numbers and paths recolored | `highlight=False` |
| `NO_COLOR` keeps bold, dim and underline | Escape codes survive `NO_COLOR` | Use color-only styles |

The hand-rolled environment checks go either way. `inline()` is needed in both cases:
neither `typer.echo` nor Rich escapes OSC sequences or other control characters in
untrusted text [10].

### 4.6 Sync progress: a transient Rich line

**Decided (revised twice).** The first version of this section showed no progress at all. Jack
revised it on 2026-11-28 in favour of a transient indicator, after a Gemini review pointed
out that ffsubsync has a public progress callback. Every claim in that review was
re-measured here. Three were corrected and two traps were added; the table below has them.
That second version drew `syncing`, a spinner, a bar and a percentage fed by the callback,
and it was implemented. On 2026-11-29 Jack revised it again: no progress bar, and the line
is the row to come with a spinner where its detail will be. That drops the callback and
puts the subject on the line. The second version had rejected both, and §6 now records it
as the alternative.

The design has two parts:

1. `sync_subtitle` always runs ffsubsync inside `contextlib.redirect_stderr(io.StringIO())`.
   ffsubsync's own tqdm bar never reaches a terminal or a log.
2. `Report.working("syncing", subject)` draws one Rich `Progress` line with
   `transient=True`: the outcome column, the subject and a spinner. The line is drawn only
   in a default run on an interactive stderr. With `-q`, with `-v`, on a pipe or file, and
   under `TERM=dumb` it draws nothing.

On screen, for an episode and for a numberless video whose filename is wider than the
terminal (frames captured from the PTY tests, the second at 60 columns):

```
  syncing     E01  ⠋
  syncing     [erai-raws] Movie {BD}\x1b[m with a title w… ⠙
```

When alignment ends, by success or failure, Rich erases the line and the `synced` or
`failed` row is printed where it was. Ctrl-C erases the line too, and then the run ends
as any interrupted run does: no row, no summary, exit 130. `syncing` is not an outcome.
It is never counted, and it never appears in a log or cron mail. It stays out of
scrollback too, with one exception under Accepted limits.

**Why.**

- **No callback.** A spinner needs nothing from ffsubsync, so `sync_subtitle` has no
  progress parameter and calls `ffsubsync.run(args)` as the code before this design did.
  The public `progress_handler` [17] was measured for the second version (§9). It is the
  way back to a percentage if one is ever wanted.
- **The redirect is still needed.** ffsubsync draws its tqdm bar whether or not a handler
  is given. Measured on 2026-11-28 with a handler: the redirect captured 528 bytes of it,
  and stderr received none. Measured again on 2026-11-29 without one: a real sync on a PTY
  left no tqdm text on the terminal. tqdm picks its stream when the bar is created, so a
  standard-library redirect in the caller is enough.
- **The spinner turns while ffsubsync works.** Rich redraws from its own thread, on a
  console bound to the real stream before the redirect. Measured on a PTY with real
  ffsubsync and a synthetic 20-minute file: 12 frames in the 1.1 s the sync took.
- **Non-interactive output is byte-identical to having no indicator.** `Progress` takes
  `disable=`, so there is one code path. Measured on a pipe, on a pipe with
  `FORCE_COLOR=1`, on a PTY under `TERM=dumb`, and with the `live` flag off: stderr held
  the two rows and no carriage return or escape byte. Greppable logs and the cron contract
  are untouched.
- **The erase is clean.** `transient=True` makes the display "disappear on exit" [18].
  Measured on a PTY: the only control sequences are hide cursor, erase line, cursor up and
  show cursor, and the final screen holds exactly the `downloaded` and `synced` rows. The
  same holds when the sync raises halfway: the line goes and the `failed` row takes its
  place.
- **Diagnostic logs are unaffected by the redirect,** because the log handler keeps the
  stream it was created with. Measured: with `-v`, ffsubsync's `INFO` lines still reach
  stderr through the handler.
- **Rich is already installed,** as a hard dependency of both Typer and ffsubsync.
  `output.py` imports it directly, so `pyproject.toml` declares it (`rich>=15.0.0`, added
  by Jack; nothing new is installed). Importing `rich.progress` after Typer cost 13 ms.

**The line carries the subject.** The second version left it off, for two measured
reasons: a label wider than the terminal squeezed out the bar and the spinner, and a
filename would have passed through Rich's markup. Both are now handled in the label, which
is a `Text` in a `RenderableColumn`:

- A `Text` built directly is neither parsed as markup nor used as a format string.
  Measured: `[erai-raws]`, `{BD}` and `:smile:` came out as written. In a `TextColumn`,
  `[erai-raws]` vanished and `{BD}` raised `KeyError`.
- `no_wrap=True, overflow="ellipsis"` crops the label to one row and leaves the spinner
  its cell. Measured at 60 and 80 columns, and at 80 with a full-width Japanese filename:
  the label ended in `…` and the spinner stayed. A plain `Text` wrapped onto a second row,
  and a `TextColumn` lost the spinner altogether. Rich measures the width, so jimaku-cli does
  no width arithmetic. A cropped label has one space before the spinner where an uncropped
  one has two.
- `inline()` still applies. Rich's `Text` drops BEL but passes ESC through (measured), so
  an escape sequence in a filename would otherwise reach the terminal.

Cropping is confined to this line. Nothing cropped reaches scrollback, a log or cron mail,
and the `downloaded` row directly above names the file in full.

**Traps.** Each is one argument in the sketch in §5, measured on Rich 15.0.0 with
ffsubsync 0.5.1, and each has a test that fails without it:

| Trap | Effect if missed | Fix |
|---|---|---|
| `Console(stderr=True)` looks up `sys.stderr` on every write | Inside the redirect Rich sees a non-terminal and stops drawing, so the line freezes. (The review said the frames go into the buffer; they are not drawn at all.) | `Console(file=sys.stderr)`, created before the redirect |
| Rich treats a pipe as a terminal when `FORCE_COLOR` is set | 1.3 kB of animation frames in a log. `disable=not console.is_interactive`, as the review suggested, does not catch it | `force_terminal=sys.stderr.isatty()` |
| `Progress` left enabled on a non-TTY or under `TERM=dumb` | One stray blank line per sync | `disable=not (live and console.is_interactive)` |
| The live display redirects `sys.stdout` and `sys.stderr` through its console by default [18] | A stdout write during the display landed on stderr. stdout is `search`'s payload channel | `redirect_stdout=False, redirect_stderr=False` |
| A log line written while the line is live | A torn frame | No line under `-v`; without `-v` the handler is muted |
| Console markup in a label | `[erai-raws]` vanished from a label. (The review's example, `[Group]`, is unaffected: Rich tags start with a lowercase letter.) | A `Text` label in a `RenderableColumn` |
| `TextColumn` runs its text through `str.format` | `{BD}` in a filename raised `KeyError` | The same `Text` label |
| A label wider than the terminal | A `TextColumn` squeezes the spinner out and leaves a static line; a plain `Text` wraps onto extra rows | `no_wrap=True, overflow="ellipsis"` on the label |
| An escape sequence in a filename | Rich's `Text` passes ESC through to the terminal | `inline()` on the subject |

**Accepted limits.**

- The line says that a sync is running, not how far along it is. The second version's
  percentage covered audio decoding only, and it was unavailable when ffsubsync used an
  embedded subtitle stream as its reference. That gap was deferred on 2026-11-28. With no
  percentage it no longer exists.
- The synthetic files synced in 1.1 to 1.4 s from local disk, so there the line is barely
  seen. It earns its place on large files and network storage, which were not measured.
- **`--ffsubsync-args` is an escape hatch.** The string goes to ffsubsync's own argument
  parser as given, and this design adds no handling around it. `CLAUDE.md` already makes
  its contents the user's responsibility. What follows from that is accepted:
  - An option ffsubsync rejects makes its parser print usage and exit 2, which ends the
    batch with no summary. In a terminal the usage text lands on the live `syncing` line,
    and that line stays in scrollback (measured on a PTY).
  - `--version` prints to stdout and exits 0 after the first download (measured, and true
    of today's code).
  - Anything an option makes ffsubsync write to stdout is not captured (not measured).

**What is given up.** Against the first version of this section: about 20 lines in
`output.py`, a `live` flag on `Report`, a PTY test module, and a dependency on Rich's
`Progress` API. Against the second version: the percentage. Against the code this design
replaces it is still a reduction: no private tqdm rebinding, no hand-rolled TTY and `TERM`
checks, and one code path where there are two.

### 4.7 Logging: one muted, filtered root handler

```python
# output.py
LOGGED = ("jimaku_cli", "ffsubsync", "srt")
_handler: logging.Handler | None = None


class _Escaped(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        return "\n".join(inline(line) for line in super().format(record).splitlines())


@contextmanager
def diagnostics() -> Generator[None]:
    """Own the root handler for one command; muted until show_diagnostics()."""
    global _handler
    _handler = logging.StreamHandler()
    _handler.setFormatter(_Escaped("%(levelname)s %(name)s: %(message)s"))
    _handler.addFilter(lambda record: record.name.startswith(LOGGED))
    _handler.setLevel(logging.CRITICAL + 1)
    logging.getLogger().addHandler(_handler)
    try:
        yield
    finally:
        logging.getLogger().removeHandler(_handler)
        for name in LOGGED:
            logging.getLogger(name).setLevel(logging.NOTSET)
        _handler = None


def show_diagnostics() -> None:
    if _handler is not None:
        _handler.setLevel(logging.NOTSET)
        for name in LOGGED:
            logging.getLogger(name).setLevel(logging.DEBUG)
```

The root callback enters `diagnostics()` with `ctx.with_resource`, as it enters
`diagnostic_session` today, and calls `show_diagnostics()` when `-v` came before the
subcommand. The shared `Verbose` option callback in `state.py` calls it when `-v` comes
after. That keeps the rule `CLAUDE.md` already states: option callbacks only update
something that exists.

Why this shape:

- **A root handler turns ffsubsync's `basicConfig` calls into no-ops.** `basicConfig` "does
  nothing if the root logger already has handlers configured" [6]. Measured: with the handler
  installed first, importing and running ffsubsync leaves root's handlers and level
  unchanged. `_load_ffsubsync` becomes a plain lazy import.
- **Muting the handler is the off switch.** Nothing reaches stderr without `-v`, whatever
  level a library sets on its own loggers. With a handler present, Python's last-resort
  handler, which prints bare `WARNING` records when no handler exists, never fires [7].
- **Root stays at `WARNING`.** Only the three namespaces drop to `DEBUG`. Measured: urllib3
  at `DEBUG` logs `"GET /files/x.srt?X-Signature=… HTTP/1.1"`, so root must never be
  lowered. It does not log headers.
- **The handler passes only the three namespaces.** A level is not enough. Measured:
  when a response has a malformed header, urllib3 logs the full request URL at `WARNING`
  and the request still succeeds, so nothing reaches `describe()`. Today that record never
  prints, because the handlers sit on the three loggers and not on root. A root handler
  without the filter would print it under `-v`. The filter is one line and a prefix test,
  so a logger named `srtx` would pass too; that is accepted.
- **An explicit handler, not `basicConfig`.** Under pytest, root already has handlers, so
  the WIP's `basicConfig` would silently do nothing in every test, and `force=True` would
  remove pytest's capture handlers (both reproduced by the research run [6]). A handler
  created inside the invocation binds to the test runner's stderr and is removed when the
  root context closes. Tests keep asserting on real stderr, and nothing leaks between runs
  or into `search --download`.
- **No key redaction.** The key travels in a header that nothing logs, and §4.4 stops
  the one exception message that quotes it.
- **Log lines stay escaped.** `_Escaped` keeps the half of today's formatter that runs
  every line of a record, traceback included, through `inline()`. An earlier draft dropped
  the formatter and relied on `%r` in jimaku-cli's own log calls. That cannot cover ffsubsync,
  which logs file paths with `%s`, or a traceback's last line, and a remote filename is
  untrusted. The subclass is four lines and no log call has to change.

Under `-v`, a failed alignment shows both ffsubsync's own `ERROR` traceback and jimaku-cli's
`failed` row. The duplication is confined to diagnostics and is accepted.

## 5. Code shape

```python
# output.py, in full apart from §4.4, §4.7 and inline()
OUTCOMES = ("downloaded", "synced", "skipped", "missing", "failed")
SHOWN_WHEN_QUIET = ("downloaded", "synced", "failed")


@dataclass
class Report:
    header: str
    quiet: bool = False
    live: bool = False  # neither -q nor -v: a transient line is allowed
    counts: Counter[str] = field(default_factory=Counter)
    started: bool = False

    def start(self) -> None:
        if not self.started:
            self.started = True
            print(inline(self.header), file=sys.stderr)

    def row(self, outcome: str, subject: str, detail: str) -> None:
        self.counts[outcome] += 1
        if self.quiet and outcome not in SHOWN_WHEN_QUIET:
            return
        self.start()
        line = f"  {outcome:<10}  {inline(subject)}  {inline(detail)}"
        print(line.rstrip(), file=sys.stderr)

    def summary(self) -> None:
        if self.started:
            tally = (f"{self.counts[o]} {o}" for o in OUTCOMES if self.counts[o])
            print(", ".join(tally), file=sys.stderr)

    @contextmanager
    def working(self, verb: str, subject: str) -> Generator[None]:
        """Show a row with a spinner for its detail, on an interactive stderr only."""
        console = Console(file=sys.stderr, force_terminal=sys.stderr.isatty())
        label = Text(
            f"  {verb:<10}  {inline(subject)} ", no_wrap=True, overflow="ellipsis"
        )
        with Progress(
            RenderableColumn(label),
            SpinnerColumn(),
            console=console,
            transient=True,
            disable=not (self.live and console.is_interactive),
            redirect_stdout=False,
            redirect_stderr=False,
        ) as progress:
            _ = progress.add_task("")
            yield

    @property
    def exit_code(self) -> int:
        return int(self.counts["failed"] > 0)


def log_error(message: str) -> None:
    print(f"error: {inline(message)}", file=sys.stderr)
```

```python
# postprocess.py: sync_subtitle loses show_progress
def sync_subtitle(
    subtitle: Path,
    video: Path,
    *,
    ffsubsync_args: str = "",
) -> AlignmentResult:
    ...
    with contextlib.redirect_stderr(io.StringIO()):
        result = ffsubsync.run(args)
```

```python
# download.py: the row is printed after the `with` exits, so the line is already erased
try:
    with report.working("syncing", subject):
        result = postprocess.sync_subtitle(path, video, ffsubsync_args=ffsubsync_args)
except Exception as error:
    reason = f"alignment failed ({type(error).__name__})"
    report.row("failed", subject, f"{reason}: {file.name}")
else:
    report.row("synced", subject, alignment_detail(result))


def alignment_detail(result: AlignmentResult) -> str:
    parts: list[str] = []
    if result.offset_seconds is not None:
        parts.append(f"offset {result.offset_seconds:+.3f}s")
    if result.framerate_scale_factor is not None:
        parts.append(f"scale {result.framerate_scale_factor:.3f}")
    return ", ".join(parts)
```

ffsubsync can report neither value. The `synced` row then has no detail, and `row()`
strips the trailing spaces.

The `working()` and `sync_subtitle` sketches were run as written against real ffsubsync on
a PTY and on a pipe (§9). Every argument in `working()` answers a measured trap in §4.6.
The label's trailing space plus Rich's one-space column gap puts the spinner in the detail
column, so the line reads as the row it will become.

Deleted outright: the `_OUTCOMES` label and color table, `write_stderr`, `Reporter.step`,
`Reporter.aligned`, `Reporter.interactive`, `_DiagnosticFormatter`'s key redaction (its
line escaping stays as `_Escaped`), `set_log_level`, the
save and restore half of `diagnostic_session`, `_load_ffsubsync`'s guard, and
`_silence_native_progress`. `sync_subtitle` loses its `show_progress` flag and gains
nothing in its place. `inline()` stays as it is, because filenames and API labels are
untrusted.

`download()` builds the header after `get_entry` and calls `report.start()` there unless
`-q` is set, then fetches the listing. The header's directory is
`directory.resolve().name`, not `directory.name`: the default directory is `.`, and
`Path(".").name` is empty, which would print `-> /` (§9). It builds the report with
`live=not (state.quiet or state.verbose)`. It computes
`subject = f"E{episode:02d}" if episode is not None else video.name` once per video, and
calls `report.row(...)` in the places it calls `reporter.record(...)` today. A failed
download's detail is `f"{describe(e)}: {file.name}"`. Outside `download.py` the changes
are the two `describe()` calls in `search.py`, the cause-chain log line in `parser.py`,
and `JimakuError`'s string in `api.py` (§4.4). `state.py` and
the global `-q`/`-v` mechanics from `df10c0f` are unchanged apart from the function the
`Verbose` callback calls. clig.dev asks for exactly what that commit did: "make arguments,
flags and subcommands order-independent" [13]. The research run confirmed that shared `Annotated` options folding
into `ctx.obj` is native Typer and needs no command subclass [11].

## 6. Rejected alternatives

| Alternative | Why not |
|---|---|
| Keep `remote -> local` and shorten the tag | Already tried; the line still wraps (§2) |
| Truncate long filenames to the terminal width | Needs East Asian width handling, and cron mail would lose the tail that tells episodes apart. No verified evidence was found for a convention |
| Written paths on stdout | stdout is the `search` payload, and `search --download` runs `download()` in-process. Cargo and Heroku also put action status on stderr [2][3] |
| `--json` or `--plain` | No consumer; `CLAUDE.md` rules out structured output |
| `logging.basicConfig` in an option callback (WIP §5.7) | A no-op under pytest [6]. The flags are also global since `df10c0f`, so the root callback is the natural owner |
| Always print and let `chronic` hide successful runs [4] | Plain `chronic` would hide successful downloads, which must stay visible, and it adds a dependency on the cron host. `-q` stays |
| Sanitize URLs out of exception text | Known issue 7 records that both attempted sanitizers failed |
| Fix-it hints appended to every error line (WIP §5.5) | Needs hint text for each error. The references split: clig.dev for [13], rustc's guide against [5] |
| Symbols (`✓`, `✗`, `-`) in place of outcome words | The gh Primer uses them with color "to enhance meaning, not to communicate meaning" [15]. Without color the word has to be there anyway, and a word greps better |
| A different format when stderr is not a TTY | gh does this for stdout data meant for `cut` [15]. jimaku-cli's rows are status read by a person in both places, and one format is less code. The transient sync line is the one exception, and it leaves nothing behind |
| No progress display during `--sync` (the first version of §4.6) | The least code, but every alignment is a silent pause. Jack revised it |
| ffsubsync's own tqdm bar, erased with `TQDM_LEAVE=` | Needs an environment change before tqdm is first imported (measured: tqdm reads `TQDM_*` at import, and only the empty string yields `leave=False`). The bar draws at column 0 in tqdm's layout, counts seconds of audio as iterations, and is absent while probing |
| A bar and a percentage fed by ffsubsync's `progress_handler`, on a line with no subject (the second version of §4.6) | Implemented on 2026-11-28 and replaced the next day at Jack's direction. It costs an `on_progress` parameter and a forwarder in `sync_subtitle`, about seven lines. The percentage covers audio decoding only and is absent when ffsubsync syncs against an embedded subtitle stream |
| Forcing the transient line monochrome with `no_color=True` | An earlier draft did this for consistency with §4.5. Jack's rule is to add no color, not to suppress a library's own, and Rich already honours `NO_COLOR` [8] |

## 7. Contract changes

In `CLAUDE.md`, "Logging and exit status" and "Current state" would change as follows.
The literal strings change without a deprecation step: clig.dev's view is that "Changing
output for humans is usually OK" [13], and nothing parses this output.

- Outcomes are `downloaded`, `synced`, `skipped`, `missing`, `failed`. Rows and the summary
  use the same words, and `synced` is counted.
- A row is `outcome subject detail` under a one-line header, printed early in a default run
  and lazily under `-q`. The local filename is not printed. `[failed]` and `summary:` no longer exist as literal strings.
- A listing that fails after the header prints the header, then `error:`, and no summary.
- The `synced` row reads `offset +1.204s, scale 1.000`: comma-separated, with the scale at
  three decimals where today's line has six. A `missing` row reads `no subtitles` or
  `no subtitles match --release`.
- The summary omits zero counts and includes hidden outcomes once anything was shown.
- Alignment prints no start line. Quiet and default show the same `synced` row.
- jimaku-cli adds no color of its own; rows and the summary are plain text. Rich's default
  colors on the transient sync line are kept, and Rich honours `NO_COLOR`. The paragraph on
  hand-rolled `NO_COLOR` and `TERM=dumb` checks is removed.
- ffsubsync's own progress bar is never shown. A default run on an interactive terminal
  shows a transient `syncing` line drawn by Rich, the row's subject and a spinner, erased
  before the row is printed. Quiet, verbose, redirected output and `TERM=dumb` show
  nothing during alignment. The paragraph on the private tqdm adapter is removed. There
  is still no progress callback and no percentage.
- `rich` is declared in `pyproject.toml` (done), because `output.py` imports it directly.
- A network failure prints `timed out`, `connection failed` or its exception class, never
  its message. An HTTP error prints `HTTP <status>` without the server's text. The same
  wording applies to search's transfer errors. Verbose logs a
  cause-chain summary for transfer failures and a traceback only for alignment failures.
- An alignment failure prints `alignment failed (<class>): <remote filename>`.
- Diagnostics are one root handler owned by the root context, muted without `-v` and
  filtered to the three namespaces, with root left at `WARNING`. Log lines are escaped as
  today. There is no key redaction and no ffsubsync import guard.
- `--ffsubsync-args` stays unvalidated, and nothing is added around ffsubsync's own
  argument parser (§4.6).
- Unchanged: stderr only, `-q` silence when nothing was downloaded or failed, `-q` with `-v`
  as a usage error, exit status, one bad file never aborting the batch, and escaped control
  characters.

Known issue 7 is closed by this change. Known issue 6 (the key sent to off-origin downloads)
is separate and untouched.

Two things clig.dev raises are outside this design and are noted only so they are not lost:

- It says "Do not read secrets from environment variables" [13]. `JIMAKU_API_KEY` is
  environment-only by contract.
- It would add a fix to a rejected key (`HTTP 401`), such as "check `JIMAKU_API_KEY`". That
  is one special case in `describe()` if it is ever wanted.

## 8. Test plan

- One snapshot of full stderr for each scenario in §3, at default, `-q` and `-v`.
- In a default run the header is on stderr before the listing request is made.
- `-q` with only `skipped` and `missing`: stderr is empty and the exit status is 0.
- A dummy signed URL inside a mocked `ConnectionError` and `ConnectTimeout` never appears in
  stderr at any verbosity.
- A malformed API key that raises `InvalidHeader` never appears in stderr, from `download`
  or from `search`.
- A `JimakuError` whose server text holds a URL prints `HTTP <status>` and no URL.
- Under `-v`, a `WARNING` from `urllib3` that holds a URL does not reach stderr.
- Control characters in the entry name, a video name and a remote name are escaped, in
  rows and in `-v` log lines that ffsubsync writes.
- A listing failure after the header: stderr is the header and one `error:` line, exit 1.
- An alignment failure row holds the remote filename and no local filename.
- With `--sync`, nothing ffsubsync or tqdm writes reaches stderr without `-v`.
- With `--sync` on a pipe, with `-q`, with `-v`, on a PTY under `TERM=dumb`, and on a pipe
  with `FORCE_COLOR=1`: stderr holds no carriage return and no escape byte.
- With `--sync` in a default run on a PTY: every frame is `syncing`, the subject and a
  spinner, the spinner is redrawn while ffsubsync is still running, and replaying stderr
  leaves only the rows on screen with the cursor shown. The same when alignment raises,
  with a `failed` row in place of `synced`.
- A numberless video whose filename holds brackets, braces and an escape sequence and is
  wider than the terminal: every frame is one cropped row that ends in a spinner, with
  the filename's text as written and the escape sequence escaped. The rows are not cropped.
- `search --download > out.sh` with `--sync` on a PTY: `out.sh` still holds only the command.
- After any run, including one that ends in a usage error, root has no jimaku-cli handler and
  the three namespaces are back at `NOTSET`.
- `search --download > out.sh`: `out.sh` holds only the command.

## 9. Evidence

### Measured in this repository

| Question | Result |
|---|---|
| Does `str()` of a requests connection or timeout error contain the query string? | Yes, for `ConnectionError` and `ConnectTimeout` (path and query, not host-qualified) |
| Can the API key reach an exception message? | Yes: `InvalidHeader` quotes a header value with a leading space or a newline |
| Does urllib3 debug logging expose URLs or headers? | The URL path and query, yes; headers, no |
| Does a pre-existing root handler neutralize ffsubsync's import-time `basicConfig`? | Yes: root handlers and level unchanged, no ffsubsync logger given a handler or level |
| Does a caller-side `redirect_stderr` capture ffsubsync's tqdm bar? | Yes: a real sync wrote 0 bytes to stderr; with `-v`, `INFO` logs still arrived |
| Does the tqdm bar erase itself? | No: default `leave=True`. Only an empty `TQDM_LEAVE` set before import changes it |
| Does `typer.echo` honour `NO_COLOR` or `TERM=dumb`? | No, on a TTY it still colors. It strips color only on a non-TTY |
| Does Rich's stderr console honour them? | Yes for `NO_COLOR`, `TERM=dumb` and non-TTY; `FORCE_COLOR` forces color on a non-TTY |
| Does Rich alter untrusted text by default? | Yes: `[x]` was dropped as markup, and a long row was wrapped at 80 columns on a non-TTY |
| What does a network failure's cause chain look like? | `ConnectionError <- MaxRetryError <- NameResolutionError <- gaierror` |
| Is ffsubsync's `progress_handler` public, and does it fire? | Yes: documented [17]. 15 calls on a 24-minute file, the last at 0.99998 |
| Does ffsubsync still draw its tqdm bar when a handler is given? | Yes: the redirect captured 528 bytes; stderr received none |
| Does a transient Rich line erase cleanly? | Yes on a PTY: hide cursor, erase line, cursor up, show cursor. The final screen held only the two rows, also when the sync raised halfway |
| Does the line reach non-interactive output? | Not with `disable`: a pipe, `TERM=dumb` and the `live` flag off were byte-identical to no indicator. Without `disable`, one blank line |
| Does `FORCE_COLOR` defeat Rich's terminal check? | Yes: 1.3 kB of frames on a pipe, unless `force_terminal=sys.stderr.isatty()` |
| Does Rich's live display touch stdout? | By default yes: a stdout write during the display landed on stderr. Not with `redirect_stdout=False` |
| What does `Console(stderr=True)` do inside `redirect_stderr`? | It stops drawing: 1.3 kB reached the terminal against 4.6 kB without the redirect, and nothing went to the buffer |
| When is the transient line colored? | Rich's defaults on a PTY (358 color codes in one sync); 16-color codes without `COLORTERM` under `TERM=xterm`; none under `NO_COLOR=1`, still animated; nothing at all on a pipe, with or without `FORCE_COLOR=1` |
| What happens to a label too wide for the terminal? | In a `TextColumn`, Rich truncates it and squeezes out the bar and spinner, leaving a static line. A plain `Text` in a `RenderableColumn` wraps onto a second row. With `no_wrap=True, overflow="ellipsis"` it is cropped to one row and the spinner stays (2026-11-29, at 60 and 80 columns) |
| Does a `Text` label alter a filename? | Not its brackets, braces or `:emoji:` codes. It drops BEL and passes ESC through, so `inline()` is still needed (2026-11-29) |
| Does the spinner turn during a real sync without a handler? | Yes (2026-11-29, PTY, real ffsubsync, synthetic 20-minute file): 12 frames in 1.1 s, no tqdm text on the terminal, and a final screen of the two rows. The same run on a pipe wrote no carriage return or escape byte |
| How long is the new `output.py`? | 140 lines (115 non-blank) against 170 (144) today, assembled from the sketches in §4.4, §4.7 and §5 with their imports and formatted by ruff; it passes ruff and basedpyright. It was 122 before the review added the filter, `_Escaped` and `cause_chain()`. As implemented with the spinner line of 2026-11-29, comments included, the module is 146 lines. Earlier drafts of this document said "roughly 80". That was an estimate, and it was wrong |
| Does a `WARNING` from another library reach an unfiltered root handler under `-v`? | Yes: urllib3's `Failed to parse headers (url=…)` printed the full URL and query on a response that returned 200. Today it prints nothing. With the filter it prints nothing, and ffsubsync and srt records still arrive |
| Does `_Escaped` escape a filename that ffsubsync logs with `%s`? | Yes: an ESC and a BEL in a logged path came out as `\x1b` and `\x07` |
| Which requests errors are `ConnectionError`s? | `SSLError`, `ProxyError` and `ConnectTimeout`. A body read timeout is re-raised as a plain `ConnectionError` (read from `models.py`). `ReadTimeout`, `InvalidHeader`, `ChunkedEncodingError` and `TooManyRedirects` are not |
| Does requests set `__cause__`? | No: a `__cause__` walk printed `ConnectionError` alone; following `__context__` as well printed the four-name chain |
| Does `search` print a malformed key today? | Yes: `error: could not search entries: Invalid leading whitespace … in header value: ' DUMMY_KEY_123'` |
| Which filenames have no episode number? | `Show - OVA.mkv`, `Show - NCOP.mkv` and a movie name. `Show - SP01.mkv` parses as episode 1 and `Show - 03.5.mkv` as episode 3 (known issue 1) |
| What does a rejected `--ffsubsync-args` option do? | ffsubsync's parser prints usage and exits 2. On a PTY the usage text was appended to the live `syncing` line, which stayed on screen. `--version` printed to stdout and the run exited 0 after one of two downloads |
| What is `Path(".").name`? | Empty, and `Path("..").name` is `..`. The resolved path's name is the directory's real name in both cases |
| How long does a sync take? | 1.4 s for a synthetic 24-minute file on local disk: 0.25 s to the first callback, 0.85 s decoding, 0.27 s aligning. Real files and network storage were not measured |

### Research run

A multi-agent run fetched 21 sources, extracted 103 claims, and put the top 25 to a
three-vote adversarial check: 23 were confirmed and 2 refuted. Its coverage was uneven, and
the gaps matter for how much weight this document can put on precedent:

- Only Cargo and Heroku produced verified layout evidence. Nothing about the output of uv,
  pip, rsync, yt-dlp, rclone, restic or borg survived verification.
- Nothing about East Asian width or filename truncation was verified.
- The style sources are single-project house styles, not standards.
- The run concluded that the private tqdm swap "is necessary". The end-to-end measurement
  above shows a caller-side redirect is sufficient.
- Neither the run nor the first pass of this document found ffsubsync's `progress_handler`.
  A Gemini review Jack commissioned did. Its claims were re-measured rather than adopted:
  the callback, the transient erase, and the stray newline without `disable` were
  confirmed. Three were corrected (what `Console(stderr=True)`
  does inside the redirect, gating on `is_interactive` alone, and its markup example), and
  two traps it did not mention were found (the stdout redirect and the label squeeze).
  §4.6 has the details.

### Panel review

GPT-6.2 Astra and Gemini 4 Neon each read this document and the code cold, as a critique
and as an adversarial pass. Every finding was checked against the code or reproduced
before it was accepted. Jack chose what to act on, with the instruction to prefer clean,
minimal code over hardening in this first pass.

| Finding | Raised by | Outcome |
|---|---|---|
| An unfiltered root handler prints urllib3's `WARNING` with the request URL under `-v` | both | Fixed: one filter line (§4.7) |
| Dropping the formatter drops escaping on log lines | both | Fixed: `_Escaped` (§4.7) |
| `search.py` and the relations cache bypass the safe-error rule | both | Fixed (§4.4) |
| `JimakuError` prints server text | both | Fixed: `HTTP <status>` only (§4.4) |
| Alignment `failed` rows lack the remote filename, and `AlignError` brings back the local one | both; the `AlignError` half is Gemini's | Fixed (§4.4, §5) |
| A listing failure leaves a header with no rows | both | Specified (§4.2) |
| `SSLError` and a stalled body print `could not connect` | both; the stalled body is GPT's | Reworded to `connection failed` (§4.4) |
| The `missing` count is undefined; `SP01` and `03.5` are not numberless; today's wording misquoted | both; the misquote is Gemini's | Corrected (§3, §4.3) |
| `alignment_detail()` undefined; the cause chain needs `__context__` | Gemini | Specified (§4.4, §5) |
| Ctrl-C prints no `failed` row | GPT | Corrected (§4.6) |
| No percentage when the video has an embedded subtitle stream | GPT | Deferred by Jack, then moot: the line has had no percentage since 2026-11-29 (§4.6) |
| A rejected `--ffsubsync-args` option ends the batch and can leave `syncing` on screen | both | Accepted: the option is an escape hatch (§4.6) |
| `diagnostics()` assumes it owns logging in a fresh process and that the root callback ran before ffsubsync was imported; the test that pins restoring a preconfigured logger goes | both | Not changed. True of the CLI entry point |
| `inline()` passes Unicode line separators and bidirectional controls | GPT | Not changed. Today's behaviour, outside this design |
| Two videos of one episode print identical rows | GPT | Not changed |

### Status of the WIP draft's claims

| WIP claim | Status |
|---|---|
| A root-callback `-v` must precede the subcommand, so each command declares it | Stale: `df10c0f` made both flags global in either position |
| One `basicConfig` in the `-v` option callback; tests use `caplog` | Works in a real process, silently does nothing under pytest [6]. Replaced by §4.7 |
| The callback must check `ctx.resilient_parsing` | Rationale refuted 0-3. Unneeded, since callbacks only update existing state |
| Configuring root first makes ffsubsync's `basicConfig` calls no-ops | Confirmed [6], measured |
| The key travels only in a header, so the redaction formatter can go | Confirmed with one exception, `InvalidHeader`, which §4.4 covers |
| Open question 1: `{e}` may include a signed URL | Confirmed, measured |
| Open question 6: does the tqdm bar clear itself? | No |
| "Leave `NO_COLOR` and TTY detection to Typer/Rich" | True of Rich [8]; false of `typer.echo` [9] |
| Typer 0.27.1 | Stale: 0.29.2, which vendors Click and no longer depends on it [10] |
| Header for run-wide context, short rows beneath | Supported by the gh Primer's headers [14] and consistent with Heroku's rule [3] |
| clig.dev: group similar lines "under a single explanatory header" | The quote is real but is about "multiple errors of the same type", in the Errors section [13]. It does not argue for the row layout |
| `failed` rows with a filename continuation line | Weakens grep, which the same guide warns against [3]; replaced by a single row |
| Release name as the row detail | Not viable alone: `parse_release` is unreliable on Jimaku's dominant naming (§4.1) |
| `error: <what>; <what to do>` | Sources disagree: clig.dev for [13], rustc against [5]. Adopted only where the wording is free (§4.3, §4.4) |
| "No level labels unless verbose"; "most important information last"; `-q` | Confirmed by reading clig.dev [13] |
| Status on stderr for action commands | Confirmed [2][3] |
| Summary omits zero counts | No verified evidence either way; kept as a judgement |

### Read directly

After the research run, clig.dev and the gh Primer were read directly: clig.dev from the
Introduction through Further reading (the Foreword and the Help section by their headings
only), and the Primer's Components, Foundations and Getting Started pages with five of
their screenshots. Quotations marked [13] to [16] come from that reading.

The WIP's quotations from TUIKit, Evil Martians, Elm and the talks were not re-verified.
This document does not rely on them.

## Sources

Vote counts are from the research run's three-vote verification.

[1] https://github.com/rust-lang/cargo/blob/master/crates/cargo-util-terminal/src/shell.rs — Cargo `Shell` (3-0)
    > "The status comes first, and is bold plus the given color. The status can be justified, in which case the max width that will right align is 12 chars."
    Errors are printed unaligned as `error: …` and bypass the quiet check.
[2] https://doc.crates.io/contrib/implementation/console.html — Cargo Contributor Guide: Console Output (3-0; stdout wording 2-1)
    > "Most of Cargo's output goes to stderr."
    > "Keep the normal output brief."
[3] https://devcenter.heroku.com/articles/cli-style-guide — Heroku CLI Style Guide (3-0)
    > "Human-readable output should be grep-parseable, but not necessarily awk-parseable."
    > "Actions are displayed on stderr because they are out-of-band information on a running task."
[4] https://man.archlinux.org/man/extra/moreutils/chronic.1.en — chronic(1) (3-0)
    > "you can just run it verbosely always, and use chronic to hide the successful output."
[5] https://rustc-dev-guide.rust-lang.org/diagnostics.html — rustc dev guide: diagnostics (3-0)
    > "The error or warning portion should _not_ suggest how to fix the problem, only the help sub-diagnostic should."
    > "The text should be matter of fact and avoid capitalization and periods"
[6] https://docs.python.org/3.14/library/logging.html — `logging.basicConfig` (3-0; pytest behaviour reproduced on 3.14)
    > "This function does nothing if the root logger already has handlers configured, unless the keyword argument force is set to True."
[7] https://docs.python.org/3/howto/logging.html — Logging HOWTO (3-0)
    > "It is strongly advised that you do not add any handlers other than NullHandler to your library's loggers."
[8] https://rich.readthedocs.io/en/latest/console.html — Rich: Console API (3-0; checked against Rich 15.0.0 on a PTY)
[9] https://click.palletsprojects.com/en/stable/utils/ — Click utilities; `typer.echo` is a vendored copy of Click 8.3.1's `echo` (3-0)
[10] https://typer.tiangolo.com/tutorial/printing/ — Typer: Printing and Colors (3-0)
    > "typer.echo() preserves terminal control sequences ... escape control characters first."
[11] https://typer.tiangolo.com/tutorial/options/callback-and-context/ — Typer: option callbacks and context (3-0 for the shared-option mechanics)
[12] https://tqdm.github.io/docs/tqdm/ — tqdm API (3-0; `std.py` line 979 in 4.70.0)
[13] https://clig.dev — Command Line Interface Guidelines (read directly, 2026-11-28)
    > "Print something to the user in <100ms. If you're making a network request, print something before you do it so it doesn't hang and look broken."
    > "Show progress if something takes a long time. If your program displays no output for a while, it will look broken."
    > "Don't print log level labels (`ERR`, `WARN`, etc.) or extraneous contextual information, unless in verbose mode."
    > "If you're expecting an error to happen, catch it and rewrite the error message to be useful."
    > "Put the most important information at the end of the output."
    > "If you change state, tell the user."
    > "Changing output for humans is usually OK."
[14] https://github.com/cli/cli/blob/trunk/docs/primer/components/README.md — GitHub CLI Primer: Components (read directly)
    > "When viewing output that could be unclear, headers can quickly set context for what the user is seeing and where they are."
    > "Make sure to include empty messages in command outputs when appropriate."
[15] https://github.com/cli/cli/blob/trunk/docs/primer/foundations/README.md — GitHub CLI Primer: Foundations (read directly)
    > "Only use color to enhance meaning, not to communicate meaning."
    Machine output: "No color or styling", "State is explicitly written, not implied from color", "No truncation", "No header".
[16] https://github.com/cli/cli/blob/trunk/docs/primer/getting-started/README.md — GitHub CLI Primer: Getting Started (read directly)
    > "Include headers to help set context for output"
    > "Bias towards terminal, but make it easy to get to the browser"
[17] https://github.com/smacke/ffsubsync#using-as-a-library — ffsubsync README, "Using as a Library" (read from the installed 0.5.1 package metadata; behaviour measured)
    > "To surface progress in your own UI, pass a `progress_handler` callback"
    > "The handler is called only for the video / audio reference path (the dominant cost of a sync). Exceptions it raises are logged and swallowed, so a buggy handler can never abort syncing."
[18] https://rich.readthedocs.io/en/latest/progress.html — Rich: Progress Display (read directly; behaviour measured on Rich 15.0.0)
    > "You can also make the progress display disappear on exit by setting transient=True on the Progress constructor."
    > "call add_task() with start=False or total=None which will display a pulsing animation that lets the user know something is working."
    > "This feature is enabled by default, but you can disable by setting redirect_stdout or redirect_stderr to False"
