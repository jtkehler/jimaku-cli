"""Download visibility, stderr-only reporting, and verbosity-independent outcomes."""

from __future__ import annotations

import logging
import os
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from typer.testing import CliRunner, Result

from jimaku_cli import cli, postprocess
from jimaku_cli.api import Entry, FileEntry, JimakuError
from jimaku_cli.download import app
from jimaku_cli.output import LOG_NAMESPACES
from jimaku_cli.search import app as search_app

from .helpers import state

runner = CliRunner()

SUBTITLE_BODY = "1\n00:00:01,000 --> 00:00:02,000\n(shinko) ohayou\n"


def video_name(episode: int) -> str:
    return f"[Group] Show - {episode:02d} [1080p].mkv"


def subtitle_name(episode: int) -> str:
    return f"[Group] Show - {episode:02d} [1080p].ja.srt"


def remote(episode: int) -> FileEntry:
    return FileEntry(
        url=f"https://example.invalid/{episode}",
        name=subtitle_name(episode),
        size=len(SUBTITLE_BODY),
        last_modified="2024-01-01T00:00:00Z",
    )


class StubClient:
    """Stands in for JimakuClient over a canned listing.

    `listing` is the entry's whole file listing, or an exception `get_files`
    should raise. `download_errors` maps a destination filename to the failure
    its transfer should raise.
    """

    api_key = "fixture-key"

    def __init__(
        self,
        listing: list[FileEntry] | Exception | None = None,
        download_errors: dict[str, Exception] | None = None,
    ) -> None:
        self.listing = [] if listing is None else listing
        self.download_errors = download_errors or {}
        self.downloaded: list[Path] = []

    def get_entry(self, entry_id: int) -> Entry:
        return Entry(entry_id, "Show", "2026-01-01T00:00:00Z")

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


def logger_state() -> list[tuple[int, list[logging.Handler], bool]]:
    """Level, handlers and propagation of the namespaces a diagnostic session owns."""
    return [
        (logger.level, logger.handlers[:], logger.propagate)
        for logger in map(logging.getLogger, LOG_NAMESPACES)
    ]


def fill(template: list[str], directory: Path, flag: str = "") -> list[str]:
    """Substitute a command line's FLAG and DIR placeholders."""
    return [{"FLAG": flag, "DIR": str(directory)}.get(arg, arg) for arg in template]


def test_a_written_subtitle_is_reported_by_default(library):
    directory = library(1)

    result = run(directory, StubClient([remote(1)]))

    assert "[download]" in result.stderr
    assert subtitle_name(1) in result.stderr


def test_progress_never_reaches_stdout(library):
    directory = library(1)

    result = run(directory, StubClient([remote(1)]))

    assert result.stdout == ""


@pytest.mark.parametrize("flag", ["-q", "--quiet"])
def test_a_skipped_subtitle_prints_nothing_when_quiet(library, flag):
    directory = library(1)
    (directory / subtitle_name(1)).write_text(SUBTITLE_BODY, encoding="utf-8")

    result = run(directory, StubClient([remote(1)]), flag)

    assert result.stderr == ""
    assert result.stdout == ""


@pytest.mark.parametrize("flag", ["-q", "--quiet"])
def test_a_missing_episode_prints_nothing_when_quiet(library, flag):
    directory = library(1)

    result = run(directory, StubClient([]), flag)

    assert result.stderr == ""
    assert result.stdout == ""


def test_a_transfer_failure_is_reported_by_default(library):
    directory = library(1)
    client = StubClient(
        [remote(1)],
        download_errors={subtitle_name(1): JimakuError(503, "Service Unavailable")},
    )

    result = run(directory, client)

    assert "[failed]" in result.stderr
    assert "503" in result.stderr


def test_default_reports_a_skipped_subtitle(library):
    directory = library(1)
    (directory / subtitle_name(1)).write_text(SUBTITLE_BODY, encoding="utf-8")

    result = run(directory, StubClient([remote(1)]))

    assert "[skip]" in result.stderr
    assert subtitle_name(1) in result.stderr


def test_default_reports_a_missing_episode(library):
    directory = library(1)

    result = run(directory, StubClient([]))

    assert "[missing]" in result.stderr
    assert video_name(1) in result.stderr


def test_a_missing_episode_alone_exits_zero(library):
    """A season the provider has not uploaded yet is not a failure."""
    directory = library(1, 2)

    result = run(directory, StubClient([]))

    assert result.exit_code == 0


def test_a_fully_skipped_run_exits_zero(library):
    directory = library(1)
    (directory / subtitle_name(1)).write_text(SUBTITLE_BODY, encoding="utf-8")

    result = run(directory, StubClient([remote(1)]))

    assert result.exit_code == 0


def test_a_transfer_failure_exits_nonzero(library):
    directory = library(1)
    client = StubClient(
        [remote(1)],
        download_errors={subtitle_name(1): JimakuError(503, "Service Unavailable")},
    )

    result = run(directory, client)

    assert result.exit_code != 0


@pytest.mark.parametrize("name", ["A Silent Voice.mkv", "Show - OVA.mkv"])
def test_a_season_directory_does_not_make_a_numberless_video_an_episode(tmp_path, name):
    """GuessIt reads `Season 1` as a season; only the filename classifies a video."""
    directory = tmp_path / "Season 1"
    directory.mkdir()
    (directory / name).write_bytes(b"")

    result = run(directory, StubClient([remote(1)]))

    assert result.exit_code == 0, result.stderr
    assert (directory / subtitle_name(1)).exists()


def test_an_align_failure_is_tagged_failed(library, monkeypatch):
    directory = library(1)
    monkeypatch.setattr(
        postprocess, "sync_subtitle", _raising(RuntimeError("ffmpeg missing"))
    )

    result = run(directory, StubClient([remote(1)]), sync=True)

    assert "[failed]" in result.stderr
    assert "ffmpeg missing" in result.stderr


def _raising(error: Exception):
    """A postprocessing step that always fails with `error`."""

    def step(*args, **kwargs):
        raise error

    return step


def test_a_run_that_wrote_something_ends_with_a_summary(library):
    directory = library(1)

    result = run(directory, StubClient([remote(1)]))

    assert "summary: 1 downloaded, 0 skipped, 0 missing, 0 failed" in result.stderr


def test_the_summary_counts_every_outcome_by_default(library):
    directory = library(1, 2)
    (directory / subtitle_name(1)).write_text(SUBTITLE_BODY, encoding="utf-8")

    result = run(directory, StubClient([remote(1), remote(2)]))

    assert "summary: 1 downloaded, 1 skipped, 0 missing, 0 failed" in result.stderr


def test_root_download_ignores_search_preferences(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = library(1)
    files = [
        FileEntry(
            f"https://example.invalid/{name}", name, len(SUBTITLE_BODY),
            "2026-01-01T00:00:00Z",
        )
        for name in ("[A] Show - 01.ass", "[A] Show - 01.srt", "[B] Show - 01.srt")
    ]
    client = StubClient(files)
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv("JIMAKU_SEARCH_ALL", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "ass")
    monkeypatch.setenv("JIMAKU_SEARCH_SYNC", "true")
    args = ["download", str(directory), "--id", "1"]
    video = directory / video_name(1)
    srt = directory / "[A] Show - 01.srt"
    ass = directory / "[A] Show - 01.ass"

    default = runner.invoke(cli.app, args, catch_exceptions=False)

    assert default.exit_code == 0, default.stderr
    assert default.stdout == ""
    assert srt.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, srt}
    assert client.downloaded == [srt]
    assert "ffsubsync" not in default.stderr

    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "zip")
    monkeypatch.setenv("JIMAKU_SEARCH_SYNC", "invalid")
    repeated = runner.invoke(cli.app, args, catch_exceptions=False)

    assert repeated.exit_code == 0, repeated.stderr
    assert repeated.stdout == ""
    assert "[skip]" in repeated.stderr
    assert srt.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, srt}
    assert client.downloaded == [srt]

    explicit = runner.invoke(
        cli.app, [*args, "--prefer-format", "ASS", "--overwrite"],
        catch_exceptions=False,
    )

    assert explicit.exit_code == 0, explicit.stderr
    assert explicit.stdout == ""
    assert ass.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert srt.read_text(encoding="utf-8") == SUBTITLE_BODY
    assert set(directory.iterdir()) == {video, srt, ass}
    assert client.downloaded == [srt, ass]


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
    assert "upstream exploded" in result.stderr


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

    assert "download exploded" in result.stderr
    assert (directory / subtitle_name(2)).exists()
    assert result.exit_code != 0


def test_a_listing_failure_ends_the_run_before_any_video(library):
    directory = library(1, 2)

    result = run(directory, StubClient(JimakuError(500, "listing exploded")))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert (
        "error: could not retrieve files for entry 1: HTTP 500: listing exploded"
        in result.stderr
    )
    assert "[failed]" not in result.stderr
    assert "summary:" not in result.stderr
    assert not (directory / subtitle_name(1)).exists()


@pytest.mark.parametrize("flags", [("-v",), ("--verbose",)])
def test_verbose_enables_diagnostics_and_restores_logging(library, flags):
    root = logging.getLogger()
    before = (root.level, root.handlers[:])
    owned = logger_state()
    directory = library(1)
    for options in (flags, (), ("-q",)):
        result = run(directory, LoggingClient(), *options)
        assert result.exit_code == 0
        assert result.stdout == ""
        assert result.stderr.count("listing fixture") == (1 if options == flags else 0)
        assert (root.level, root.handlers) == before
        assert logger_state() == owned
        if options == ("-q",):
            assert result.stderr == ""


@pytest.mark.parametrize("flags", [("-q",), (), ("-v",)])
def test_caught_failures_show_tracebacks_only_at_diagnostic_tier(library, flags):
    client = StubClient(
        [remote(1)], download_errors={subtitle_name(1): JimakuError(503, "offline")}
    )
    result = run(library(1), client, *flags)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "[failed]" in result.stderr
    assert ("Traceback" in result.stderr) == (flags == ("-v",))


@pytest.fixture
def alignment_backend(monkeypatch):
    def install(*, succeeds=True):
        class Parser:
            def parse_args(self, arguments):
                return Path(arguments[arguments.index("-o") + 1])

        def backend(destination):
            logging.getLogger("ffsubsync").info("raw alignment detail")
            destination.write_text("synced")
            return {
                "sync_was_successful": succeeds,
                "offset_seconds": -0.25,
                "framerate_scale_factor": 1.001,
            }

        monkeypatch.setattr(
            postprocess,
            "_load_ffsubsync",
            lambda: (SimpleNamespace(run=backend), Parser),
        )
        monkeypatch.setattr(postprocess, "_silence_native_progress", nullcontext)

    return install


@pytest.mark.parametrize("flags", [("-q",), (), ("-v",)])
def test_alignment_reports_progress_and_completion(library, alignment_backend, flags):
    alignment_backend()
    directory = library(1)
    result = run(directory, StubClient([remote(1)]), *flags, sync=True)
    assert result.exit_code == 0
    assert result.stdout == ""
    assert "ffsubsync: aligning" in result.stderr
    assert "%" not in result.stderr
    assert "ffsubsync: complete" in result.stderr
    assert ("offset -0.250s" in result.stderr) == (flags != ("-q",))
    assert ("scale 1.001000" in result.stderr) == (flags != ("-q",))
    assert ("raw alignment detail" in result.stderr) == (flags == ("-v",))
    assert "1 downloaded" in result.stderr and "0 failed" in result.stderr
    assert (directory / subtitle_name(1)).read_text() == "synced"


@pytest.mark.parametrize("failure", ["alignment", "install"])
def test_failed_alignment_never_reports_completion(
    library, monkeypatch, alignment_backend, failure
):
    alignment_backend(succeeds=failure != "alignment")
    if failure == "install":
        monkeypatch.setattr(
            postprocess.os, "replace", _raising(OSError("install failed"))
        )
    directory = library(1)
    result = run(directory, StubClient([remote(1)]), sync=True)
    assert "ffsubsync: aligning" in result.stderr
    assert "ffsubsync: complete" not in result.stderr
    assert "[failed]" in result.stderr
    assert result.exit_code == 1
    assert result.stdout == ""
    assert (directory / subtitle_name(1)).read_text() == SUBTITLE_BODY
    assert not list(directory.glob(".ffsubsync-*"))


@pytest.mark.parametrize("flags", [("-q",), (), ("-v",)])
def test_a_failed_alignment_counts_as_its_own_operation(library, monkeypatch, flags):
    directory = library(1)
    monkeypatch.setattr(
        postprocess, "sync_subtitle", _raising(RuntimeError("align failed"))
    )
    result = run(directory, StubClient([remote(1)]), *flags, sync=True)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.count("[failed]") == 1
    assert "1 downloaded" in result.stderr and "1 failed" in result.stderr
    assert (directory / subtitle_name(1)).read_text() == SUBTITLE_BODY


def test_command_redacts_configured_key_from_chained_tracebacks(library):
    class KeyClient(StubClient):
        api_key = "fixture-key"

        def get_files(self, entry_id):
            raise JimakuError(503, "offline") from ValueError(self.api_key)

    result = run(library(1), KeyClient(), "-v")
    assert result.exit_code == 1
    assert "fixture-key" not in result.stderr
    assert "ValueError: [redacted]" in result.stderr
    assert "JimakuError: HTTP 503: offline" in result.stderr


def test_verbosity_help_does_not_suggest_a_numeric_argument():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for option in ("--quiet", "--verbose"):
        option_line = next(
            line for line in result.stdout.splitlines() if option in line
        )
        assert "<int>" not in option_line


@pytest.mark.parametrize(
    "flags, all_outcomes, diagnostics",
    [
        (("-q",), False, False),
        (("--quiet",), False, False),
        ((), True, False),
        (("-v",), True, True),
        (("--verbose",), True, True),
    ],
)
def test_public_output_modes(library, flags, all_outcomes, diagnostics):
    directory = library(1, 2, 3)
    existing = directory / subtitle_name(2)
    existing.write_text("existing subtitle", encoding="utf-8")
    client = LoggingClient([remote(1), remote(2)])

    result = run(directory, client, *flags)

    assert result.exit_code == 0
    assert result.stdout == ""
    assert "[download]" in result.stderr
    assert ("[skip]" in result.stderr) == all_outcomes
    assert ("[missing]" in result.stderr) == all_outcomes
    assert ("listing fixture" in result.stderr) == diagnostics
    summary = (
        "summary: 1 downloaded, 1 skipped, 1 missing, 0 failed"
        if all_outcomes
        else "summary: 1 downloaded, 0 failed"
    )
    assert result.stderr.splitlines()[-1] == summary
    assert client.downloaded == [directory / subtitle_name(1)]
    assert client.downloaded[0].read_text(encoding="utf-8") == SUBTITLE_BODY
    assert existing.read_text(encoding="utf-8") == "existing subtitle"


@pytest.mark.parametrize("flags", [("-q",), ("--quiet",)])
def test_quiet_reports_failures_without_downloads(library, flags):
    client = StubClient(
        [remote(1)], download_errors={subtitle_name(1): JimakuError(503, "offline")}
    )
    result = run(library(1), client, *flags)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "[failed]" in result.stderr
    assert "offline" in result.stderr
    assert "Traceback" not in result.stderr
    assert result.stderr.splitlines()[-1] == "summary: 0 downloaded, 1 failed"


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
    assert ("[missing]" in result.stderr) == verbose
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
def test_logging_is_restored_after_every_run(
    library, template: list[str], exit_code: int
) -> None:
    before = logger_state()

    result = invoke(LoggingClient([]), *fill(template, library(1)))

    assert result.exit_code == exit_code
    assert logger_state() == before
    # Nothing leaks into the next run in the same process.
    quiet_again = run(library(1), LoggingClient([]))
    assert "listing fixture" not in quiet_again.stderr
    assert logger_state() == before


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
    """Only the root command starts logging; without it -v has nothing to raise."""
    before = logger_state()

    result = runner.invoke(
        app,
        ["--id", "1", str(library(1)), "-v"],
        obj=state(LoggingClient([])),
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert "[missing]" in result.stderr
    assert "listing fixture" not in result.stderr
    assert logger_state() == before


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
def test_help_lists_the_global_options_in_their_own_panel(command: tuple[str, ...]) -> None:
    result = invoke(StubClient(), *command, "--help")

    assert result.exit_code == 0, result.stderr
    other_panels, global_panel = result.stdout.split("Global options", 1)
    for option in ("--quiet", "-q", "--verbose", "-v"):
        assert option in global_panel
    assert "--quiet" not in other_panels and "--verbose" not in other_panels
