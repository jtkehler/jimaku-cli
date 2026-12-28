# Windows

What is known about jimaku-cli on Windows, what is accepted, and what is still open. The
[README section](../README.md#windows-powershell) has the instructions for users.

An audit on 2026-12-27 ran commit `6c508bf` with Windows x64 Python 3.14 under Wine, and checked
shell parsing with PowerShell 7.7.1 on Linux. **Nothing has been run on native Windows.** Filename
counts come from 6,735 Jimaku filenames in 346 entries.

## Done

- The console script is `cli:run`, which passes `windows_expand_args=False`. Without it, Typer
  expands a directory named `Show [1]` as a glob, and `download --overwrite` replaced a subtitle in
  its sibling `Show 1`. A test that passes an explicit argument list skips that code.

## Accepted limits

- **Unsafe names from Jimaku.** jimaku-cli [trusts remote names](download.md#output-names). On
  Windows a backslash is a separator too: a test name of `..\escaped\Show - 01.srt` was written to a
  sibling directory.
- **Names that Windows rejects.** Jimaku's source sanitizes with Windows rules, except when an
  editor renames a file. One sampled name has a colon (entry 172). A release such as `[Group？Name]`
  normalizes to an ASCII `?`, which `--rename` puts in the filename, and the write fails.
- **`search` does not expand `~`.** `download` does. PowerShell expands it from 7.6, `cmd.exe`
  never.
- **`--ffsubsync-args` loses backslashes**, because it is split with `shlex`. The README shows
  forward slashes. A path with spaces needs inner quotes:
  `"--ffmpeg-path 'C:/Program Files/ffmpeg/bin'"`.
- **Python 3.15 needs a compiler**, because two of ffsubsync's dependencies have no wheel for it.
  The README installs with `--python 3.14`. Those dependencies have no Windows ARM64 wheel either.

## Open: replaying the emitted command

`search` prints POSIX quoting on every platform. `cmd.exe` treats the single quotes as text, so
`'C:\Classic Shows'` becomes two arguments. PowerShell reads most commands correctly and splits
arguments that contain an apostrophe.

The PowerShell parser read 745 release patterns and 346 example folders, each quoted in four ways:

| Quoting | Wrong patterns | Wrong folders | Wrong in 6 hard cases |
|---|---:|---:|---:|
| POSIX, as now | 3 | 4 | 3 |
| Double quotes, Windows runtime rules (`subprocess.list2cmdline`) | 0 | 0 | 3 |
| PowerShell single quotes, doubling `'` | 0 | 0 | 1 |
| PowerShell single quotes, doubling `'` and U+2018 to U+201B | 0 | 0 | 0 |

**Proposed, not decided:** on Windows, print PowerShell single quotes and double all five
characters, as [virtualenv][virtualenv] and [PowerShell itself][powershell] do. `cmd.exe` would need
a different rendering. This changes [the emitted command](search.md#the-emitted-command).
`search --download` passes values directly and is not affected.

Of seven CLI features that print shell code, six give PowerShell and `cmd.exe` different output.
Four detect the shell, but detection cannot tell which shell will run a saved script later.

## Open: redirected output

Before Python 3.15, a pipe or file uses the system code page. With CP1252, a Japanese path or
release pattern raises `UnicodeEncodeError`, and `search --download` exits before it downloads.
1,594 of the 6,735 names give a pattern that CP1252 cannot encode. The README tells users to set
`PYTHONUTF8=1`.

**Proposed, not decided:** write redirected stdout as UTF-8 on Windows. Never replace characters:
that changes the pattern or the path. None of nine Python CLIs checked switches both streams to
UTF-8 just because output is redirected. PowerShell 7.4 and newer save the bytes unchanged, and
Windows PowerShell 5.1 does not.

## Open: tests

CI runs on Ubuntu only. Under Wine, 457 tests passed, 47 were skipped (the PTY tests need Unix) and
11 failed. All 11 failures were Unix assumptions in the tests:

- exact permission bits (3) and `os.pathconf` (1)
- filenames that hold ESC (4)
- case-sensitive names and sorting (2)
- `\n` line endings in raw output (1)

A first Windows job needs one x64 Python 3.14 runner and a test that starts the installed `jimaku`
with a bracketed path. Six of eight similar projects run tests on Windows.

## Open: checks on a real Windows terminal

- **Typing Japanese in fzf.** Reports against fzf ([issue][fzf-issue], [tests][fzf-tests]) point to
  the terminal, the code page and `--height`. Compare typing, pasting, Esc and Ctrl-X with and
  without `--height`.
- **The sync spinner.** In a simulated Win32 console, Rich 15.0.0 sent its erase to stdout. With
  stdout redirected, a stale `syncing` line can stay on screen. See [Rich's change][rich] first.
- Windows PowerShell 5.1, Git Bash, and files locked by an antivirus scan were not checked.

[virtualenv]: https://github.com/pypa/virtualenv/blob/main/src/virtualenv/activation/powershell/__init__.py#L22-L40
[powershell]: https://github.com/PowerShell/PowerShell/blob/master/src/System.Management.Automation/engine/lang/codegen.cs#L16-L40
[fzf-issue]: https://github.com/junegunn/fzf/issues/3799
[fzf-tests]: https://github.com/junegunn/fzf/pull/3951
[rich]: https://github.com/Textualize/rich/pull/4072
