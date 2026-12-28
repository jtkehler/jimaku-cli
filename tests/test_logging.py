"""Download visibility, stderr-only reporting, and verbosity-independent outcomes."""

from __future__ import annotations

import logging
import os
import socket
import sys
from importlib.metadata import distribution, version
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from requests.adapters import HTTPAdapter
from typer.testing import CliRunner, Result

from jimaku_cli import cli, postprocess
from jimaku_cli.api import Entry, EntryFlags, FileEntry, JimakuError
from jimaku_cli.download import app
from jimaku_cli.output import LOGGED
from jimaku_cli.search import app as search_app

from .helpers import raised, state

runner = CliRunner()

SUBTITLE_BODY = "1\n00:00:01,000 --> 00:00:02,000\n(shinko) ohayou\n"
SIGNED = "/files/sub.srt?X-Signature=SECRETSIG"
NATIVE_BAR = "native progress bar"
VERBOSITIES = [(), ("-q",), ("-v",)]


def video_name(episode: int) -> str:
    return f"[Group] Show - {episode:02d} [1080p].mkv"


def subtitle_name(episode: int) -> str:
    return f"[Group] Show - {episode:02d} [1080p].ja.srt"


def remote(episode: int) -> FileEntry:
    return named(subtitle_name(episode))


def named(name: str) -> FileEntry:
    return FileEntry(
        url="https://example.invalid/subtitle",
        name=name,
        size=len(SUBTITLE_BODY),
        last_modified="2024-01-01T00:00:00Z",
    )


def header(directory: Path, entry: str = "Show") -> str:
    return f"{entry} (https://jimaku.cc/entry/1) -> {directory.name}/"


def row(outcome: str, subject: int | str, detail: str) -> str:
    """A row as the report prints it; an int subject is an episode number."""
    if isinstance(subject, int):
        subject = f"E{subject:02d}"
    return f"  {outcome:<10}  {subject}  {detail}"


def timeout() -> Exception:
    """A connect timeout as requests raises it, the signed URL in its message."""
    return raised(requests.ConnectTimeout(SIGNED), TimeoutError("timed out"))


def refused() -> Exception:
    return raised(requests.ConnectionError(SIGNED), socket.gaierror("no such host"))


class StubClient:
    """Stands in for JimakuClient over a canned listing.

    `listing` is the entry's whole file listing, or an exception `get_files`
    should raise. `download_errors` maps a destination filename to the failure
    its transfer should raise.
    """

    api_key = "fixture-key"
    entry_name = "Show"
    entry_flags = EntryFlags()

    def __init__(
        self,
        listing: list[FileEntry] | Exception | None = None,
        download_errors: dict[str, Exception] | None = None,
    ) -> None:
        self.listing = [] if listing is None else listing
        self.download_errors = download_errors or {}
        self.downloaded: list[Path] = []

    def get_entry(self, entry_id: int) -> Entry:
        return Entry(
            entry_id, self.entry_name, "2026-01-01T00:00:00Z", self.entry_flags
        )

    def get_files(self, entry_id: int) -> list[FileEntry]:
        if isinstance(self.listing, Exception):
            raise self.listing
        return self.listing

    def download_file(self, url: str, dest: Path) -> None:
        error = self.download_errors.get(dest.name)
        if error is not None:
            raise error
        dest.write_text(SUBTITLE_BODY, encoding="utf-8")
        self.downloaded.append(dest)


class LoggingClient(StubClient):
    """Logs the way the real client does, so diagnostics have something to show."""

    def get_files(self, entry_id: int) -> list[FileEntry]:
        logging.getLogger("jimaku_cli.api").debug("listing fixture")
        return super().get_files(entry_id)


@pytest.fixture
def library(tmp_path: Path):
    """Build a directory of empty video files for the given episode numbers."""

    def build(*episodes: int) -> Path:
        for episode in episodes:
            (tmp_path / video_name(episode)).write_bytes(b"")
        return tmp_path

    return build


def invoke(client: StubClient, *args: str, key: str = "fixture-key") -> Result:
    """Invoke the root command, which is what starts logging, against a stub client."""
    with patch.object(cli, "JimakuClient", lambda **kwargs: client):
        return runner.invoke(
            cli.app,
            list(args),
            env={"JIMAKU_API_KEY": key},
            catch_exceptions=False,
        )


def run(
    directory: Path,
    client: StubClient,
    *args: str,
    release: str = "re:.",
    sync: bool = False,
) -> Result:
    """Invoke `download` against a stub with explicit release and handling options."""
    return invoke(
        client,
        "download",
        "--id",
        "1",
        str(directory),
        "--release",
        release,
        "--no-rename",
        "--no-overwrite",
        "--sync" if sync else "--no-sync",
        *args,
    )


def logging_state() -> tuple[int, list[logging.Handler], list[int]]:
    """Root's level and handlers, and the levels of the namespaces diagnostics own."""
    root = logging.getLogger()
    return (
        root.level,
        root.handlers[:],
        [logging.getLogger(name).level for name in LOGGED],
    )


def fill(template: list[str], directory: Path, flag: str = "") -> list[str]:
    """Substitute a command line's FLAG and DIR placeholders."""
    return [{"FLAG": flag, "DIR": str(directory)}.get(arg, arg) for arg in template]


def _raising(error: Exception):
    """A postprocessing step that always fails with `error`."""

    def step(*args, **kwargs):
        raise error

    return step


@pytest.fixture
def alignment_backend(monkeypatch):
    """Replace ffsubsync with a backend that logs and draws its own progress bar."""

    def install(*, succeeds=True, log="raw alignment detail"):
        monkeypatch.setattr("shutil.which", lambda _: "ffmpeg")

        class Parser:
            def parse_args(self, arguments):
                return Path(arguments[arguments.index("-o") + 1])

        def backend(destination):
            logging.getLogger("ffsubsync").info(log)
            # ffsubsync's tqdm bar is written straight to stderr.
            print(NATIVE_BAR, file=sys.stderr)
            destination.write_text("synced")
            return {
                "sync_was_successful": succeeds,
                "offset_seconds": 1.204,
                "framerate_scale_factor": 1.0,
            }

        monkeypatch.setattr(
            postprocess,
            "_load_ffsubsync",
            lambda: (SimpleNamespace(run=backend), Parser),
        )

    return install


# What a run looks like: the scenarios of the output design, at each verbosity.


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_a_run_prints_a_header_a_row_per_operation_and_a_tally(library, flags):
    directory = library(1, 2, 3, 13)
    (directory / subtitle_name(3)).write_text(SUBTITLE_BODY, encoding="utf-8")

    client = StubClient([remote(1), remote(2), remote(3)])

    result = run(directory, client, *flags)

    hidden_when_quiet = [
        row("skipped", 3, subtitle_name(3)),
        row("missing", 13, "no subtitles"),
    ]
    assert result.stderr.splitlines() == [
        header(directory),
        row("downloaded", 1, subtitle_name(1)),
        row("downloaded", 2, subtitle_name(2)),
        *([] if flags == ("-q",) else hidden_when_quiet),
        "",
        "2 downloaded, 1 skipped, 1 missing",
    ]
    assert result.stdout == ""
    assert result.exit_code == 0
    # Verbosity never changes which files are written.
    assert client.downloaded == [
        directory / subtitle_name(1),
        directory / subtitle_name(2),
    ]


def test_rows_are_the_documented_shape(library):
    directory = library(1, 13)

    result = run(directory, StubClient([remote(1)]))

    assert result.stderr == (
        f"Show (https://jimaku.cc/entry/1) -> {directory.name}/\n"
        "  downloaded  E01  [Group] Show - 01 [1080p].ja.srt\n"
        "  missing     E13  no subtitles\n"
        "\n"
        "1 downloaded, 1 missing\n"
    )


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_alignment_is_its_own_row_under_its_download(library, alignment_backend, flags):
    alignment_backend()
    directory = library(1)

    result = run(directory, StubClient([remote(1)]), *flags, sync=True)

    assert result.stderr.splitlines() == [
        header(directory),
        row("downloaded", 1, subtitle_name(1)),
        *(["INFO ffsubsync: raw alignment detail"] if flags == ("-v",) else []),
        row("synced", 1, "offset +1.204s, scale 1.000"),
        "",
        "1 downloaded, 1 synced",
    ]
    assert result.stdout == ""
    assert result.exit_code == 0
    assert (directory / subtitle_name(1)).read_text() == "synced"


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_a_failure_puts_the_reason_first_and_keeps_the_remote_name(
    library, alignment_backend, flags
):
    alignment_backend(succeeds=False)
    directory = library(4, 5, 6)
    client = StubClient(
        [remote(4), remote(5), remote(6)],
        download_errors={
            subtitle_name(4): timeout(),
            subtitle_name(5): JimakuError(503, f"see https://jimaku.cc{SIGNED}"),
        },
    )

    result = run(directory, client, *flags, sync=True)

    expected = [
        header(directory),
        row("failed", 4, f"timed out: {subtitle_name(4)}"),
        row("failed", 5, f"HTTP 503: {subtitle_name(5)}"),
        row("downloaded", 6, subtitle_name(6)),
        row("failed", 6, f"alignment failed (AlignError): {subtitle_name(6)}"),
        "",
        "1 downloaded, 3 failed",
    ]
    lines = result.stderr.splitlines()
    if flags == ("-v",):
        # Logs are added between the rows; no row changes.
        assert [line for line in lines if line in expected] == expected
        assert (
            f"DEBUG jimaku_cli.download: Download failed for {subtitle_name(4)}: "
            "ConnectTimeout <- TimeoutError"
        ) in lines
        assert (
            f"DEBUG jimaku_cli.download: Download failed for {subtitle_name(5)}: JimakuError"
        ) in lines
    else:
        assert lines == expected
    assert "SECRETSIG" not in result.stderr
    assert result.exit_code == 1
    assert (directory / subtitle_name(6)).read_text() == SUBTITLE_BODY


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_a_numberless_video_is_named_by_its_own_filename(tmp_path, flags):
    (tmp_path / "Kimi no Na wa (2016).mkv").write_bytes(b"")
    client = StubClient([named("[Group] Kimi no Na wa (BD 1080p).srt")])

    result = run(tmp_path, client, *flags)

    assert result.stderr.splitlines() == [
        header(tmp_path),
        "  downloaded  Kimi no Na wa (2016).mkv  [Group] Kimi no Na wa (BD 1080p).srt",
        "",
        "1 downloaded",
    ]


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_a_listing_failure_after_the_header_ends_the_run_without_a_tally(
    library, flags
):
    directory = library(1, 2)

    result = run(directory, StubClient(JimakuError(401, "Unauthorized")), *flags)

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        # A quiet run has shown no row, so it has printed no header either.
        *([] if flags == ("-q",) else [header(directory)]),
        "error: could not retrieve files for entry 1: HTTP 401",
        *(
            ["DEBUG jimaku_cli.download: Listing failed for entry 1: JimakuError"]
            if flags == ("-v",)
            else []
        ),
    ]
    assert not (directory / subtitle_name(1)).exists()


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_an_entry_that_cannot_be_fetched_prints_no_header(library, flags):
    class NoEntry(StubClient):
        def get_entry(self, entry_id):
            raise JimakuError(404, "Entry not found")

    result = run(library(1), NoEntry([remote(1)]), *flags)

    assert result.exit_code == 1
    assert result.stderr.splitlines()[0] == (
        "error: could not retrieve files for entry 1: HTTP 404"
    )
    assert "https://jimaku.cc/entry/1" not in result.stderr
    assert "Entry not found" not in result.stderr


@pytest.mark.parametrize("quiet", [False, True])
def test_a_default_run_prints_its_header_before_requesting_the_listing(library, quiet):
    class AnnouncedListing(StubClient):
        def get_files(self, entry_id):
            print("<listing requested>", file=sys.stderr)
            return super().get_files(entry_id)

    directory = library(1)

    result = run(directory, AnnouncedListing([remote(1)]), *(["-q"] if quiet else []))

    first, second = header(directory), "<listing requested>"
    # A quiet run waits for its first shown row, so a run with none stays silent.
    assert result.stderr.splitlines()[:2] == (
        [second, first] if quiet else [first, second]
    )


@pytest.mark.parametrize(
    "listing, release, detail",
    [
        ([], ["--release", "Group"], "no subtitles"),
        ([], [], "no subtitles"),
        # Archives and stray uploads are not subtitles the release list could match.
        (["[Other] Show - 01.zip"], ["--release", "Group"], "no subtitles"),
        (
            ["[Other] Show - 01.srt"],
            ["--release", "Group"],
            "no subtitles match --release or --format",
        ),
        (["[Other] Show - 01.zip"], [], "no subtitles"),
    ],
)
def test_a_missing_row_says_whether_the_release_list_is_why(
    library, listing, release, detail
):
    directory = library(1)
    client = StubClient([named(name) for name in listing])

    result = invoke(client, "download", "--id", "1", str(directory), *release)

    assert result.exit_code == 0
    assert result.stderr.splitlines() == [
        header(directory),
        row("missing", 1, detail),
        "",
        "1 missing",
    ]


@pytest.mark.parametrize("movie", [False, True])
def test_saved_sdh_selection_reports_an_unmatched_release(
    tmp_path: Path, movie: bool
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = StubClient([named("Show.S01E01.1080p.AMZN.WEB-DL.ja[sdh].srt")])
    client.entry_flags = EntryFlags(movie=movie)

    result = run(tmp_path, client, release="sdh")

    assert result.exit_code == 0, result.stderr
    assert "no subtitles match --release or --format" in result.stderr
    assert not client.downloaded


@pytest.mark.parametrize(
    "pattern, expected",
    [
        ("ＡＢＣ", ["abc", "ＡＢＣ"]),
        ("abc", ["abc", "ＡＢＣ"]),
        ("re:ＡＢＣ", ["ＡＢＣ"]),
        ("re:ABC", ["abc"]),
    ],
)
def test_release_normalizes_plain_names_only(
    tmp_path: Path, pattern: str, expected: list[str]
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = StubClient([named("[abc] Show - 01.srt"), named("[ＡＢＣ] Show - 01.srt")])

    result = run(tmp_path, client, "--all", release=pattern)

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [
        tmp_path / f"[{group}] Show - 01.srt" for group in expected
    ]


# What must never be printed.


@pytest.mark.parametrize("flags", VERBOSITIES)
@pytest.mark.parametrize(
    "error, words, chain",
    [
        (timeout, "timed out", "ConnectTimeout <- TimeoutError"),
        (refused, "connection failed", "ConnectionError <- gaierror"),
    ],
)
def test_a_network_failure_never_prints_its_message(
    library, flags, error, words, chain
):
    directory = library(1)
    client = StubClient([remote(1)], download_errors={subtitle_name(1): error()})

    result = run(directory, client, *flags)

    assert result.exit_code == 1
    assert (
        row("failed", 1, f"{words}: {subtitle_name(1)}") in result.stderr.splitlines()
    )
    assert "SECRETSIG" not in result.stderr and "sub.srt" not in result.stderr
    # Verbose names the classes behind the failure instead of printing a traceback,
    # whose frames are all in requests and whose last line is the unsafe message.
    assert (chain in result.stderr) == (flags == ("-v",))
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_a_listing_network_failure_never_prints_its_message(library, flags):
    result = run(library(1), StubClient(refused()), *flags)

    assert result.exit_code == 1
    assert (
        "error: could not retrieve files for entry 1: connection failed"
        in result.stderr.splitlines()
    )
    assert "SECRETSIG" not in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("flags", VERBOSITIES)
@pytest.mark.parametrize("command", ["download", "search"])
def test_a_malformed_api_key_is_never_printed(library, monkeypatch, command, flags):
    """requests quotes a header value it rejects, and the key is a header value."""
    for name in tuple(os.environ):
        if name.startswith("JIMAKU_SEARCH_"):
            monkeypatch.delenv(name)
    # The real client: the header is rejected before anything is sent.
    monkeypatch.setattr(HTTPAdapter, "send", _raising(AssertionError("no network")))
    arguments = [command, str(library(1)), *flags]
    if command == "download":
        arguments += ["--id", "1"]

    result = runner.invoke(
        cli.app,
        arguments,
        env={"JIMAKU_API_KEY": " DUMMY_KEY_123"},
        catch_exceptions=False,
    )

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "DUMMY_KEY_123" not in result.stderr
    reason = (
        "could not retrieve files for entry 1"
        if command == "download"
        else "could not search entries"
    )
    assert f"error: {reason}: InvalidHeader" in result.stderr.splitlines()


def test_a_warning_from_another_library_stays_out_of_verbose_output(library):
    class NoisyClient(LoggingClient):
        def get_files(self, entry_id):
            logging.getLogger("urllib3.connectionpool").warning(
                "Failed to parse headers (url=%s)", f"https://jimaku.cc{SIGNED}"
            )
            return super().get_files(entry_id)

    result = run(library(1), NoisyClient([remote(1)]), "-v")

    assert result.exit_code == 0
    assert "DEBUG jimaku_cli.api: listing fixture" in result.stderr.splitlines()
    assert "SECRETSIG" not in result.stderr and "urllib3" not in result.stderr


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_control_characters_are_escaped_in_rows_and_logs(
    tmp_path, alignment_backend, flags
):
    alignment_backend(log="extracting speech from evil\x1b[31m.mkv")
    (tmp_path / "Kimi no Na wa\x1b[31m.mkv").write_bytes(b"")
    client = StubClient([named("evil\n\x1b[2J.srt")])
    client.entry_name = "Show\x1b[31m\r"

    result = run(tmp_path, client, *flags, sync=True)

    assert result.exit_code == 0, result.stderr
    assert "\x1b" not in result.stderr and "\r" not in result.stderr
    lines = result.stderr.splitlines()
    assert lines[0] == header(tmp_path, r"Show\x1b[31m\r")
    assert r"  downloaded  Kimi no Na wa\x1b[31m.mkv  evil\n\x1b[2J.srt" in lines
    assert (r"INFO ffsubsync: extracting speech from evil\x1b[31m.mkv" in lines) == (
        flags == ("-v",)
    )


# Outcomes, visibility and exit status.


@pytest.mark.parametrize("flag", ["-q", "--quiet"])
def test_a_skipped_subtitle_prints_nothing_when_quiet(library, flag):
    directory = library(1)
    (directory / subtitle_name(1)).write_text(SUBTITLE_BODY, encoding="utf-8")

    result = run(directory, StubClient([remote(1)]), flag)

    assert result.stderr == ""
    assert result.stdout == ""
    assert result.exit_code == 0


@pytest.mark.parametrize("flag", ["-q", "--quiet"])
def test_a_missing_episode_prints_nothing_when_quiet(library, flag):
    directory = library(1)

    result = run(directory, StubClient([]), flag)

    assert result.stderr == ""
    assert result.stdout == ""
    assert result.exit_code == 0


def test_default_reports_a_skipped_subtitle(library):
    directory = library(1)
    (directory / subtitle_name(1)).write_text(SUBTITLE_BODY, encoding="utf-8")

    result = run(directory, StubClient([remote(1)]))

    assert result.stderr.splitlines() == [
        header(directory),
        row("skipped", 1, subtitle_name(1)),
        "",
        "1 skipped",
    ]
    assert result.exit_code == 0


@pytest.mark.parametrize("name", ["A Silent Voice.mkv", "Show - OVA.mkv"])
def test_a_season_directory_does_not_make_a_numberless_video_an_episode(tmp_path, name):
    """GuessIt reads `Season 1` as a season; only the filename classifies a video."""
    directory = tmp_path / "Season 1"
    directory.mkdir()
    (directory / name).write_bytes(b"")

    result = run(directory, StubClient([remote(1)]))

    assert result.exit_code == 0, result.stderr
    assert (directory / subtitle_name(1)).exists()
    assert result.stderr.splitlines()[0] == header(directory)


@pytest.mark.parametrize(
    "name",
    [
        "[Okay-Subs] The Girl Who Leapt Through Time (2006) (BD 1080p) [97C1E39D].mkv",
        "[Erai-raws] Ginga Tokkyuu Milky Subway - Movie"
        + " [1080p NF WEBRip HEVC EAC3][MultiSub][8FD0FB43].mkv",
    ],
)
def test_a_movie_entry_takes_a_video_guessit_types_as_an_episode(
    tmp_path: Path, name: str
) -> None:
    """A bracketed group and a CRC are enough for GuessIt to call a name an episode."""
    _ = (tmp_path / name).write_bytes(b"")
    client = StubClient([named("Movie (BD 1080p).srt")])
    client.entry_flags = EntryFlags(anime=True, movie=True)

    result = run(tmp_path, client)

    assert result.stderr.splitlines() == [
        header(tmp_path),
        row("downloaded", name, "Movie (BD 1080p).srt"),
        "",
        "1 downloaded",
    ]
    assert result.exit_code == 0


def test_a_movie_entry_reads_no_episode_number_from_a_video(tmp_path: Path) -> None:
    _ = (tmp_path / "Pocket Monsters Movie 07.mkv").write_bytes(b"")
    client = StubClient([named("Pocket Monsters Movie 07.srt")])
    client.entry_flags = EntryFlags(anime=True, movie=True)

    result = run(tmp_path, client)

    assert result.stderr.splitlines()[1] == row(
        "downloaded", "Pocket Monsters Movie 07.mkv", "Pocket Monsters Movie 07.srt"
    )
    assert result.exit_code == 0


def test_a_name_anitopy_raises_on_does_not_abort_the_batch(tmp_path: Path) -> None:
    for name in ("Show Ep.mkv", video_name(1)):
        _ = (tmp_path / name).write_bytes(b"")

    result = run(tmp_path, StubClient())

    assert result.stderr.splitlines()[1:] == [
        row("missing", "Show Ep.mkv", "no subtitles"),
        row("missing", 1, "no subtitles"),
        "",
        "2 missing",
    ]
    assert result.exit_code == 0


def test_an_unreadable_episode_number_fails_outside_a_movie_entry(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "Show.S01.mkv").write_bytes(b"")

    result = run(tmp_path, StubClient([remote(1)]))

    assert result.stderr.splitlines()[1:] == [
        row("failed", "Show.S01.mkv", "could not determine an episode number"),
        "",
        "1 failed",
    ]
    assert result.exit_code == 1


def test_fullwidth_episode_names_match_and_preserve_raw_filenames(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "水曜日の情事 ＃01.mkv").write_bytes(b"")
    client = StubClient(
        [named("水曜日の情事 ＃01.srt"), named("水曜日の情事 ＃02.srt")]
    )

    result = run(tmp_path, client)

    assert result.stderr.splitlines() == [
        header(tmp_path),
        row("downloaded", 1, "水曜日の情事 ＃01.srt"),
        "",
        "1 downloaded",
    ]
    assert (tmp_path / "水曜日の情事 ＃01.srt").exists()
    assert not (tmp_path / "水曜日の情事 ＃02.srt").exists()
    assert not (tmp_path / "水曜日の情事 #01.srt").exists()
    assert result.exit_code == 0


def test_the_header_names_the_resolved_directory(library, monkeypatch):
    """The default directory is `.`, whose own name is empty."""
    directory = library(1)
    monkeypatch.chdir(directory)

    result = invoke(StubClient([remote(1)]), "download", "--id", "1")

    assert result.exit_code == 0, result.stderr
    assert result.stderr.splitlines()[0] == header(directory)


def test_windows_entry_point_keeps_directory_brackets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("Show [1]", "Show 1"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / video_name(1)).touch()
    client = StubClient([remote(1)])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    # CliRunner passes explicit args, bypassing Typer's Windows-only glob expansion.
    monkeypatch.setattr("typer.core.os", SimpleNamespace(name="nt", environ=os.environ))
    target = tmp_path / "Show [1]"
    monkeypatch.setattr(sys, "argv", ["jimaku", "download", str(target), "--id", "1"])
    entry_point = distribution("jimaku-cli").entry_points["jimaku"]
    with (
        patch.object(cli, "JimakuClient", return_value=client),
        pytest.raises(SystemExit) as result,
    ):
        entry_point.load()()

    assert result.value.code == 0
    assert client.downloaded == [target / subtitle_name(1)]


def test_root_download_ignores_search_preferences(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = library(1)
    files = [
        FileEntry(
            f"https://example.invalid/{name}",
            name,
            len(SUBTITLE_BODY),
            "2026-01-01T00:00:00Z",
        )
        for name in ("[A] Show - 01.ass", "[A] Show - 01.srt", "[B] Show - 01.srt")
    ]
    client = StubClient(files)
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv("JIMAKU_SEARCH_ALL", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_SYNC", "true")
    args = ["download", str(directory), "--id", "1"]
    video = directory / video_name(1)
    srt = directory / "[A] Show - 01.srt"
    ass = directory / "[A] Show - 01.ass"

    default = runner.invoke(cli.app, args, catch_exceptions=False)

    assert default.exit_code == 0, default.stderr
    assert default.stdout == ""
    assert ass.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, ass}
    assert client.downloaded == [ass]
    assert default.stderr.splitlines()[1:] == [
        row("downloaded", 1, "[A] Show - 01.ass"),
        "",
        "1 downloaded",
    ]

    monkeypatch.setenv("JIMAKU_SEARCH_SYNC", "invalid")
    repeated = runner.invoke(cli.app, args, catch_exceptions=False)

    assert repeated.exit_code == 0, repeated.stderr
    assert repeated.stdout == ""
    assert row("skipped", 1, "[A] Show - 01.ass") in repeated.stderr.splitlines()
    assert ass.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, ass}
    assert client.downloaded == [ass]

    explicit = runner.invoke(
        cli.app,
        [*args, "--format", "SRT", "--overwrite"],
        catch_exceptions=False,
    )

    assert explicit.exit_code == 0, explicit.stderr
    assert explicit.stdout == ""
    assert srt.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert ass.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, ass, srt}
    assert client.downloaded == [ass, srt]


@pytest.mark.parametrize("missing_key", [None, ""])
def test_a_missing_api_key_is_reported_on_stderr(library, monkeypatch, missing_key):
    directory = library(1)
    video = directory / video_name(1)
    client = StubClient([remote(1)])
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    if missing_key is None:
        monkeypatch.delenv("JIMAKU_API_KEY", raising=False)
    else:
        monkeypatch.setenv("JIMAKU_API_KEY", missing_key)
    args = ["download", str(directory), "--id", "1"]

    missing = runner.invoke(cli.app, args, catch_exceptions=False)

    assert missing.exit_code == 1
    assert "JIMAKU_API_KEY" in missing.stderr
    assert missing.stdout == ""
    assert list(directory.iterdir()) == [video]
    assert client.downloaded == []

    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    present = runner.invoke(cli.app, args, catch_exceptions=False)

    assert present.exit_code == 0, present.stderr
    assert present.stdout == ""
    saved = directory / subtitle_name(1)
    assert saved.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert client.downloaded == [saved]

    monkeypatch.delenv("JIMAKU_API_KEY", raising=False)
    removed = runner.invoke(cli.app, args, catch_exceptions=False)

    assert removed.exit_code == 1
    assert "JIMAKU_API_KEY" in removed.stderr
    assert removed.stdout == ""
    assert saved.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, saved}
    assert client.downloaded == [saved]


def test_an_api_failure_in_search_is_reported_on_stderr(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("JIMAKU_SEARCH_"):
            monkeypatch.delenv(name)
    (tmp_path / "Frieren - 01.mkv").touch()
    result = runner.invoke(
        search_app,
        [str(tmp_path)],
        obj=state(_ExplodingClient()),
    )

    assert result.exit_code != 0
    assert "error: could not search entries: HTTP 500" in result.stderr.splitlines()
    assert "upstream exploded" not in result.stderr


class _ExplodingClient:
    """Every call fails, so the command's own error path is what gets exercised."""

    def search_entries(self, query: str, *, anime: bool = True):
        raise JimakuError(500, "upstream exploded")


def test_a_directory_that_is_not_one_exits_nonzero_on_stderr(tmp_path):
    """Bad invocation is not a per-file outcome: it ends the run."""
    result = run(tmp_path / "absent", StubClient())

    assert result.exit_code != 0
    assert "is not a directory" in result.stderr
    assert result.stdout == ""


def test_a_directory_with_no_videos_exits_nonzero_on_stderr(tmp_path):
    result = run(tmp_path, StubClient())

    assert result.exit_code != 0
    assert "no video files" in result.stderr
    assert result.stdout == ""


def test_one_bad_file_does_not_abort_the_batch(library):
    """The failure is reported and the next video is still attempted."""
    directory = library(1, 2)
    client = StubClient(
        [remote(1), remote(2)],
        download_errors={subtitle_name(1): JimakuError(500, "download exploded")},
    )

    result = run(directory, client)

    assert result.stderr.splitlines()[1:] == [
        row("failed", 1, f"HTTP 500: {subtitle_name(1)}"),
        row("downloaded", 2, subtitle_name(2)),
        "",
        "1 downloaded, 1 failed",
    ]
    assert (directory / subtitle_name(2)).exists()
    assert result.exit_code != 0


# Alignment.


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_sync_without_ffmpeg_stops_before_any_request(library, monkeypatch, flags):
    """A subtitle saved without its sync would be skipped by every later run."""
    directory = library(1)
    monkeypatch.setenv("PATH", str(directory))
    client = StubClient([remote(1)])

    with patch.object(client, "get_entry") as get_entry:
        result = run(directory, client, *flags, sync=True)

    assert result.exit_code == 1
    assert result.stderr == "error: --sync needs ffmpeg on PATH\n"
    get_entry.assert_not_called()


@pytest.mark.parametrize("flags", VERBOSITIES)
def test_an_align_failure_names_its_class_and_keeps_its_message_for_verbose(
    library, monkeypatch, flags
):
    """Unlike a transfer's, the stack is ffsubsync's and holds local paths only."""
    monkeypatch.setattr("shutil.which", lambda _: "ffmpeg")
    monkeypatch.setattr(
        postprocess, "sync_subtitle", _raising(RuntimeError("ffmpeg missing"))
    )

    result = run(library(1), StubClient([remote(1)]), *flags, sync=True)

    verbose = flags == ("-v",)
    assert result.exit_code == 1
    failed = row("failed", 1, f"alignment failed (RuntimeError): {subtitle_name(1)}")
    assert failed in result.stderr.splitlines()
    assert ("ffmpeg missing" in result.stderr) == verbose
    assert ("Traceback" in result.stderr) == verbose
    assert ("RuntimeError: ffmpeg missing" in result.stderr) == verbose
    assert (
        f"DEBUG jimaku_cli.download: Alignment failed for {subtitle_name(1)}"
        in result.stderr
    ) == verbose


@pytest.mark.parametrize("failure", ["alignment", "install"])
@pytest.mark.parametrize("rename", [False, True])
def test_a_failed_alignment_names_the_remote_file_and_keeps_the_download(
    library, monkeypatch, alignment_backend, failure, rename
):
    alignment_backend(succeeds=failure != "alignment")
    if failure == "install":
        monkeypatch.setattr(
            postprocess.os,
            "replace",
            _raising(PermissionError(13, "Permission denied")),
        )
    directory = library(1)
    saved = "[Group] Show - 01 [1080p].group.ja.srt" if rename else subtitle_name(1)

    result = run(
        directory, StubClient([remote(1)]), *(["--rename"] if rename else []), sync=True
    )

    error = "AlignError" if failure == "alignment" else "PermissionError"
    assert result.stderr.splitlines() == [
        header(directory),
        row("downloaded", 1, subtitle_name(1)),
        row("failed", 1, f"alignment failed ({error}): {subtitle_name(1)}"),
        "",
        "1 downloaded, 1 failed",
    ]
    assert result.exit_code == 1
    assert result.stdout == ""
    assert (directory / saved).read_text() == SUBTITLE_BODY
    assert not list(directory.glob(".ffsubsync-*"))


def test_a_listing_failure_logs_its_cause_chain_without_the_message(library):
    class KeyClient(StubClient):
        def get_files(self, entry_id):
            raise JimakuError(503, "offline") from ValueError(self.api_key)

    result = run(library(1), KeyClient(), "-v")

    assert result.exit_code == 1
    assert "fixture-key" not in result.stderr and "offline" not in result.stderr
    assert "Traceback" not in result.stderr
    assert result.stderr.splitlines()[-2:] == [
        "error: could not retrieve files for entry 1: HTTP 503",
        "DEBUG jimaku_cli.download: Listing failed for entry 1: JimakuError <- ValueError",
    ]


# Flags.


def test_verbosity_help_does_not_suggest_a_numeric_argument():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for option in ("--quiet", "--verbose"):
        option_line = next(
            line for line in result.stdout.splitlines() if option in line
        )
        assert "<int>" not in option_line


@pytest.mark.parametrize(
    "template",
    [
        ["download", "--id", "1", "DIR", "-q", "-v"],
        ["download", "--id", "1", "DIR", "-v", "-q"],
        ["download", "--id", "1", "DIR", "-qv"],
        ["download", "--id", "1", "DIR", "--quiet", "--verbose"],
        ["download", "--id", "1", "DIR", "--verbose", "--quiet"],
        ["download", "-v", "-q", "--id", "1", "DIR"],
        ["-q", "-v", "download", "--id", "1", "DIR"],
        ["-v", "-q", "download", "--id", "1", "DIR"],
        ["-q", "download", "--id", "1", "DIR", "-v"],
        ["-v", "download", "-q", "--id", "1", "DIR"],
    ],
)
def test_conflicting_output_flags_do_no_work(library, template: list[str]) -> None:
    """In any order, and on either side of the subcommand."""

    class NoWorkClient(StubClient):
        def get_entry(self, entry_id):
            raise AssertionError("invalid flags must be rejected before work")

    result = invoke(NoWorkClient(), *fill(template, library(1)))

    assert result.exit_code == 2
    assert result.stdout == ""
    assert "cannot be combined" in result.stderr


@pytest.mark.parametrize(
    "template",
    [
        ["FLAG", "download", "--id", "1", "DIR"],
        ["download", "FLAG", "--id", "1", "DIR"],
        ["download", "--id", "1", "DIR", "FLAG"],
        ["FLAG", "download", "--id", "1", "DIR", "FLAG"],
    ],
)
@pytest.mark.parametrize("flag", ["-q", "--quiet", "-v", "--verbose"])
def test_global_flags_work_before_and_after_the_subcommand(
    library, template: list[str], flag: str
) -> None:
    verbose = flag in ("-v", "--verbose")

    result = invoke(LoggingClient([]), *fill(template, library(1), flag))

    assert result.exit_code == 0, result.stderr
    assert result.stdout == ""
    # A missing episode is hidden when quiet; the listing log shows only when verbose.
    assert (row("missing", 1, "no subtitles") in result.stderr.splitlines()) == verbose
    assert result.stderr.count("listing fixture") == (1 if verbose else 0)


@pytest.mark.parametrize(
    "template, exit_code",
    [
        (["-v", "download", "--id", "1", "DIR"], 0),
        (["download", "--id", "1", "DIR", "-v"], 0),
        (["-v", "download", "--id", "x", "DIR"], 2),
        (["download", "-v", "--id", "x", "DIR"], 2),
        (["download", "-v", "-q", "--id", "1", "DIR"], 2),
        (["-v", "-q", "download", "--id", "1", "DIR"], 2),
    ],
)
def test_logging_is_released_after_every_run(
    library, template: list[str], exit_code: int
) -> None:
    """Including a run that ends in a usage error: root keeps no handler of ours."""
    before = logging_state()
    assert before[2] == [logging.NOTSET] * 3

    result = invoke(LoggingClient([]), *fill(template, library(1)))

    assert result.exit_code == exit_code
    assert logging_state() == before
    # Nothing leaks into the next run in the same process.
    quiet_again = run(library(1), LoggingClient([]))
    assert "listing fixture" not in quiet_again.stderr
    assert logging_state() == before


def test_a_child_logger_with_its_own_level_follows_verbosity(library) -> None:
    """A child's own level bypasses its parent's, so the handler has to gate too."""
    child = logging.getLogger("ffsubsync.leveled")

    class ChildClient(StubClient):
        def get_files(self, entry_id):
            child.error("child detail")
            return super().get_files(entry_id)

    child.setLevel(logging.ERROR)
    try:
        shown = {
            flags: "child detail" in run(library(1), ChildClient([]), *flags).stderr
            for flags in ((), ("-q",), ("-v",))
        }
    finally:
        child.setLevel(logging.NOTSET)

    assert shown == {(): False, ("-q",): False, ("-v",): True}


def test_a_flag_in_a_bare_subcommand_leaves_logging_alone(library) -> None:
    """Only the root command starts logging; without it -v has nothing to show."""
    before = logging_state()

    result = runner.invoke(
        app,
        ["--id", "1", str(library(1)), "-v"],
        obj=state(LoggingClient([])),
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert row("missing", 1, "no subtitles") in result.stderr.splitlines()
    assert "listing fixture" not in result.stderr
    assert logging_state() == before


@pytest.mark.parametrize(
    "template, exit_code, message",
    [
        (["-v", "nosuch"], 2, "No such command"),
        (["-v"], 2, "Missing command"),
        (["-v", "download", "--id", "1", "DIR"], 1, "JIMAKU_API_KEY"),
        (["download", "--id", "1", "DIR", "-v"], 1, "JIMAKU_API_KEY"),
    ],
)
def test_a_missing_key_does_not_mask_usage_errors(
    library, template: list[str], exit_code: int, message: str
) -> None:
    result = invoke(StubClient([]), *fill(template, library(1)), key="")

    assert result.exit_code == exit_code
    assert message in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("command", [(), ("download",), ("search",)])
def test_help_lists_the_global_options_in_their_own_panel(
    command: tuple[str, ...],
) -> None:
    result = invoke(StubClient(), *command, "--help")

    assert result.exit_code == 0, result.stderr
    other_panels, global_panel = result.stdout.split("Global options", 1)
    for option in ("--quiet", "-q", "--verbose", "-v"):
        assert option in global_panel
    assert "--quiet" not in other_panels and "--verbose" not in other_panels
    assert "--version" not in global_panel
    assert ("--version" in other_panels) == (command == ())


def test_version_prints_only_the_version_and_needs_no_api_key() -> None:
    result = invoke(StubClient(), "--version", key="")

    assert result.exit_code == 0
    assert result.stdout == f"jimaku-cli {version('jimaku-cli')}\n"
    assert result.stderr == ""


def test_version_belongs_to_the_root_command_only() -> None:
    result = invoke(StubClient(), "download", "--version")

    assert result.exit_code == 2
    assert "No such option: --version" in result.stderr
    assert result.stdout == ""


def test_version_does_not_pollute_shell_completion() -> None:
    result = runner.invoke(
        cli.app,
        [],
        prog_name="jimaku",
        env={
            "_JIMAKU_COMPLETE": "complete_bash",
            "COMP_WORDS": "jimaku --version ",
            "COMP_CWORD": "2",
        },
        catch_exceptions=False,
    )

    assert result.exit_code == 0
    assert result.stdout.splitlines() == ["search", "download"]
    assert result.stderr == ""
