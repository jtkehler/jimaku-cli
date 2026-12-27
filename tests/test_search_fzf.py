"""Real fzf PTY tests; API responses are fixtures, never live requests.

Run with: uv run pytest -q tests/test_search_fzf.py
The child gets an isolated HOME/config and an explicit fixture API key. Its
stdout is a separate pipe, not part of the terminal carrying input and stderr.
"""

import errno
import json
import os
import re
import selectors
import shlex
import signal
import struct
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from importlib.metadata import files
from pathlib import Path
from types import TracebackType
from typing import IO, TYPE_CHECKING, Self

import pytest

if TYPE_CHECKING or os.name == "posix":
    import fcntl
    import pty
    import termios

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires a Unix PTY")

TIMEOUT = 8.0
ANSI_CSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
FZF_STARTED = b"[installed fzf]"
BULK_ROWS = 13_000  # Their row numbers total 66,890 bytes, more than a 64 KiB pipe.
COMPOSED = unicodedata.normalize("NFC", "ガンダム")
DECOMPOSED = unicodedata.normalize("NFD", "ガンダム")


def child_main(mode: str, directory: str) -> None:
    """Run the real chooser/CLI, replacing only the API and download boundary."""
    if sys.stdin.isatty():
        # Popen starts a new session; this makes fd 0 its controlling terminal.
        _ = fcntl.ioctl(sys.stdin.fileno(), termios.TIOCSCTTY, 0)

    import typer

    # The package's own record, independent of how search.py finds the executable.
    [installed] = [
        Path(file.locate()).resolve()
        for file in files("fzf-bin") or []
        if file.name == "fzf"
    ]
    assert installed.is_file()

    def audit(event: str, args: tuple[object, ...]) -> None:
        if event in {"socket.connect", "socket.connect_ex", "socket.getaddrinfo"}:
            raise AssertionError("network access is forbidden in fixture API tests")
        if event == "subprocess.Popen":
            executable = args[0]
            assert isinstance(executable, str)
            assert Path(executable).resolve() == installed, executable
            print(FZF_STARTED.decode(), file=sys.stderr, flush=True)

    sys.addaudithook(audit)

    from jimaku_cli import cli, search
    from jimaku_cli.api import Entry, EntryFlags, FileEntry
    from jimaku_cli.output import inline

    def forbidden_download(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("fixture API search must never start a download")

    class FixtureAPI:
        """In-memory metadata only; no JimakuClient or HTTP session is created."""

        def __init__(self, *, api_key: str) -> None:
            assert api_key == "fixture-api-key"
            self.api_key: str = api_key

        def search_entries(self, query: str, *, anime: bool) -> list[Entry]:
            print(
                f"[fixture API] search_entries {query!r} anime={anime}", file=sys.stderr
            )
            if not query:
                entries = [
                    Entry(99, "Zulu", "", EntryFlags(anime=True)),
                    Entry(1337, "Ao Haru Ride", "", EntryFlags(anime=True)),
                    Entry(4450, "Ao Haru Ride", ""),
                    Entry(5728, "Ao Haru Ride", "", EntryFlags(movie=True)),
                    Entry(42, "alpha", ""),
                ]
            elif mode == "miss":
                return []
            elif mode == "resize":
                title = "Long " + "タイトル" * 20
                entries = [
                    Entry(1337, title, "", EntryFlags(anime=True)),
                    Entry(5728, title, "", EntryFlags(movie=True)),
                    Entry(42, "Other", ""),
                ]
            else:
                entries = [
                    Entry(42, "別の作品", ""),
                    Entry(99, "葬送のフリーレン", "", EntryFlags(anime=True)),
                ]
            return [entry for entry in entries if entry.flags.anime == anime]

        def get_files(self, entry_id: int) -> list[FileEntry]:
            print(f"[fixture API] get_files {entry_id}", file=sys.stderr)
            names = (
                "[Alpha] Show - 01.srt",
                "[Beta] Show - 01.srt",
                "[Gamma] Show - 01.ass",
                "[Delta] Show - 02.srt",
                "[Epsilon] Show - 07.srt",
            )
            return [
                FileEntry(
                    "https://fixture.invalid/not-a-download",
                    name,
                    1,
                    "2026-01-01T00:00:00Z",
                )
                for name in names
            ]

        def download_file(self, *_args: object, **_kwargs: object) -> None:
            forbidden_download()

    with pytest.MonkeyPatch.context() as patcher:
        patcher.setattr(cli, "JimakuClient", FixtureAPI)
        patcher.setattr(search, "download", forbidden_download)
        if mode.startswith("choose"):
            labels = ["Alpha 別の作品", "Beta 葬送のフリーレン", "Gamma 日本語"]
            options: tuple[str, ...] = ()
            filter_text = ""
            if mode == "choose-collision":
                labels = ["Show\n", r"Show\n"]
            elif mode == "choose-composed":
                labels[1], filter_text = COMPOSED, DECOMPOSED
            elif mode == "choose-decomposed":
                labels[1], filter_text = DECOMPOSED, COMPOSED
            elif mode == "choose-bulk":
                labels = [f"Release {index}" for index in range(BULK_ROWS)]
                options = ("--bind=ctrl-a:select-all",)
            try:
                _, result, _ = search.choose(
                    "Fixture choice",
                    [inline(label) for label in labels],
                    header="Choose a fixture",
                    footer="Esc cancel",
                    multi=mode in {"choose-multi", "choose-bulk"},
                    options=options,
                    filter_text=filter_text,
                )
            except typer.Abort:
                print("Aborted!", file=sys.stderr)
                raise SystemExit(1)
            print(json.dumps(result))
        else:
            cli.app(
                args=[
                    "search",
                    directory,
                    "--download" if mode == "cancel" else "--no-download",
                ],
                prog_name="jimaku",
            )


@dataclass(frozen=True)
class ChildCommand:
    environment: dict[str, str]
    videos: Path

    def command(self, mode: str) -> list[str]:
        return [sys.executable, str(Path(__file__).resolve()), mode, str(self.videos)]


def isolated_environment(tmp_path: Path) -> dict[str, str]:
    """A child's whole environment, with its own empty home under `tmp_path`.

    Nothing is inherited: no user credentials, config, color settings, fzf options,
    or shell hooks.
    """
    home = tmp_path / "home"
    home.mkdir()
    return {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "PATH": str(home),  # No system fzf: the picker must use the installed one.
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "JIMAKU_API_KEY": "fixture-api-key",
        "FZF_DEFAULT_OPTS": "",
        "FZF_DEFAULT_COMMAND": "",
    }


@pytest.fixture
def child_command(tmp_path: Path) -> ChildCommand:
    videos = tmp_path / "fixture API's 日本語 videos"
    videos.mkdir()
    (videos / "Show - 01.mkv").touch()
    return ChildCommand(isolated_environment(tmp_path), videos)


def stop_process(process: subprocess.Popen[bytes]) -> None:
    """Clean up the entire session, including fzf if its Python parent failed."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        _ = process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        _ = process.wait(timeout=2)


class TerminalSession:
    """Small PTY driver: finite waits, CPR replies, separate payload capture."""

    def __init__(
        self, command: list[str], environment: dict[str, str], cwd: Path
    ) -> None:
        try:
            master, slave = pty.openpty()
        except OSError as exc:
            if exc.errno not in {errno.ENOENT, errno.ENODEV, errno.ENOSYS, errno.EPERM}:
                raise
            pytest.skip(f"PTY unavailable: {exc}")
        self.master: int = master
        _ = fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 140, 0, 0))
        try:
            self.process: subprocess.Popen[bytes] = subprocess.Popen(
                command,
                stdin=slave,
                stdout=subprocess.PIPE,
                stderr=slave,
                env=environment,
                cwd=cwd,
                start_new_session=True,
            )
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        assert self.process.stdout is not None
        self.selector: selectors.BaseSelector = selectors.DefaultSelector()
        self.stdout_pipe: IO[bytes] = self.process.stdout
        _ = self.selector.register(self.master, selectors.EVENT_READ)
        _ = self.selector.register(self.stdout_pipe, selectors.EVENT_READ)
        self.terminal: bytearray = bytearray()
        self.stdout: bytearray = bytearray()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        if self.process.poll() is None:
            # Let search reap fzf on assertion failures before resorting to
            # killing the group; otherwise fzf could become an orphan zombie.
            try:
                _ = self.send(b"\x03")
                deadline = time.monotonic() + 1
                while self.process.poll() is None and time.monotonic() < deadline:
                    self.pump()
            except OSError:
                pass
        stop_process(self.process)
        self.selector.close()
        self.stdout_pipe.close()
        os.close(self.master)

    def pump(self, timeout: float = 0.05) -> None:
        for key, _ in self.selector.select(timeout):
            try:
                data = os.read(key.fd, 65536)
            except OSError as exc:
                if exc.errno != errno.EIO or key.fd != self.master:
                    raise
                data = b""  # Linux reports a closed PTY slave as EIO.
            if not data:
                _ = self.selector.unregister(key.fileobj)
                continue
            if key.fd != self.master:
                self.stdout.extend(data)
            else:
                requests_before = self.terminal.count(b"\x1b[6n")
                self.terminal.extend(data)
                requests = self.terminal.count(b"\x1b[6n") - requests_before
                if requests:
                    # fzf --height asks for the cursor position. A bare PTY is
                    # not a terminal emulator, so answer CPR, including split reads.
                    _ = os.write(self.master, b"\x1b[1;1R" * requests)

    def diagnostic(self) -> str:
        return (
            f"exit={self.process.poll()}, stdout={bytes(self.stdout)!r}\n"
            f"terminal={ANSI_CSI.sub(b'', bytes(self.terminal))[-6000:]!r}"
        )

    def wait_for(self, text: str, *, after: int = 0) -> None:
        deadline = time.monotonic() + TIMEOUT
        while text.encode() not in ANSI_CSI.sub(b"", bytes(self.terminal[after:])):
            assert time.monotonic() < deadline, (
                f"waiting for {text!r}\n{self.diagnostic()}"
            )
            assert self.process.poll() is None, self.diagnostic()
            self.pump()

    def send(self, keys: str | bytes) -> int:
        offset = len(self.terminal)
        _ = os.write(self.master, keys.encode() if isinstance(keys, str) else keys)
        return offset

    def next_picker(self, keys: bytes) -> int:
        """Send keys that open another picker; return where its output starts.

        The current picker can still redraw after the keys are sent.
        """
        offset = self.send(keys)
        self.wait_for(FZF_STARTED.decode(), after=offset)
        return self.terminal.index(FZF_STARTED, offset)

    def query(self, text: str, total: int) -> None:
        # A pending frame for the previous query can also say 1/N. First force
        # an unmatched query, then wait for the new query's 0/N -> 1/N transition.
        offset = self.send(b"\x15__fixture_no_match__")
        self.wait_for(f"0/{total}", after=offset)
        offset = self.send(b"\x15" + text.encode())
        self.wait_for(f"1/{total}", after=offset)

    def finish(self) -> int:
        deadline = time.monotonic() + TIMEOUT
        while self.process.poll() is None or self.selector.get_map():
            assert time.monotonic() < deadline, self.diagnostic()
            self.pump()
        return self.process.wait(timeout=1)


def start_session(child: ChildCommand, mode: str) -> TerminalSession:
    return TerminalSession(child.command(mode), child.environment, child.videos.parent)


def test_choose_filters_japanese_and_returns_original_single_index(
    child_command: ChildCommand,
) -> None:
    with start_session(child_command, "choose") as session:
        session.wait_for("3/3")
        session.query("フリーレン", 3)
        assert session.stdout == b"", session.diagnostic()
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
        assert session.stdout == b"[1]\n", session.diagnostic()
        assert session.terminal.count(FZF_STARTED) == 1
        assert b"Fixture choice:" in session.terminal
        assert "葬送のフリーレン".encode() in session.terminal


@pytest.mark.parametrize("mode", ["choose-composed", "choose-decomposed"])
def test_choose_matches_composed_and_decomposed_japanese(
    child_command: ChildCommand, mode: str
) -> None:
    # Each label is filtered by its other Unicode form. The filter is preset because
    # typing the decomposed form briefly stops matching, before its second dakuten.
    with start_session(child_command, mode) as session:
        session.wait_for("1/3")
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
        assert session.stdout == b"[1]\n", session.diagnostic()


def test_choose_multi_returns_mark_order_not_input_order(
    child_command: ChildCommand,
) -> None:
    with start_session(child_command, "choose-multi") as session:
        session.wait_for("3/3")
        for count, label in enumerate(("Gamma", "Alpha", "Beta"), 1):
            session.query(label, 3)
            offset = session.send(b"\t")
            session.wait_for(f"({count})", after=offset)
            assert session.stdout == b"", session.diagnostic()
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
        assert session.stdout == b"[2, 0, 1]\n", session.diagnostic()
        assert session.terminal.count(FZF_STARTED) == 1


def test_identical_escaped_labels_keep_distinct_indices(
    child_command: ChildCommand,
) -> None:
    with start_session(child_command, "choose-collision") as session:
        session.wait_for("2/2")
        # Both labels display as Show\\n; move to the second without searching.
        _ = session.send(b"\x1b[B\r")
        assert session.finish() == 0, session.diagnostic()
        assert session.stdout == b"[1]\n", session.diagnostic()


def test_large_multi_selection_does_not_fill_the_result_pipe(
    child_command: ChildCommand,
) -> None:
    with start_session(child_command, "choose-bulk") as session:
        session.wait_for(f"{BULK_ROWS}/{BULK_ROWS}")
        offset = session.send(b"\x01")
        session.wait_for(f"({BULK_ROWS})", after=offset)
        assert session.stdout == b"", session.diagnostic()
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
        # Mark order has its own test.
        indices = session.stdout.decode().strip("[]\n").split(", ")
        assert sorted(indices, key=int) == [str(index) for index in range(BULK_ROWS)]


def test_choose_multi_enter_without_marks_selects_current_row(
    child_command: ChildCommand,
) -> None:
    with start_session(child_command, "choose-multi") as session:
        session.wait_for("3/3")
        session.query("フリーレン", 3)
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
        assert session.stdout == b"[1]\n", session.diagnostic()
        assert session.terminal.count(FZF_STARTED) == 1


@pytest.mark.parametrize("mode", ["choose", "choose-multi"])
@pytest.mark.parametrize(
    "key", [b"\x1b", b"\x03", b"\x04"], ids=["esc", "ctrl-c", "eof"]
)
def test_choose_cancellation_emits_no_selection(
    child_command: ChildCommand,
    mode: str,
    key: bytes,
) -> None:
    with start_session(child_command, mode) as session:
        session.wait_for("3/3")
        # In fzf's raw terminal, Ctrl-D on an empty query is delete-char/eof.
        _ = session.send(key)
        assert session.finish() == 1, session.diagnostic()
        assert session.stdout == b"", session.diagnostic()
        assert b"Aborted" in session.terminal
        assert b"Traceback" not in session.terminal
        assert session.terminal.count(FZF_STARTED) == 1


def api_calls(session: TerminalSession) -> list[str]:
    return re.findall(r"\[fixture API\] ([^\r\n]+)", session.terminal.decode())


def select_fixture_entry(session: TerminalSession) -> None:
    session.wait_for("2/2")
    session.query("フリーレン", 2)
    assert session.stdout == b"", session.diagnostic()
    _ = session.send(b"\r")
    session.wait_for("3/3")
    assert session.stdout == b"", session.diagnostic()


@pytest.mark.parametrize(
    "env_options",
    [
        {},
        {
            "JIMAKU_SEARCH_ALL": "true",
            "JIMAKU_SEARCH_DOWNLOAD": "true",
            "JIMAKU_SEARCH_RENAME": "false",
        },
    ],
)
def test_search_fixture_api_emits_only_complete_command_in_mark_order(
    child_command: ChildCommand,
    env_options: dict[str, str],
) -> None:
    child_command.environment.update(env_options)
    with start_session(child_command, "search") as session:
        select_fixture_entry(session)
        # Mix Shift-Tab and Tab; order must be Gamma, Alpha, not listing order.
        for count, (label, key) in enumerate(
            (("Gamma", b"\x1b[Z"), ("Alpha", b"\t")), 1
        ):
            session.query(label, 3)
            offset = session.send(key)
            session.wait_for(f"({count})", after=offset)
            assert session.stdout == b"", session.diagnostic()
        # Enter still accepts marks hidden by an unmatched filter.
        offset = session.send("xyz")
        session.wait_for("0/3", after=offset)
        _ = session.send(b"\r")
        assert session.finish() == 0, session.diagnostic()
        expected = [
            "jimaku",
            "download",
            str(child_command.videos.resolve()),
            "--id",
            "99",
            "--release",
            "Gamma",
            "--release",
            "Alpha",
            "--format",
            "ass",
            "--format",
            "srt",
        ]
        if env_options:
            expected.append("--all")
        assert api_calls(session) == [
            "search_entries 'Show' anime=True",
            "search_entries 'Show' anime=False",
            "get_files 99",
        ]
        assert b"Searching for" not in session.terminal
        assert b"Subtitles for" not in session.terminal
        assert session.stdout.endswith(b"\n") and session.stdout.count(b"\n") == 1
        assert shlex.split(session.stdout.decode()) == expected
        assert session.terminal.count(FZF_STARTED) == 2
        assert b"[fixture API] get_files 99" in session.terminal
        assert b"Entry:" in session.terminal
        assert b"Subtitle release:" in session.terminal
        assert list(child_command.videos.iterdir()) == [
            child_command.videos / "Show - 01.mkv"
        ]


@pytest.mark.parametrize("route", ["no-title", "miss", "ctrl-r", "ctrl-r-no-match"])
def test_catalog_order_filtering_and_movie_selection(
    child_command: ChildCommand, route: str
) -> None:
    if route == "no-title":
        _ = (child_command.videos / "Show - 01.mkv").rename(
            child_command.videos / "[HYSUB][Hidan no Aria][01][JP].mkv"
        )
    with start_session(child_command, route) as session:
        offset = 0
        if route.startswith("ctrl-r"):
            session.wait_for("Ctrl-R: all entries")
            offset = session.send("anime" if route == "ctrl-r" else "xyz")
            session.wait_for("1/2" if route == "ctrl-r" else "0/2", after=offset)
            offset = session.next_picker(b"\x12")
        session.wait_for("All entries", after=offset)
        session.wait_for("Enter: select / Esc: cancel", after=offset)

        # The catalog starts unfiltered and clearing a filter restores the same
        # order, including anime first among the three identically named entries.
        for attempt in range(2):
            if attempt:
                offset = session.send("xyz")
                session.wait_for("0/5", after=offset)
                offset = session.send(b"\x15")
            session.wait_for("5/5", after=offset)
            session.wait_for("Zulu", after=offset)
            frame = ANSI_CSI.sub(b"", bytes(session.terminal[offset:]))
            assert b"Ctrl-R" not in frame
            assert re.findall(rb"\((\d+)\)", frame)[:5] == [
                b"42",
                b"1337",
                b"4450",
                b"5728",
                b"99",
            ], session.diagnostic()

        # With no matches, Enter does nothing and Ctrl-R leaves the typo
        # in place. Backspacing the last letter should find only the film.
        offset = session.send("moviex")
        session.wait_for("0/5", after=offset)
        offset = session.send(b"\r\x12\x7f")
        session.wait_for("1/5", after=offset)
        session.wait_for("Entry: movie", after=offset)
        session.wait_for("(5728)", after=offset)
        offset = session.send(b"\x12\r")
        session.wait_for("Subtitle release:", after=offset)
        session.wait_for("Ao Haru Ride", after=offset)
        _ = session.send(b"\x18")
        assert session.finish() == 0, session.diagnostic()
        assert shlex.split(session.stdout.decode()) == [
            "jimaku",
            "download",
            str(child_command.videos.resolve()),
            "--id",
            "5728",
        ]
        queries = [""] if route == "no-title" else ["Show", ""]
        assert api_calls(session) == [
            *(
                f"search_entries {query!r} anime={anime}"
                for query in queries
                for anime in (True, False)
            ),
            "get_files 5728",
        ]
        assert session.terminal.count(FZF_STARTED) == (
            3 if route.startswith("ctrl-r") else 2
        )


@pytest.mark.parametrize("catalog", [False, True])
def test_esc_restores_entry_filter_and_allows_switching_entries(
    child_command: ChildCommand, catalog: bool
) -> None:
    with start_session(child_command, "miss" if catalog else "search") as session:
        total = 5 if catalog else 2
        query = "Ride anime" if catalog else "live action"
        session.wait_for(f"{total}/{total}")
        session.query(query, total)
        offset = session.send(b"\r")
        session.wait_for("3/3", after=offset)
        session.query("Gamma", 3)
        offset = session.send(b"\t")
        session.wait_for("(1)", after=offset)
        offset = session.send(b"\x1b")
        session.wait_for(f"Entry: {query}", after=offset)
        session.wait_for(f"1/{total}", after=offset)
        session.wait_for("(1337)" if catalog else "(42)", after=offset)
        session.query("movie" if catalog else "anime", total)
        offset = session.send(b"\r")
        session.wait_for("5/5 (0)" if catalog else "3/3 (0)", after=offset)
        session.query("Alpha", 5 if catalog else 3)
        # Ctrl-R has no binding in a release picker either.
        _ = session.send(b"\x12\r")
        assert session.finish() == 0, session.diagnostic()
        assert shlex.split(session.stdout.decode()) == [
            "jimaku",
            "download",
            str(child_command.videos.resolve()),
            "--id",
            "5728" if catalog else "99",
            "--release",
            "Alpha",
            "--format",
            "srt",
        ]
        assert session.stdout.count(b"\n") == 1
        assert session.terminal.count(FZF_STARTED) == 4
        assert api_calls(session) == [
            "search_entries 'Show' anime=True",
            "search_entries 'Show' anime=False",
            *(
                ["search_entries '' anime=True", "search_entries '' anime=False"]
                if catalog
                else []
            ),
            "get_files 1337" if catalog else "get_files 42",
            "get_files 5728" if catalog else "get_files 99",
        ]


def test_resize_preserves_filter_highlight_and_long_title_suffix(
    child_command: ChildCommand,
) -> None:
    with start_session(child_command, "resize") as session:
        session.wait_for("3/3")
        offset = session.send("Long")
        session.wait_for("2/3", after=offset)
        offset = session.send(b"\x1b[B")
        session.wait_for("(5728)", after=offset)
        for columns in (40, 120):
            offset = len(session.terminal)
            termios.tcsetwinsize(session.master, (32, columns))
            session.wait_for("Entry: Long", after=offset)
            session.wait_for("2/3", after=offset)
            session.wait_for("… (live action movie) (5728)", after=offset)
        assert session.terminal.count(FZF_STARTED) == 1
        offset = session.send(b"\r")
        session.wait_for("Subtitle release:", after=offset)
        _ = session.send(b"\x18")
        assert session.finish() == 0, session.diagnostic()
        assert api_calls(session)[-1] == "get_files 5728"
        assert shlex.split(session.stdout.decode())[-2:] == ["--id", "5728"]


def test_enter_ignores_unmatched_filters_and_shows_footers(
    child_command: ChildCommand,
) -> None:
    (child_command.videos / "Show - 02.mkv").touch()
    with start_session(child_command, "search") as session:
        session.wait_for("Enter: select / Esc: cancel")
        session.wait_for("Ctrl-R: all entries")
        offset = session.send("xyz")
        session.wait_for("0/2", after=offset)
        offset = session.send(b"\r\x15")
        session.wait_for("2/2", after=offset)
        offset = session.next_picker(b"\x12")
        session.wait_for("All entries", after=offset)
        session.wait_for("Enter: select / Esc: cancel", after=offset)
        assert b"Ctrl-R" not in session.terminal[offset:]
        offset = session.send("xyz")
        session.wait_for("0/5", after=offset)
        offset = session.send(b"\r\x15")
        session.wait_for("5/5", after=offset)
        offset = session.send(b"\r")
        session.wait_for("E01 - alpha", after=offset)
        session.wait_for("Enter: select / Tab: select multiple", after=offset)
        session.wait_for("Esc: back / Ctrl-X: finish (any release)", after=offset)
        offset = session.send("xyz")
        session.wait_for("0/3", after=offset)
        offset = session.send(b"\r\x15")
        session.wait_for("3/3", after=offset)
        offset = session.send(b"\t\t")
        session.wait_for("(2)", after=offset)
        offset = session.send(b"\r")
        session.wait_for("E02 - alpha", after=offset)
        session.wait_for("Enter: select / Tab: select multiple", after=offset)
        session.wait_for("Esc: back / Ctrl-X: finish (Alpha -> Beta)", after=offset)
        _ = session.send(b"\x18")
        assert session.finish() == 0, session.diagnostic()
        assert session.terminal.count(FZF_STARTED) == 4
        assert shlex.split(session.stdout.decode())[-8:] == [
            "--id",
            "42",
            "--release",
            "Alpha",
            "--release",
            "Beta",
            "--format",
            "srt",
        ]


@pytest.mark.parametrize("backtrack", [False, True])
def test_first_prompt_ctrl_x_ignores_marks_and_unmatched_filter(
    child_command: ChildCommand, backtrack: bool
) -> None:
    for episode in (2, 7):
        (child_command.videos / f"Show - {episode:02}.mkv").touch()
    with start_session(child_command, "search") as session:
        select_fixture_entry(session)
        if backtrack:
            for key, episode in ((b"\r", 2), (b"\r", 7), (b"\x1b", 2), (b"\x1b", 1)):
                if key == b"\x1b":
                    offset = session.send("xyz")
                    session.wait_for("0/1", after=offset)
                offset = session.send(key)
                session.wait_for(f"E{episode:02} - 葬送のフリーレン", after=offset)
                session.wait_for("(0)", after=offset)
            session.wait_for("Esc: back / Ctrl-X: finish (any release)", after=offset)
        else:
            offset = session.send(b"\t")
            session.wait_for("(1)", after=offset)
        offset = session.send("xyz")
        session.wait_for("0/3", after=offset)
        _ = session.send(b"\x18")
        assert session.finish() == 0, session.diagnostic()
        assert shlex.split(session.stdout.decode()) == [
            "jimaku",
            "download",
            str(child_command.videos.resolve()),
            "--id",
            "99",
        ]
        assert session.terminal.count(FZF_STARTED) == (6 if backtrack else 2)
        assert api_calls(session) == [
            "search_entries 'Show' anime=True",
            "search_entries 'Show' anime=False",
            "get_files 99",
        ]


def test_search_ctrl_x_finishes_with_earlier_releases(
    child_command: ChildCommand,
) -> None:
    (child_command.videos / "Show - 02.mkv").touch()
    with start_session(child_command, "search") as session:
        select_fixture_entry(session)
        session.query("Gamma", 3)
        offset = session.send(b"\r")
        # Episode 2 lists only Delta, which Gamma does not match.
        session.wait_for("1/1", after=offset)
        offset = session.send(b"\t")
        session.wait_for("(1)", after=offset)
        offset = session.send("xyz")
        session.wait_for("0/1", after=offset)
        _ = session.send(b"\x18")
        assert session.finish() == 0, session.diagnostic()
        # The marked Delta is ignored; only releases from earlier prompts remain.
        assert shlex.split(session.stdout.decode()) == [
            "jimaku",
            "download",
            str(child_command.videos.resolve()),
            "--id",
            "99",
            "--release",
            "Gamma",
            "--format",
            "ass",
        ]
        assert session.stdout.count(b"\n") == 1
        assert session.terminal.count(FZF_STARTED) == 3


@pytest.mark.parametrize(
    "stage, key",
    [
        pytest.param(stage, key, id=f"{name}-{stage}")
        for stage in ("entry", "catalog", "release", "later-release")
        for name, key in (("esc", b"\x1b"), ("ctrl-c", b"\x03"), ("eof", b"\x04"))
        # Esc goes back one step in a release picker.
        if name != "esc" or stage in {"entry", "catalog"}
    ],
)
def test_search_fixture_api_cancellation_has_no_partial_command(
    child_command: ChildCommand,
    stage: str,
    key: bytes,
) -> None:
    if stage == "later-release":
        (child_command.videos / "Show - 02.mkv").touch()
    with start_session(child_command, "cancel") as session:
        if stage in {"entry", "catalog"}:
            session.wait_for("2/2")
            if stage == "catalog":
                offset = session.send(b"\x12")
                session.wait_for("5/5", after=offset)
        else:
            select_fixture_entry(session)
            session.query("Gamma", 3)
            offset = session.send(b"\t")
            session.wait_for("(1)", after=offset)
            if stage == "later-release":
                # A release has already been accepted for an earlier episode.
                _ = session.send(b"\r")
                session.wait_for("1/1")
                assert b"[fixture API] get_files 99" in session.terminal
            else:
                offset = session.send(b"\x15")
                session.wait_for("3/3", after=offset)
        assert session.stdout == b"", session.diagnostic()
        _ = session.send(key)
        assert session.finish() == 1, session.diagnostic()
        assert session.stdout == b"", session.diagnostic()
        assert b"Aborted" in session.terminal
        assert b"Traceback" not in session.terminal
        expected_choosers = {"entry": 1, "catalog": 2, "release": 2, "later-release": 3}
        assert session.terminal.count(FZF_STARTED) == expected_choosers[stage]
        assert all(path.suffix == ".mkv" for path in child_command.videos.iterdir())


def test_pty_cleanup_reaps_fzf_after_a_test_failure(
    child_command: ChildCommand,
) -> None:
    session = start_session(child_command, "choose")
    with pytest.raises(RuntimeError, match="intentional cleanup probe"), session:
        session.wait_for("3/3")
        raise RuntimeError("intentional cleanup probe")
    assert session.process.returncode == 1, session.diagnostic()
    # Even a defunct fzf would keep this process group present until reaped.
    with pytest.raises(ProcessLookupError):
        os.killpg(session.process.pid, 0)


def test_search_fixture_api_without_controlling_tty_fails_cleanly(
    child_command: ChildCommand,
) -> None:
    # setsid + /dev/null stdin and pipes means even /dev/tty is unavailable.
    with subprocess.Popen(
        child_command.command("search"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_command.environment,
        cwd=child_command.videos.parent,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=TIMEOUT)
        finally:
            stop_process(process)
        assert process.returncode == 1, stderr.decode(errors="replace")
        assert stdout == b""
        assert any(
            message in stderr.lower()
            for message in (b"tty", b"terminal", b"inappropriate ioctl")
        ), stderr
        assert b"Traceback" not in stderr
        assert list(child_command.videos.iterdir()) == [
            child_command.videos / "Show - 01.mkv"
        ]


if __name__ == "__main__":
    child_main(sys.argv[1], sys.argv[2])
