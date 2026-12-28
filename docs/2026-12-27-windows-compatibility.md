# Windows compatibility of jimaku-cli

Audit of `6c508bf` on 2026-12-27.

**`download --overwrite` can silently replace a subtitle in the wrong
folder.** In a Windows Python test under Wine, the command named
`Show [1]`, wrote to its sibling `Show 1` and exited successfully.

| Area | Observed behavior |
| --- | --- |
| [Directory selection](#directory-selection) | Typer expands brackets in a literal directory argument. Both commands can select a sibling. |
| [Download names](#download-names) | A constructed remote name escaped the video directory. A normalized release tag produced an invalid Windows filename. |
| [Command replay](#command-replay) | cmd.exe misread the printed POSIX quotes. PowerShell split some arguments containing apostrophes. |
| [Redirected output](#redirected-output) | A CP1252 pipe caused `search --download` to exit before downloading. |
| [FFmpeg](#ffmpeg) | A Windows path inside `--ffsubsync-args` lost its backslashes. The next run skipped the unsynced file. |
| [Installation](#installation) | A fresh x64 install selected Python 3.15 and needed a compiler. The 3.14 install succeeded. |
| [Tests and terminal behavior](#tests-and-terminal-behavior) | Windows Python under Wine passed 457 tests, failed 11 and skipped 47. Interactive Windows input still needs testing. |

## Evidence and scope

- **Runtime checks.** Windows x64 CPython 3.14.0 under Wine 11.23 on Linux,
  with the checkout's source, Python dependencies and Windows wheels. The
  transfer tests used fixture responses and disposable directories. Search
  tests used scripted picks. Separate probes ran Windows fzf 0.76.0 and
  FFmpeg 7.1. Shell parsing used PowerShell 7.7.1 on Linux.
- **Filename sample.** The [filename parsing study](2026-12-14-filename-parsing.md)
  used the same Jimaku snapshot from 2026-08-21. This audit examined 6,735
  original API filenames across 346 entries, retaining the movie flag when
  parsing each name.
- **Project comparisons.** The counts below come from the linked upstream
  source, documentation and workflows. The groups overlap and include
  projects with known Windows fixes. Counts describe the named examples.
  Branch links can change.
- **Proposals** describe possible changes. The checkout still emits POSIX
  shell commands on every platform. No native Windows run established
  end-to-end support.

## Directory selection

**Reproduced under Wine.** Each of two sibling folders contained
`Show - 01.mkv` and an existing `[Group] Show - 01.srt`. The API fixture
returned one matching subtitle. The test passed the full directory path
through the real process argument list.

```powershell
jimaku download "C:\Shows\Show [1]" --id 42 --overwrite
```

The command exited 0. The subtitle in `Show [1]` retained its original
contents and the one in `Show 1` changed. With the same directory argument,
`search` printed a command for `Show 1`.

[Click documents the option][click-documents-the]. In [Typer 0.29.5][typer], the
Windows branch runs when the framework reads real process arguments. It
[expands home directories, environment variables and glob patterns][typer-2].
Supplying an explicit list in a CLI test skips precisely this branch. Expanding a
list of files is useful for commands that accept wildcards. The jimaku-cli commands
each take one directory.

**Checked.** Three of ten installed Click or Typer command entry points explicitly
disable Windows expansion. One bypasses it by passing an argument list for its own
hooks. Six leave the framework setting alone.

| Handling | Examples |
| --- | --- |
| Explicitly disabled | [Hugging Face hf][huggingface-hub] calls the Typer app with `windows_expand_args=False` and explains why quoted patterns matter. [Hatch][hatch] passes the same flag. [Google ADK][adk-python] sets a default in an existing custom group. |
| Bypassed incidentally | [Kedro][kedro] reads arguments to run hooks and passes them explicitly. |
| No opt-out at the installed entry point | [Black][black], [Flask][flask], [FastAPI CLI][fastapi-cli], [Uvicorn][uvicorn], [pip-compile][pip-tools] and [SQLFluff][sqlfluff]. |

**Proposal.** Use the same invocation as Hugging Face. A small entry
function would let the [console script](../pyproject.toml#L39-L40) call
`app(windows_expand_args=False)`. This control changed only the intended
file under Wine. The flag also disables automatic expansion of environment
variables and home directories. [Download](../src/jimaku_cli/download.py#L123)
already expands `~` separately. Check the desired behavior of
[search](../src/jimaku_cli/search.py#L58-L67) with a tilde.

**Outcome.** Done: the console script is `cli:run`, which passes the flag.
`search` does not expand `~`, so `jimaku search ~\Videos` needs a shell that
does. PowerShell expands it from 7.6; cmd.exe never does. This is accepted.

## Download names

[Download](../src/jimaku_cli/download.py#L186-L204) joins the selected
directory with the remote name by default. With `--rename`, it builds a
[sidecar name](../src/jimaku_cli/download.py#L295-L306) from the video
stem, an optional normalized provider and the subtitle extension. These
paths have different failure modes.

- **Directory escape, fixture only.** A Windows transfer fixture supplied
  `..\escaped\Show - 01.srt` and the client saved it in a sibling directory.
  No original name in the sample contained an ASCII slash or backslash.
  The reviewed Jimaku server revision sanitizes [uploads][jimaku]
  but its [editor rename path][jimaku-2]
  omits that step. The deployed revision was not checked.
- **Reserved punctuation, observed in the sample.** Entry 172's sole
  subtitle, `モンスターストライク: ソラノカナタ.WEBRip.ja[cc].srt`, was the
  only name flagged by Python 3.14's
  [Windows reserved-name check][windows-reserved-name].
  Wine allowed the colon, so this case establishes a naming conflict
  with Windows rules without establishing the native filesystem result.
- **Invalid release tag, reproduced under Wine.** NFKC normalization turned
  `[Group？Name] Show - 01.srt` into a provider containing ASCII `?`.
  Installing `Show - 01.group?name.ja.srt` failed with WinError 123.
  The existing code restores fullwidth slashes only. With a valid, short
  video stem, none of the 6,735 sample names produced a reserved sidecar.

**Checked.** Six of eight tools rewrite Windows-forbidden punctuation in the
selected output path. All five media tools in this sample do so. None of the eight
paths uses a dedicated filename-cleaning dependency.

| Default behavior | Projects |
| --- | --- |
| Platform-specific punctuation rules | [curl][curl], [gallery-dl][gallery-dl] and [Streamlink][streamlink] use underscores. [Instaloader][instaloader] uses Unicode equivalents and handles device names. |
| Apply substitutions across OSes | [yt-dlp][yt-dlp] uses lookalike characters in its [normal filename formatter][yt-dlp-2]. [spotDL][spotify-downloader] removes several characters and maps colon to hyphen. |
| Handle path shape without broad punctuation replacement | [pip][pip] takes the local basename from a header. Its [path component helper][pip-2] rejects empty or dot results. [Hugging Face Hub][huggingface-hub-2] permits repo-relative paths but rejects parent components and anchored paths under both path conventions. |

[curl's treatment of remote names][curl-2] illustrates the two tasks together. It
extracts the final component after either separator on every system, then applies
the platform's restrictions.
[Microsoft lists forbidden characters, device names and trailing spaces or dots][microsoft-lists-forbidden].

**Proposal.** Require a single filename before joining a remote name to
the destination. Reject path components and drive prefixes. On Windows,
use Unicode equivalents for forbidden punctuation in original names and
normalized release tags, as Instaloader does. Apply the mapping before
checking for existing files. Keep the original API name for matching and
reporting. Check reserved device names and
[output collisions](known-issues.md#4-different-releases-can-collapse-into-one-output)
separately. No extra option or filename dependency is needed for these cases.

**Outcome.** Declined: jimaku-cli trusts Jimaku's names. The server source
sanitizes uploads and both importers with [sanitise-file-name][sanitise-file-name],
whose defaults remove Windows punctuation, separators and control characters
and rename device names. Only the editor rename path skips it. The colon in
entry 172 and the `[Group？Name]` release tag remain accepted limits.

## Command replay

[Search](../src/jimaku_cli/search.py#L166-L198) prints the result of
`shlex.join` to stdout. [The documented format](../README.md#scripts-and-cron)
targets a POSIX shell. With `--download`, search then calls the download
function with the original values. That call skips shell parsing.

**Checked.** In a cmd.exe replay under Wine, the single quotes in
`'C:\Classic Shows'` survived as literal characters and the directory split
into two arguments. In PowerShell, the POSIX sequence for embedding an
apostrophe split `Jack O'Frost` into multiple arguments. Both problems
occur before Typer sees the replayed command.

### PowerShell comparison

The PowerShell parser checked each of 745 distinct release patterns from
the 6,735 filenames and 346 example directories under `C:\Shows`. The
directory names came from entry titles, with forbidden Windows characters
replaced by underscores and trailing dots and spaces removed. The test
checked whether each argument retained its value and stayed a single
argument. It never executed commands derived from the corpus.

A separate check passed fixed examples to a native executable on Linux.
For example, the parser classified `1s` as a number, but the executable
received the original `1s`. The counts reflect that result.

| Argument rendering | Changed or split patterns out of 745 | Changed or split example folders out of 346 | Failures in six extra cases |
| --- | ---: | ---: | ---: |
| Current POSIX quoting | 3 | 4 | 3 |
| Double quoting with Windows runtime backslash rules | 0 | 0 | 3 |
| PowerShell single quoting, doubling ASCII apostrophes only | 0 | 0 | 1 |
| PowerShell single quoting, doubling all five recognized delimiters | 0 | 0 | 0 |

The three affected release patterns and four folder examples contained
apostrophes. The six extra inputs tested straight and curly apostrophes,
a literal `$Season`, a backtick followed by `n`, and FFmpeg paths inside
single or double quotes. The Windows runtime variant left simple values
bare and escaped quotes and adjacent backslashes inside double quotes.
PowerShell expanded the variable, interpreted the backtick escape and
split the argument with the double-quoted FFmpeg path.

[Microsoft explains literal and expandable strings][microsoft-explains-literal].
[Python limits shlex to Unix shell syntax][python-limits-shlex].

### How projects select the shell

**Checked.** Six of seven CLI features examined distinguish PowerShell from cmd.exe.
These examples cover shell instructions and reusable shell output. Activation and
environment assignment have different grammar from passing arbitrary arguments to an
executable.

| Command or feature | How it selects syntax |
| --- | --- |
| [Poetry env activate][poetry] | Detects the parent shell. Uses different activation files and invocation syntax. |
| [uv venv][uv] | Detects the shell for the activation hint on stderr. Its [Windows detection][uv-2] includes a PowerShell default. |
| [fnm env][fnm] | [Infers or accepts a shell][fnm-2], with separate [PowerShell and cmd implementations][fnm-3]. Can also emit JSON. |
| [minikube docker-env][minikube] | Detects or accepts a shell. Uses [distinct environment templates][minikube-2]. |
| [Conda shell activation][conda] | Explicit shell interface. The cmd activator uses a file of changes. PowerShell emits expressions. |
| [AWS CLI export-credentials][aws-cli] | Provides PowerShell and Windows cmd formats. [Defaults to structured JSON][aws-cli-2]. |
| [xh --curl][xh] | Emits a curl command with an OS-aware quoting library and [different Windows expectations][xh-2]. The formatter acknowledges a Windows limitation for environment prefixes. |

Four of the seven detect the shell, including two with a shell override.
Conda and AWS have explicit interfaces. Detection alone cannot tell which
shell will later run a saved script.

### How projects quote data

**Checked.** Two of four selected generators use literal strings and two use
expandable strings with explicit escaping.

* [virtualenv][virtualenv] and [Ansible][ansible] double embedded single-quote
  characters, including curly variants. This matches
  [PowerShell's own escaping routine][powershell] and
  [its list of delimiters][powershell-2].
* [Chrome DevTools][devtools-frontend] and [Firefox DevTools][firefox] escape dollar
  signs, backticks and double quotes when generating a PowerShell request. Both
  expose different commands for the other shells in [Chrome][devtools-frontend-2]
  and [Firefox][firefox-2]. The two browser implementations are closely related
  examples.
* [uv's PATH instructions][uv-3] also have a dedicated
  [PowerShell escaping function][uv-4]. This differs from its much simpler
  activation hint.

The PowerShell single-quote delimiters are U+0027 and U+2018 through
U+201B. For example, a single-quoted literal containing `O'Frost` is
`'O''Frost'`. Doubling only U+0027 missed the curly apostrophe in the
extra cases.

### Where Windows runtime quoting applies

The following 12 projects illustrate why the purpose of the command
matters. Passing arguments directly to a process, displaying a log and
preparing text for a shell involve different parsers.

| Purpose or implementation | Examples |
| --- | --- |
| Microsoft runtime argument formatting | [tox][tox] and [Hatch][hatch-2] use `subprocess.list2cmdline`. [Meson][meson] implements runtime quoting. [Python documents the C runtime rules][python-documents-the]. |
| Distinguish a shell from direct process launch | [AWS CLI][aws-cli-3] and [yt-dlp][yt-dlp-3] have separate Windows paths for those cases. [yt-dlp's FFmpeg log][yt-dlp-4] calls the formatter for diagnostics. |
| Generate particular shell instructions | [Conda][conda-2] has custom handling for quotes and percent signs in [batch scripts][conda-3]. [Poetry][poetry-2] and [uv][uv-5] format activation paths. |
| Display or logging | [Cargo][cargo] implements display through a quoting dependency. [pip][pip-3] and [nox][nox] use POSIX-style display. [cibuildwheel][cibuildwheel] explicitly labels its mixed quoting as display-only. |

**Proposal.** Keep POSIX output on Unix. For an initial Windows version,
document PowerShell as the replay target and quote each dynamic argument
as a literal, doubling all five delimiters. This would change the
[output contract](../CLAUDE.md#L159-L163). Supporting cmd.exe replay would
require a separate rendering. Keep `search --download` passing the values
directly. No shell detection or output selector is needed for a single
documented target.

The parser test does not establish native Windows replay.
[PowerShell 7.3 changed native argument passing][powershell-7-3]. Include quoted
arguments with spaces in native tests.

## Redirected output

**Reproduced under Wine.**
[Printing the command](../src/jimaku_cli/search.py#L180-L186)
for a Japanese directory to a CP1252 pipe raised `UnicodeEncodeError`.
`search --download` exited 1 before writing a subtitle. The same operation
succeeded with Python UTF-8 mode. A Japanese release pattern alone could
trigger the failure with an ASCII path. Redirected stderr escaped Japanese
characters as text such as `\u30ac` for `ガ`.

Of 6,735 candidate files, 1,594 (23.7%) produced a release pattern that
CP1252 could not encode. The denominator counts files, including repeated
patterns. It does not predict the failure rate of search sessions.
In a separate CP1252 pipe simulation, both `print` and `typer.echo` failed
on Japanese text.

**Checked.** In nine Python CLI output paths, none unconditionally changed both
streams to UTF-8 merely because output was redirected. Six defaulted to the existing
stdout encoding, four of those with configurable overrides. Each of the remaining
three used a different rule.

| Approach | Evidence |
| --- | --- |
| Write to the existing text stream | [pip freeze][pip-4] and [Poetry env activate][poetry-3] through [Cleo][cleo]. |
| Default stream encoding with overrides | [AWS CLI v2][aws-cli-4] supports an output encoding setting and Python UTF-8 mode. [yt-dlp][yt-dlp-5] can drop unencodable characters. [gallery-dl][gallery-dl-2] and [beets][beets] can replace them. |
| Select encoding for the payload | [pre-commit][pre-commit] emits its own generated text as UTF-8 bytes. [Black][black-2] preserves source encoding for formatted output. [Conda][conda-4] sets UTF-8 and LF for [specific shell activators][conda-5] on Windows. |

**Proposal.** Guarantee lossless UTF-8 for redirected Windows command output.
Discarding or substituting a character can change a release pattern or path. UTF-8
logs are useful separately, since stderr normally escapes unsupported characters.
[Click's FAQ][click-s-faq] lists stream reconfiguration as one supported application
choice. [Python 3.14][python-3-14] uses the console differently from a file or pipe,
and [Python 3.15][python-3-15] enables UTF-8 mode by default.

The receiving shell matters too. [PowerShell 7.4 and newer][powershell-7-4] preserve
native stdout bytes with direct file redirection.
[Windows PowerShell 5.1][windows-powershell-5] normally writes UTF-16LE via `>`.
Verify the saved file and its replay in each shell version claimed.

## FFmpeg

**Reproduced under Wine.** The shell passes `--ffsubsync-args` as one
string. [Postprocessing](../src/jimaku_cli/postprocess.py#L58-L68) then
uses `shlex.split` on that string. The outer quotes are already gone.
The video and subtitle paths travel as separate arguments and bypass
this second parse.

| FFmpeg selection | Result with a subtitle five seconds late |
| --- | --- |
| `--ffsubsync-args "--ffmpeg-path C:\ffmpeg\bin"` | The inner parser passed `C:ffmpegbin`. Alignment failed with `FileNotFoundError` after download. |
| `--ffsubsync-args "--ffmpeg-path C:/ffmpeg/bin"` | With a fresh download, ffsubsync applied −5.000 s. |
| `ffmpeg.exe` on `PATH` | With a fresh download, ffsubsync applied −5.000 s. |

[The preflight check](../src/jimaku_cli/download.py#L134-L141) accepts
the presence of `--ffmpeg-path` in the option string without checking the
parsed value. Correcting the path on the next run left the unsynced file
in place because the CLI skipped the existing output. The successful
reruns used `--overwrite`. The generated MKV contained a text subtitle
track and its directory name included Japanese characters and a space.

**Checked.** Five of six media tools provide a dedicated location setting. Four
expose a command-line flag, one uses configuration and one depends on executable
lookup.

| Tool | Executable selection and extra arguments |
| --- | --- |
| [yt-dlp][yt-dlp-6] | `--ffmpeg-location` takes an executable or directory. [Postprocessor arguments][yt-dlp-7] use `shlex.split`. |
| [Streamlink][streamlink-2] | `--ffmpeg-ffmpeg` names the executable. Its [Windows installer][streamlink-3] sets the location. |
| [spotDL][spotify-downloader-2] | `--ffmpeg` names the executable. [Extra arguments][spotify-downloader-3] still use `shlex.split`. |
| [ffsubsync][ffsubsync] | `--ffmpeg-path` accepts the location. Its [Windows instructions][ffsubsync-2] lead with PATH. |
| [gallery-dl][gallery-dl-3] | Separate configuration for the executable and an [argument list][gallery-dl-4]. |
| [Whisper][whisper] | Invokes `ffmpeg` by name. The [installation instructions][whisper-2] include Windows package managers. |

**Proposal.** Keep the current extra-argument grammar. Document `PATH`
and the forward-slash example above. For a path with spaces,
`--ffsubsync-args "--ffmpeg-path 'C:/Program Files/ffmpeg/bin'"` keeps
the inner path together in a parsing check. A separate executable option
would have precedent if passing the location directly becomes important.

## Installation

**Checked against the installation log and tool environment.** With no
Python present, uv 0.14 selected Windows x64 Python 3.15.3. It attempted
to build `faust-cchardet` and `webrtcvad-wheels`. The latter stopped
because Microsoft Visual C++ 14 or later was missing. The successful
installation used a locally built wheel and Python 3.14.11.

The [lockfile](../uv.lock) includes ordinary Windows x64 CPython 3.12
through 3.14 wheels for both dependencies. Neither provides a Windows
ARM64 wheel there. [uv tool installs][uv-tool-installs]
ignore the repository's local Python pin.

Four of the six media projects above offer a standalone executable or
installer. These include [yt-dlp][yt-dlp-8], [Streamlink][streamlink-4],
[gallery-dl][gallery-dl-5] and [spotDL][spotify-downloader-4].

The [quick start](../README.md#quick-start) covers POSIX shells and fish.
The [scheduling instructions](../README.md#scripts-and-cron) cover cron.
Neither covers setting the API key in PowerShell or running `download`
under Windows Task Scheduler.

**Proposal.** Lead the Windows x64 instructions with
`uv tool install --python 3.14 jimaku-cli`, then show how to set
`$env:JIMAKU_API_KEY` in PowerShell. No new distribution format or
Python upper bound is needed for that installation path.
The [published 0.1.0 package][published-0-1]
depends on `iterfzf`. The [checkout](../pyproject.toml#L24-L32) uses
`fzf-bin`. Test the checkout's own wheel before release.

## Tests and terminal behavior

**Checked at the audit revision.** The
[CI matrix](../.github/workflows/ci.yml#L15-L32)
runs Python 3.12 through 3.15 on Ubuntu only.

| Test environment | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Linux, Python 3.14.10 | 515 | 0 | 0 |
| Windows x64 Python 3.14.0 under Wine | 457 | 11 | 47 |

All eleven failures came from platform assumptions in the tests.

| Cases | Assumption |
| ---: | --- |
| 3 | Exact Unix permission bits after [download](../tests/test_api_transfers.py#L99-L111) and [sync](../tests/test_postprocess.py#L40-L61). |
| 1 | [The long-name test](../tests/test_api_transfers.py#L114-L120) calls Unix-only `os.pathconf`. |
| 1 | [The skip test](../tests/test_download_options.py#L84-L96) expects `.SRT` to be absent when `.srt` exists. |
| 4 | [Three logging cases](../tests/test_logging.py#L570) and [one search case](../tests/test_search.py#L1602-L1603) create local names containing ESC. |
| 1 | [A batch test](../tests/test_logging.py#L681-L693) assumes case-sensitive path ordering. |
| 1 | [The flush test](../tests/test_search.py#L1910-L1933) compares raw CRLF output to normalized LF text. |

The [fzf tests](../tests/test_search_fzf.py#L28-L33) and
[progress tests](../tests/test_sync_progress.py#L23-L27) require Unix
pseudo-terminals. Both suites skipped Windows.

**Checked.** Six of eight selected test workflows include a Windows runner.

| Coverage | Projects |
| --- | --- |
| Windows across many Python versions | [yt-dlp][yt-dlp-9], [Streamlink][streamlink-5], [ffsubsync][ffsubsync-3]. |
| Windows on a subset | [Typer][typer-3] tests a subset. [Click][click] and [pipx][pipx] each include a single Windows Python in the shown matrix. |
| Linux-only test workflow | [Whisper][whisper-3] and [gallery-dl][gallery-dl-6]. [gallery-dl also builds on Windows][gallery-dl-7]. |

**Proposal.** Add one Windows x64 Python 3.14 job alongside Linux. Include
a test that starts the installed executable, passes a bracketed path and
checks which file changed. Also test Japanese output through a pipe,
replay from disk, output names and FFmpeg lookup. Keep Unix terminal
coverage on Linux.

### Interactive checks still needed

**fzf.** The bundled Windows binary selected the correct Japanese label
in noninteractive filtering. This did not exercise typing or pasting
Japanese. [Search](../src/jimaku_cli/search.py#L382-L413) supplies
`--height=~40%` and removes `FZF_DEFAULT_OPTS` and `FZF_DEFAULT_OPTS_FILE`
to keep the selection protocol predictable. The [upstream issue][fzf-issue]
and [maintainer's tests][fzf] point to the terminal, console code page
and height mode as factors in non-ASCII input failures. On Windows,
record the terminal and code page, then compare typing, pasting, Esc
and Ctrl-X with and without `--height`.

**Checked.** In four picker integrations, one explicitly excludes Windows from the
height mode path, one leaves layout to fzf, one sets a height by default and one
applies a terminal check.

* [fzf's Vim integration][fzf-2] excludes Windows when deciding whether to use
  `--height`. [Yazi][yazi] passes multi-select without a height.
* [zoxide][zoxide] passes 45% by default and allows custom options. [PSFzf][psfzf]
  can pass 40% after [version and terminal checks][psfzf-2].

**Rich.** [The progress display](../src/jimaku_cli/output.py#L64-L86)
writes to stderr. A probe with simulated Win32 console calls in Rich 15.0.0
sent erase operations to stdout. With redirected stdout and interactive
stderr this can leave a stale `syncing` line. The probe showed no damage to
the command output or alignment. Check [Rich's upstream change][rich]
and repeat the test on Windows before considering a local workaround.

**Other gaps.** Windows PowerShell 5.1, Git Bash and file locks during
an antivirus scan were outside the checks. Wine results alone cannot
establish how a native Windows installation behaves in those cases.

[adk-python]: https://github.com/google/adk-python/blob/main/src/google/adk/cli/cli_tools_click.py#L325-L330
[ansible]: https://github.com/ansible/ansible/blob/stable-2.21/lib/ansible/_internal/_powershell/_script.py#L146-L166
[aws-cli]: https://github.com/aws/aws-cli/blob/v2/awscli/customizations/configure/exportcreds.py#L102-L118
[aws-cli-2]: https://github.com/aws/aws-cli/blob/v2/awscli/customizations/configure/exportcreds.py#L182-L201
[aws-cli-3]: https://github.com/aws/aws-cli/blob/v2/awscli/compat.py#L282-L299
[aws-cli-4]: https://github.com/aws/aws-cli/blob/v2/awscli/compat.py#L140-L188
[beets]: https://github.com/beetbox/beets/blob/master/beets/ui/__init__.py#L65-L116
[black]: https://github.com/psf/black/blob/main/src/black/__init__.py#L2117-L2125
[black-2]: https://github.com/psf/black/blob/main/src/black/__init__.py#L1233-L1316
[cargo]: https://github.com/rust-lang/cargo/blob/master/crates/cargo-util/src/process_builder.rs#L59-L80
[cibuildwheel]: https://github.com/pypa/cibuildwheel/blob/main/cibuildwheel/util/cmd.py#L29-L49
[cleo]: https://github.com/python-poetry/cleo/blob/main/src/cleo/application.py#L464-L480
[click]: https://github.com/pallets/click/blob/main/.github/workflows/tests.yaml#L12-L29
[click-documents-the]: https://click.palletsprojects.com/en/stable/api/#click.Command.main
[click-s-faq]: https://click.palletsprojects.com/en/stable/faqs/
[conda]: https://github.com/conda/conda/blob/main/conda/activate.py#L1126-L1218
[conda-2]: https://github.com/conda/conda/blob/main/conda/utils.py#L87-L131
[conda-3]: https://github.com/conda/conda/blob/main/conda/utils.py#L246-L259
[conda-4]: https://github.com/conda/conda/blob/main/conda/cli/main.py#L101-L109
[conda-5]: https://github.com/conda/conda/blob/main/conda/activate.py#L1013-L1202
[curl]: https://github.com/curl/curl/blob/master/src/tool_doswin.c#L465-L527
[curl-2]: https://github.com/curl/curl/blob/master/src/tool_cb_hdr.c#L181-L208
[devtools-frontend]: https://github.com/ChromeDevTools/devtools-frontend/blob/main/front_end/panels/network/NetworkLogView.ts#L2943-L2951
[devtools-frontend-2]: https://github.com/ChromeDevTools/devtools-frontend/blob/main/front_end/panels/network/NetworkLogView.ts#L2028-L2043
[fastapi-cli]: https://github.com/fastapi/fastapi-cli/blob/main/src/fastapi_cli/cli.py#L559-L560
[ffsubsync]: https://github.com/smacke/ffsubsync/blob/master/ffsubsync/ffsubsync.py#L1158-L1162
[ffsubsync-2]: https://github.com/smacke/ffsubsync/blob/master/README.md#L43-L49
[ffsubsync-3]: https://github.com/smacke/ffsubsync/blob/master/.github/workflows/ci.yml#L8-L30
[firefox]: https://github.com/mozilla-firefox/firefox/blob/main/devtools/client/netmonitor/src/utils/powershell.js#L52-L62
[firefox-2]: https://github.com/mozilla-firefox/firefox/blob/main/devtools/client/netmonitor/src/widgets/RequestListContextMenu.js#L185-L251
[flask]: https://github.com/pallets/flask/blob/main/src/flask/cli.py#L1121-L1122
[fnm]: https://github.com/Schniz/fnm/blob/master/src/commands/env.rs#L17-L22
[fnm-2]: https://github.com/Schniz/fnm/blob/master/src/commands/env.rs#L122-L137
[fnm-3]: https://github.com/Schniz/fnm/blob/master/src/shell/shell.rs#L17-L48
[fzf]: https://github.com/junegunn/fzf/pull/3951
[fzf-2]: https://github.com/junegunn/fzf/blob/master/plugin/fzf.vim#L607-L628
[fzf-issue]: https://github.com/junegunn/fzf/issues/3799
[gallery-dl]: https://github.com/mikf/gallery-dl/blob/master/gallery_dl/path.py#L90-L106
[gallery-dl-2]: https://github.com/mikf/gallery-dl/blob/master/gallery_dl/output.py#L352-L366
[gallery-dl-3]: https://github.com/mikf/gallery-dl/blob/master/docs/configuration.rst#L9361-L9368
[gallery-dl-4]: https://github.com/mikf/gallery-dl/blob/master/docs/configuration.rst#L9323-L9332
[gallery-dl-5]: https://github.com/mikf/gallery-dl/blob/master/README.rst#L75-L101
[gallery-dl-6]: https://github.com/mikf/gallery-dl/blob/master/.github/workflows/tests.yml#L13-L45
[gallery-dl-7]: https://github.com/mikf/gallery-dl/blob/master/.github/workflows/executables.yml#L15-L36
[hatch]: https://github.com/pypa/hatch/blob/master/src/hatch/cli/__init__.py#L241-L243
[hatch-2]: https://github.com/pypa/hatch/blob/master/src/hatch/utils/platform.py#L210-L217
[huggingface-hub]: https://github.com/huggingface/huggingface_hub/blob/main/src/huggingface_hub/cli/hf.py#L164-L178
[huggingface-hub-2]: https://github.com/huggingface/huggingface_hub/blob/main/src/huggingface_hub/_local_folder.py#L196-L227
[instaloader]: https://github.com/instaloader/instaloader/blob/master/instaloader/instaloader.py#L144-L177
[jimaku]: https://github.com/Rapptz/jimaku/blob/76cebf216e5f939398584881866a8f0099ae4f97/src/routes/entry.rs#L1077-L1087
[jimaku-2]: https://github.com/Rapptz/jimaku/blob/76cebf216e5f939398584881866a8f0099ae4f97/src/routes/entry.rs#L980-L1003
[kedro]: https://github.com/kedro-org/kedro/blob/main/kedro/framework/cli/cli.py#L170-L184
[meson]: https://github.com/mesonbuild/meson/blob/master/mesonbuild/utils/universal.py#L1390-L1424
[microsoft-explains-literal]: https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_quoting_rules
[microsoft-lists-forbidden]: https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file
[minikube]: https://github.com/kubernetes/minikube/blob/master/cmd/minikube/cmd/docker-env.go#L691
[minikube-2]: https://github.com/kubernetes/minikube/blob/master/pkg/minikube/shell/shell.go#L57-L96
[nox]: https://github.com/wntrblm/nox/blob/main/nox/command.py#L170-L185
[pip]: https://github.com/pypa/pip/blob/main/src/pip/_internal/network/download.py#L115-L134
[pip-2]: https://github.com/pypa/pip/blob/main/src/pip/_internal/models/link.py#L34-L63
[pip-3]: https://github.com/pypa/pip/blob/main/src/pip/_internal/utils/subprocess.py#L37-L49
[pip-4]: https://github.com/pypa/pip/blob/main/src/pip/_internal/commands/freeze.py#L100-L110
[pip-tools]: https://github.com/pypa/pip-tools/blob/main/pyproject.toml#L75-L76
[pipx]: https://github.com/pypa/pipx/blob/main/.github/workflows/tests.yml#L19-L31
[poetry]: https://github.com/python-poetry/poetry/blob/main/src/poetry/console/commands/env/activate.py#L27-L66
[poetry-2]: https://github.com/python-poetry/poetry/blob/main/src/poetry/console/commands/env/activate.py#L41-L66
[poetry-3]: https://github.com/python-poetry/poetry/blob/main/src/poetry/console/commands/env/activate.py#L27-L35
[powershell]: https://github.com/PowerShell/PowerShell/blob/master/src/System.Management.Automation/engine/lang/codegen.cs#L16-L40
[powershell-2]: https://github.com/PowerShell/PowerShell/blob/master/src/System.Management.Automation/engine/parser/CharTraits.cs#L264-L272
[powershell-7-3]: https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_parsing#passing-arguments-that-contain-quote-characters
[powershell-7-4]: https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_redirection#redirecting-output-from-native-commands
[pre-commit]: https://github.com/pre-commit/pre-commit/blob/main/pre_commit/output.py#L9-L22
[psfzf]: https://github.com/kelleyma49/PSFzf/blob/master/PSFzf.Base.ps1#L442-L445
[psfzf-2]: https://github.com/kelleyma49/PSFzf/blob/master/PSFzf.Base.ps1#L1136-L1142
[published-0-1]: https://pypi.org/project/jimaku-cli/0.1.0/
[python-3-14]: https://docs.python.org/3.14/library/sys.html#sys.stdout
[python-3-15]: https://docs.python.org/3.15/whatsnew/3.15.html#python-now-uses-utf-8-as-the-default-encoding
[python-documents-the]: https://docs.python.org/3.14/library/subprocess.html#converting-an-argument-sequence-to-a-string-on-windows
[python-limits-shlex]: https://docs.python.org/3.14/library/shlex.html#shlex.quote
[rich]: https://github.com/Textualize/rich/pull/4072
[sanitise-file-name]: https://docs.rs/sanitise-file-name/1.0.0/sanitise_file_name/struct.Options.html#structfield.windows_safe
[spotify-downloader]: https://github.com/spotDL/spotify-downloader/blob/master/spotdl/utils/formatter.py#L99-L122
[spotify-downloader-2]: https://github.com/spotDL/spotify-downloader/blob/master/spotdl/utils/arguments.py#L282-L287
[spotify-downloader-3]: https://github.com/spotDL/spotify-downloader/blob/master/spotdl/utils/ffmpeg.py#L303-L305
[spotify-downloader-4]: https://github.com/spotDL/spotify-downloader/blob/master/README.md#L40-L46
[sqlfluff]: https://github.com/sqlfluff/sqlfluff/blob/main/pyproject.toml#L113-L114
[streamlink]: https://github.com/streamlink/streamlink/blob/master/src/streamlink_cli/utils/path.py#L14-L41
[streamlink-2]: https://github.com/streamlink/streamlink/blob/master/src/streamlink_cli/argparser.py#L1269-L1279
[streamlink-3]: https://github.com/streamlink/streamlink/blob/master/docs/install.rst#L560-L586
[streamlink-4]: https://github.com/streamlink/streamlink/blob/master/docs/install.rst#L51-L90
[streamlink-5]: https://github.com/streamlink/streamlink/blob/master/.github/workflows/test.yml#L20-L48
[tox]: https://github.com/tox-dev/tox/blob/main/src/tox/execute/request.py#L162-L177
[typer]: https://github.com/fastapi/typer/blob/0.29.5/typer/core.py#L313-L324
[typer-2]: https://github.com/fastapi/typer/blob/0.29.5/typer/_click/utils.py#L448-L477
[typer-3]: https://github.com/fastapi/typer/blob/master/.github/workflows/test.yml#L18-L38
[uv]: https://github.com/astral-sh/uv/blob/main/crates/uv/src/commands/venv.rs#L399-L423
[uv-2]: https://github.com/astral-sh/uv/blob/main/crates/uv-shell/src/lib.rs#L51-L84
[uv-3]: https://github.com/astral-sh/uv/blob/main/crates/uv-shell/src/lib.rs#L268-L292
[uv-4]: https://github.com/astral-sh/uv/blob/main/crates/uv-shell/src/lib.rs#L342-L362
[uv-5]: https://github.com/astral-sh/uv/blob/main/crates/uv-shell/src/shlex.rs#L40-L57
[uv-tool-installs]: https://docs.astral.sh/uv/concepts/tools/#python-versions
[uvicorn]: https://github.com/Kludex/uvicorn/blob/main/pyproject.toml#L102-L103
[virtualenv]: https://github.com/pypa/virtualenv/blob/main/src/virtualenv/activation/powershell/__init__.py#L22-L40
[whisper]: https://github.com/openai/whisper/blob/main/whisper/audio.py#L40-L59
[whisper-2]: https://github.com/openai/whisper/blob/main/README.md#L34-L50
[whisper-3]: https://github.com/openai/whisper/blob/main/.github/workflows/test.yml#L39-L79
[windows-powershell-5]: https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_character_encoding
[windows-reserved-name]: https://docs.python.org/3.14/library/os.path.html#os.path.isreserved
[xh]: https://github.com/ducaale/xh/blob/master/src/to_curl.rs#L68-L79
[xh-2]: https://github.com/ducaale/xh/blob/master/src/to_curl.rs#L478-L492
[yazi]: https://github.com/sxyazi/yazi/blob/main/yazi-plugin/preset/plugins/fzf.lua#L52-L58
[yt-dlp]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/utils/_utils.py#L637-L671
[yt-dlp-2]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/YoutubeDL.py#L1418-L1434
[yt-dlp-3]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/utils/_utils.py#L1696-L1721
[yt-dlp-4]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/postprocessor/ffmpeg.py#L343-L355
[yt-dlp-5]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/utils/_utils.py#L1491-L1510
[yt-dlp-6]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/options.py#L1766-L1768
[yt-dlp-7]: https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/options.py#L1646-L1654
[yt-dlp-8]: https://github.com/yt-dlp/yt-dlp/blob/master/README.md#L92-L100
[yt-dlp-9]: https://github.com/yt-dlp/yt-dlp/blob/master/.github/workflows/core.yml#L42-L51
[zoxide]: https://github.com/ajeetdsouza/zoxide/blob/main/src/cmd/query.rs#L88-L113
