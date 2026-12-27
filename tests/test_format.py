"""`--format` lists the only formats to download, in priority order."""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner, Result

from jimaku_cli.api import Entry, FileEntry
from jimaku_cli.download import SubtitleFormat, app, filter_release

from .helpers import state

SRT, ASS, VTT = SubtitleFormat.srt, SubtitleFormat.ass, SubtitleFormat.vtt


def candidate(name: str, modified: str = "2026-01-01T00:00:00Z") -> FileEntry:
    return FileEntry(
        url="https://example.invalid/" + name,
        name=name,
        size=8,
        last_modified=modified,
    )


class DownloadClient:
    api_key = "fixture-key"

    def __init__(self, files: list[FileEntry]) -> None:
        self.files = files
        self.requested: list[int] = []
        self.downloaded: list[Path] = []

    def get_entry(self, entry_id: int) -> Entry:
        self.requested.append(entry_id)
        return Entry(entry_id, "Show", "2026-01-01T00:00:00Z")

    def get_files(self, entry_id: int) -> list[FileEntry]:
        self.requested.append(entry_id)
        return self.files

    def download_file(self, _url: str, destination: Path) -> None:
        _ = destination.write_bytes(b"subtitle")
        self.downloaded.append(destination)


type Download = Callable[..., tuple[Result, DownloadClient]]


@pytest.fixture
def download(tmp_path: Path) -> Download:
    (tmp_path / "[Group] Show - 01.mkv").touch()

    def invoke(files: list[FileEntry], *flags: str) -> tuple[Result, DownloadClient]:
        client = DownloadClient(files)
        result = CliRunner().invoke(
            app,
            ["--id", "1", str(tmp_path), *flags],
            obj=state(client),
            catch_exceptions=False,
        )
        return result, client

    return invoke


@pytest.mark.parametrize("flags", [[], ["--release", "Group"], ["--all"]])
def test_an_unlisted_format_is_never_downloaded(
    download: Download, tmp_path: Path, flags: list[str]
) -> None:
    ass = candidate("[Group] Show - 01.ass", "2026-02-01T00:00:00Z")

    result, client = download([ass], "--format", "srt", *flags)

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == []
    assert result.stderr.splitlines()[1:] == [
        "  missing     E01  no subtitles match --release or --format",
        "",
        "1 missing",
    ]
    assert [path.suffix for path in tmp_path.iterdir()] == [".mkv"]


def test_an_unlisted_format_stays_silent_in_a_quiet_run(download: Download) -> None:
    result, client = download(
        [candidate("[Group] Show - 01.ass")], "--format", "srt", "--quiet"
    )

    assert result.exit_code == 0
    assert result.stderr == result.stdout == ""
    assert client.downloaded == []


@pytest.mark.parametrize("name", ["srt", "ass", "ASS", "ssa", "vtt", "sub"])
def test_each_format_is_selected_in_any_case(
    download: Download, tmp_path: Path, name: str
) -> None:
    others = [
        candidate(f"[Group] Show - 01.{other}", "2026-02-01T00:00:00Z")
        for other in SubtitleFormat
        if other != name.lower()
    ]
    wanted = candidate("[Group] Show - 01." + name.swapcase())

    result, client = download([*others, wanted], "--format", name, "--all")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [tmp_path / f"[Group] Show - 01.{name.lower()}"]


@pytest.mark.parametrize("first, second", [("srt", "ass"), ("ass", "srt")])
def test_format_order_outranks_recency_and_later_formats_fill_gaps(
    download: Download, tmp_path: Path, first: str, second: str
) -> None:
    (tmp_path / "[Group] Show - 02.mkv").touch()
    files = [
        candidate(f"[Group] Show - 01.{second}", "2026-02-01T00:00:00Z"),
        candidate(f"[Group] Show - 01.{first}"),
        candidate(f"[Group] Show - 02.{second}"),
    ]

    result, client = download(files, "--format", first, "--format", second)

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [
        tmp_path / f"[Group] Show - 01.{first}",
        tmp_path / f"[Group] Show - 02.{second}",
    ]


@pytest.mark.parametrize("patterns", [["First", "Second"], [r"re:\[First\]", "re:."]])
def test_release_priority_outranks_format_order(
    download: Download, tmp_path: Path, patterns: list[str]
) -> None:
    first = candidate("[First] Show - 01.ass")
    second = candidate("[Second] Show - 01.srt", "2026-02-01T00:00:00Z")
    flags = [argument for pattern in patterns for argument in ("--release", pattern)]

    result, client = download(
        [second, first], *flags, "--format", "srt", "--format", "ass"
    )

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [tmp_path / first.name]


def test_a_listed_format_cannot_bypass_release_matching(download: Download) -> None:
    srt = candidate("[Other] Show - 01.srt")
    ass = candidate("[First] Show - 01.ass")

    result, client = download([srt, ass], "--release", "First", "--format", "srt")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == []
    assert "no subtitles match --release or --format" in result.stderr


def test_all_keeps_only_listed_formats_in_order(
    download: Download, tmp_path: Path
) -> None:
    files = [
        candidate("[Group] Show - 01.zip"),
        candidate("[Group] Show - 01.vtt", "2026-03-01T00:00:00Z"),
        candidate("[Group] Show - 01.srt", "2026-02-01T00:00:00Z"),
        candidate("[Group] Show - 01.ass"),
    ]

    # A repeated format neither changes the order nor saves a file twice.
    formats = ["--format", "ass", "--format", "srt", "--format", "ass"]
    result, client = download(files, "--all", *formats)

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [
        tmp_path / "[Group] Show - 01.ass",
        tmp_path / "[Group] Show - 01.srt",
    ]
    assert result.stderr.splitlines()[-1] == "2 downloaded"


@pytest.mark.parametrize("flags", [[], ["--release", "re:."]])
def test_without_a_format_the_newest_subtitle_wins(
    download: Download, tmp_path: Path, flags: list[str]
) -> None:
    ass = candidate("[Group] Show - 01.ass", "2026-02-01T00:00:00Z")
    srt = candidate("[Group] Show - 01.srt")
    archive = candidate("[Group] Show - 01.srt.zip", "2026-03-01T00:00:00Z")

    with patch("jimaku_cli.download.parse_release") as parse_release:
        result, client = download([archive, srt, ass], *flags)

    parse_release.assert_not_called()
    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [tmp_path / ass.name]


@pytest.mark.parametrize("patterns", [[], ["re:."]])
@pytest.mark.parametrize(
    "formats, order",
    [
        ([], ["new A.srt", "new B.ass", "new C.vtt", "old A.ass", "old B.srt"]),
        ([SRT, ASS], ["new A.srt", "old B.srt", "new B.ass", "old A.ass"]),
        ([VTT], ["new C.vtt"]),
    ],
)
def test_ranking_is_format_order_then_recency_then_filename(
    patterns: list[str], formats: list[SubtitleFormat], order: list[str]
) -> None:
    files = [
        candidate(name, f"2026-0{1 if name.startswith('old') else 2}-01T00:00:00Z")
        for name in ("old B.srt", "new C.vtt", "new B.ass", "old A.ass", "new A.srt")
    ]
    original = files.copy()

    ranked = filter_release(files, patterns, formats, movie=False)

    assert [file.name for file in ranked] == order
    assert files == original


@pytest.mark.parametrize(
    "flags, message",
    [
        (["--format", "zip"], "Invalid value for '--format'"),
        (["--prefer-format", "srt"], "No such option"),
    ],
)
def test_unusable_format_options_are_rejected_before_any_request(
    download: Download, flags: list[str], message: str
) -> None:
    result, client = download([candidate("[Group] Show - 01.srt")], *flags)

    assert result.exit_code == 2
    assert message in result.stderr
    assert result.stdout == ""
    assert client.requested == client.downloaded == []
