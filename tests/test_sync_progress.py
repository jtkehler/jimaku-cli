"""The transient `syncing` line on a real PTY; the API and ffsubsync are fixtures.

Run with: uv run pytest -q tests/test_sync_progress.py
Each test runs this module as a child process (`python -m tests.test_sync_progress`),
so the stream under test is a real terminal or a real pipe, not a test runner's capture.
"""

import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from .test_search_fzf import ANSI_CSI, TIMEOUT, TerminalSession

if TYPE_CHECKING or os.name == "posix":
    import fcntl
    import termios

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires a Unix PTY")

ROOT = Path(__file__).resolve().parents[1]
REMOTE = "[Group] Show - 01.srt"
NATIVE_BAR = "native progress bar"
HOLD = "FIXTURE_HOLD_ALIGNMENT"
ALIGNMENT_LOG = "INFO ffsubsync: fixture alignment log"
DOWNLOADED = f"  downloaded  E01  {REMOTE}"
SYNCED = "  synced      E01  offset +1.204s, scale 1.000"
FAILED = f"  failed      E01  alignment failed (RuntimeError): {REMOTE}"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
# Text, a line ending, or one CSI sequence: its parameters, then its final letter.
TOKEN = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|\r|\n|[^\x1b\r\n]+")


def child_main(behaviour: str, arguments: list[str]) -> None:
    """Run the real CLI, replacing only the API client and the alignment backend."""
    if sys.stdin.isatty():
        # Popen starts a new session; this makes fd 0 its controlling terminal for fzf.
        _ = fcntl.ioctl(sys.stdin.fileno(), termios.TIOCSCTTY, 0)
        if HOLD in os.environ:
            # The test's keypress must not be echoed onto the line being drawn.
            attributes = termios.tcgetattr(sys.stdin.fileno())
            attributes[3] &= ~termios.ECHO
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, attributes)

    import logging

    from jimaku_cli import cli, postprocess
    from jimaku_cli.api import Entry, EntryFlags, FileEntry

    class FixtureAPI:
        """In-memory metadata and transfers; no HTTP session is created."""

        def __init__(self, *, api_key: str) -> None:
            self.api_key: str = api_key

        def search_entries(self, query: str, *, anime: bool) -> list[Entry]:
            return [self.get_entry(42)]

        def get_entry(self, entry_id: int) -> Entry:
            return Entry(entry_id, "Show", "2026-01-01T00:00:00Z", EntryFlags(anime=True))

        def get_files(self, entry_id: int) -> list[FileEntry]:
            return [FileEntry("https://fixture.invalid/sub", REMOTE, 1, "2026-01-01T00:00:00Z")]

        def download_file(self, url: str, dest: Path) -> None:
            _ = dest.write_text("original")

    class Parser:
        def parse_args(self, arguments: list[str]) -> Path:
            # Rich's live display would reroute both streams by default. ffsubsync's
            # parser reports a rejected option here, before its stderr is captured.
            assert sys.stderr is sys.__stderr__
            return Path(arguments[arguments.index("-o") + 1])

    def align(output: Path) -> dict[str, object]:
        # stdout is search's payload channel. A failure here becomes a `failed` row.
        assert sys.stdout is sys.__stdout__
        logging.getLogger("ffsubsync").info("fixture alignment log")
        # ffsubsync's own tqdm bar goes straight to stderr.
        print(NATIVE_BAR, file=sys.stderr, flush=True)
        if HOLD in os.environ:
            # Stay inside the alignment until the test has seen the spinner turn.
            _ = sys.stdin.readline()
        if behaviour == "fail":
            raise RuntimeError("fixture alignment failure")
        _ = output.write_text("synced")
        return {
            "sync_was_successful": True,
            "offset_seconds": 1.204,
            "framerate_scale_factor": 1.0,
        }

    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "JimakuClient", FixtureAPI)
        patcher.setattr(
            postprocess, "_load_ffsubsync", lambda: (SimpleNamespace(run=align), Parser)
        )
        cli.app(args=arguments, prog_name="jimaku")


@dataclass(frozen=True)
class Child:
    environment: dict[str, str]
    videos: Path

    @property
    def header(self) -> str:
        return f"Show (https://jimaku.cc/entry/1) -> {self.videos.name}/"

    def command(self, *arguments: str, behaviour: str = "align") -> list[str]:
        return [sys.executable, "-m", "tests.test_sync_progress", behaviour, *arguments]

    def download(self, *flags: str, behaviour: str = "align") -> list[str]:
        return self.command(
            "download", str(self.videos), "--id", "1", "--sync", *flags, behaviour=behaviour
        )


@pytest.fixture
def child(tmp_path: Path) -> Child:
    """Do not inherit user credentials, config, color settings, or shell hooks."""
    home = tmp_path / "home"
    home.mkdir()
    videos = tmp_path / "videos"
    videos.mkdir()
    (videos / "Show - 01.mkv").touch()
    environment = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "PATH": os.defpath,
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "JIMAKU_API_KEY": "fixture-api-key",
        "FZF_DEFAULT_OPTS": "",
        "FZF_DEFAULT_COMMAND": "",
    }
    return Child(environment, videos)


def replay(output: bytes) -> tuple[list[str], bool]:
    """What a terminal shows after `output`: its lines, and whether the cursor is visible.

    Only the sequences a transient line needs are understood: colors, erase line,
    cursor up, and hiding or showing the cursor. Anything else fails the test.
    A row left blank between two others is kept, so an incomplete erase shows.
    """
    lines: dict[int, str] = {}
    row = column = 0
    cursor_shown = True
    for match in TOKEN.finditer(output.decode()):
        token, parameters, final = match.group(0), match.group(1), match.group(2)
        if token == "\r":
            column = 0
        elif token == "\n":
            row += 1
        elif final is None:
            line = lines.get(row, "").ljust(column)
            lines[row] = line[:column] + token + line[column + len(token) :]
            column += len(token)
        elif final == "K":
            lines[row] = "" if parameters == "2" else lines.get(row, "")[:column]
        elif final == "A":
            row -= int(parameters or 1)
        elif final in "hl" and parameters == "?25":
            cursor_shown = final == "h"
        else:
            assert final == "m", f"unexpected control sequence {token!r}"
    screen = [lines.get(index, "").rstrip() for index in range(max(lines, default=-1) + 1)]
    while screen and not screen[-1]:
        _ = screen.pop()
    return screen, cursor_shown


def frames(session: TerminalSession) -> list[str]:
    """Every drawing of the transient line so far, without its colors."""
    drawn = ANSI_CSI.sub(b"", bytes(session.terminal)).decode(errors="ignore")
    return re.findall(r"  syncing [^\r\n]*", drawn)


def wait_for_a_turning_spinner(session: TerminalSession) -> None:
    """Return once the line has been redrawn with a second spinner frame."""
    deadline = time.monotonic() + TIMEOUT
    while len({frame[-1] for frame in frames(session)} & set(SPINNER)) < 2:
        assert time.monotonic() < deadline, f"waiting for the spinner\n{session.diagnostic()}"
        assert session.process.poll() is None, session.diagnostic()
        session.pump()


@pytest.mark.parametrize(
    "behaviour, outcome, tally, exit_code",
    [
        ("align", SYNCED, "1 downloaded, 1 synced", 0),
        ("fail", FAILED, "1 downloaded, 1 failed", 1),
    ],
)
def test_the_syncing_line_is_drawn_and_then_replaced_by_its_row(
    child: Child, behaviour: str, outcome: str, tally: str, exit_code: int
) -> None:
    with TerminalSession(
        child.download(behaviour=behaviour), child.environment | {HOLD: "1"}, ROOT
    ) as session:
        # The spinner turns while ffsubsync is still running: the line is drawn on
        # the real stream, not frozen or captured by the stderr redirect.
        wait_for_a_turning_spinner(session)
        _ = session.send(b"\n")
        assert session.finish() == exit_code, session.diagnostic()
    terminal = bytes(session.terminal)

    assert session.stdout == b""
    # Every frame is the row to come, with a spinner where its detail will be...
    drawn = frames(session)
    assert all(re.fullmatch(rf"  syncing     E01  [{SPINNER}]", frame) for frame in drawn), drawn
    # ...and is gone when the row is printed: the screen ends with the rows alone.
    assert replay(terminal) == ([child.header, DOWNLOADED, outcome, tally], True)
    assert NATIVE_BAR.encode() not in terminal
    assert b"fixture alignment" not in terminal


def test_a_filename_subject_is_drawn_as_text_and_leaves_the_spinner_room(child: Child) -> None:
    # A numberless video is its own subject. Rich would read the brackets as markup
    # and the braces as a format field, and the escape would reach the terminal.
    video = "[erai-raws] Movie {BD}\x1b[m with a title wider than the terminal.mkv"
    shown = video.replace("\x1b", r"\x1b")
    _ = (child.videos / "Show - 01.mkv").rename(child.videos / video)
    with TerminalSession(
        child.download(), child.environment | {HOLD: "1", "COLUMNS": "60"}, ROOT
    ) as session:
        wait_for_a_turning_spinner(session)
        _ = session.send(b"\n")
        assert session.finish() == 0, session.diagnostic()

    # Cropped to the terminal's one row, not wrapped, and still animated.
    drawn = frames(session)
    for frame in drawn:
        assert len(frame) == 60 and frame[-3:-1] == "… " and frame[-1] in SPINNER, drawn
        assert f"  syncing     {shown}".startswith(frame[:-3]), drawn
    assert r"{BD}\x1b[m" in drawn[0]
    # The rows are never cropped.
    assert replay(bytes(session.terminal)) == (
        [
            child.header,
            f"  downloaded  {shown}  {REMOTE}",
            f"  synced      {shown}  offset +1.204s, scale 1.000",
            "1 downloaded, 1 synced",
        ],
        True,
    )


@pytest.mark.parametrize(
    "terminal, flags, environment",
    [
        (False, (), {}),
        # Rich treats a pipe as a terminal when FORCE_COLOR is set.
        (False, (), {"FORCE_COLOR": "1"}),
        (True, ("-q",), {}),
        (True, ("-v",), {}),
        (True, (), {"TERM": "dumb"}),
    ],
    ids=["pipe", "pipe-force-color", "quiet", "verbose", "dumb-terminal"],
)
def test_only_a_default_run_on_an_interactive_terminal_draws_the_line(
    child: Child, terminal: bool, flags: tuple[str, ...], environment: dict[str, str]
) -> None:
    command = child.download(*flags)
    environment = child.environment | environment
    if terminal:
        with TerminalSession(command, environment, ROOT) as session:
            exit_code = session.finish()
        # The terminal driver, not jimaku, turns each newline into CR LF.
        stdout, output = bytes(session.stdout), bytes(session.terminal).replace(b"\r\n", b"\n")
    else:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=environment,
            cwd=ROOT,
            timeout=TIMEOUT,
            check=False,
        )
        exit_code, stdout, output = result.returncode, result.stdout, result.stderr

    assert exit_code == 0, output
    assert stdout == b""
    assert b"\r" not in output and b"\x1b" not in output
    # The log handler keeps the stream it was created with, so verbose still shows
    # ffsubsync's logs while its raw stderr writes are captured.
    assert output.decode().splitlines() == [
        child.header,
        DOWNLOADED,
        *([ALIGNMENT_LOG] if flags == ("-v",) else []),
        SYNCED,
        "1 downloaded, 1 synced",
    ]


def test_search_download_with_sync_keeps_stdout_to_the_command(child: Child) -> None:
    command = child.command("search", str(child.videos), "--download", "--sync")
    with TerminalSession(command, child.environment, ROOT) as session:
        session.wait_for("Entry:")
        session.wait_for("1/1")
        offset = session.send(b"\r")
        session.wait_for("Subtitle release:", after=offset)
        session.wait_for("1/1", after=offset)
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
    terminal = bytes(session.terminal)

    payload = ["jimaku", "download", str(child.videos), "--id", "42", "--release", "Group", "--sync"]
    assert session.stdout.decode() == shlex.join(payload) + "\n"
    header = f"Show (https://jimaku.cc/entry/42) -> {child.videos.name}/"
    assert b"syncing" in terminal
    # After the pickers close, the screen holds the download's own lines and no frame.
    assert replay(terminal[terminal.index(header.encode()) :]) == (
        [header, DOWNLOADED, SYNCED, "1 downloaded, 1 synced"],
        True,
    )
    assert (child.videos / REMOTE).read_text() == "synced"


if __name__ == "__main__":
    child_main(sys.argv[1], sys.argv[2:])
