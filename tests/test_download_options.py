"""Output suffixes and configuration overrides at the download command boundary."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from jimaku_cli import postprocess
from jimaku_cli.api import Entry, FileEntry, JimakuError
from jimaku_cli.download import app

from .helpers import state


class DownloadClient:
    api_key = "fixture-key"

    def __init__(self, filename: str):
        self.file = FileEntry(
            url="https://example.invalid/subtitle",
            name=filename,
            size=8,
            last_modified="2026-01-01T00:00:00Z",
        )
        self.downloaded: list[Path] = []

    def get_entry(self, entry_id):
        return Entry(entry_id, "Show", "2026-01-01T00:00:00Z")

    def get_files(self, entry_id):
        return [self.file]

    def download_file(self, url, dest):
        dest.write_bytes(b"subtitle")
        self.downloaded.append(dest)


def invoke(directory, client, *flags):
    return CliRunner().invoke(
        app,
        [
            "--id",
            "1",
            str(directory),
            "--release",
            "re:.",
            "--no-overwrite",
            "--no-sync",
            *flags,
        ],
        obj=state(client),
        catch_exceptions=False,
    )


@pytest.mark.parametrize("suffix", [".SRT", ".Ass", ".SSA", ".VTT", ".SUB"])
@pytest.mark.parametrize("rename", [False, True])
def test_download_normalizes_only_the_final_extension(tmp_path, suffix, rename):
    video = tmp_path / "[Group] Show - 01 [1080p].MKV"
    video.write_bytes(b"video")
    remote_stem = "[Group] Show - 01.WEB.JA"
    client = DownloadClient(remote_stem + suffix)
    expected_stem = video.stem + ".group.ja" if rename else remote_stem
    expected = tmp_path / (expected_stem + suffix.lower())

    result = invoke(tmp_path, client, "--rename" if rename else "--no-rename")

    assert result.exit_code == 0
    assert result.stdout == ""
    assert client.downloaded == [expected]
    assert expected.read_bytes() == b"subtitle"
    assert video.read_bytes() == b"video"
    assert sorted(tmp_path.iterdir()) == sorted([video, expected])


def test_normalized_output_is_used_for_skip_existing(tmp_path):
    (tmp_path / "[Group] Show - 01.mkv").touch()
    existing = tmp_path / "[Group] Show - 01.srt"
    existing.write_bytes(b"existing")
    client = DownloadClient("[Group] Show - 01.SRT")

    result = invoke(tmp_path, client, "--no-rename")

    assert result.exit_code == 0
    assert client.downloaded == []
    assert existing.read_bytes() == b"existing"
    assert "  skipped     E01  [Group] Show - 01.SRT" in result.stderr.splitlines()
    assert not (tmp_path / client.file.name).exists()


@pytest.mark.parametrize("group", ["My／Group", "My＼Group"])
def test_rename_keeps_fullwidth_separators_in_the_sidecar_name(
    tmp_path: Path, group: str
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = DownloadClient(f"[{group}] Show - 01.srt")

    result = invoke(tmp_path, client, "--rename")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [tmp_path / f"Show - 01.{group.lower()}.ja.srt"]


def test_ffsubsync_args_are_ignored_without_sync(tmp_path):
    (tmp_path / "[Group] Show - 01.mkv").touch()
    client = DownloadClient("[Group] Show - 01.srt")

    result = invoke(tmp_path, client, "--ffsubsync-args", "--no-fix-framerate")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [tmp_path / "[Group] Show - 01.srt"]
    assert "synced" not in result.stderr


def test_sync_with_an_ffmpeg_path_does_not_need_ffmpeg_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = DownloadClient("[Group] Show - 01.srt")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        postprocess,
        "sync_subtitle",
        lambda *args, **kwargs: postprocess.AlignmentResult(None, None),
    )

    result = invoke(
        tmp_path, client, "--sync", "--ffsubsync-args", "--ffmpeg-path /opt/ffmpeg"
    )

    assert result.exit_code == 0, result.stderr
    assert "synced" in result.stderr


def remote_file(name: str, modified: str = "2026-01-01T00:00:00Z") -> FileEntry:
    return FileEntry(
        url="https://example.invalid/" + name,
        name=name,
        size=8,
        last_modified=modified,
    )


class BatchClient:
    api_key = "fixture-key"

    def __init__(
        self,
        files: list[FileEntry],
        payloads: dict[str, bytes] | None = None,
        failures: dict[str, Exception] | None = None,
    ):
        self.files = files
        self.payloads = payloads or {}
        self.failures = failures or {}
        self.downloaded: list[tuple[str, Path]] = []

    def get_entry(self, entry_id: int) -> Entry:
        return Entry(entry_id, "Show", "2026-01-01T00:00:00Z")

    def get_files(self, entry_id: int) -> list[FileEntry]:
        return self.files

    def download_file(self, url: str, dest: Path) -> None:
        if url in self.failures:
            raise self.failures[url]
        dest.write_bytes(self.payloads.get(url, b"subtitle"))
        self.downloaded.append((url, dest))


def test_overwrite_writes_only_highest_ranked_candidate_per_target(tmp_path):
    (tmp_path / "Show - 01.mkv").touch()
    target = tmp_path / "Show - 01.group.ja.srt"
    target.write_bytes(b"stale")
    older = remote_file("[Group] Show - 01.srt", "2026-01-01T00:00:00Z")
    newer = remote_file("[Group] Show - 01 v2.srt", "2026-02-01T00:00:00Z")
    client = BatchClient(
        [older, newer],
        payloads={newer.url: b"newer", older.url: b"older"},
    )

    result = invoke(tmp_path, client, "--all", "--rename", "--overwrite")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [(newer.url, target)]
    assert target.read_bytes() == b"newer"
    assert result.stderr.splitlines()[1:] == [
        f"  downloaded  E01  {newer.name}",
        f"  skipped     E01  {older.name}",
        "",
        "1 downloaded, 1 skipped",
    ]


def test_overwrite_deduplicates_normalized_extension_collisions(tmp_path):
    (tmp_path / "[Group] Show - 01.mkv").touch()
    target = tmp_path / "[Group] Show - 01.srt"
    older = remote_file("[Group] Show - 01.srt", "2026-01-01T00:00:00Z")
    newer = remote_file("[Group] Show - 01.SRT", "2026-02-01T00:00:00Z")
    client = BatchClient(
        [older, newer],
        payloads={newer.url: b"upper", older.url: b"lower"},
    )

    result = invoke(tmp_path, client, "--all", "--no-rename", "--overwrite")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [(newer.url, target)]
    assert target.read_bytes() == b"upper"
    assert result.stderr.splitlines()[1:] == [
        f"  downloaded  E01  {newer.name}",
        f"  skipped     E01  {older.name}",
        "",
        "1 downloaded, 1 skipped",
    ]


def test_failed_download_does_not_block_lower_ranked_candidate(tmp_path):
    (tmp_path / "Show - 01.mkv").touch()
    target = tmp_path / "Show - 01.group.ja.srt"
    first = remote_file("[Group] Show - 01 v3.srt", "2026-03-01T00:00:00Z")
    second = remote_file("[Group] Show - 01 v2.srt", "2026-02-01T00:00:00Z")
    third = remote_file("[Group] Show - 01.srt", "2026-01-01T00:00:00Z")
    client = BatchClient(
        [third, first, second],
        payloads={second.url: b"second", third.url: b"third"},
        failures={first.url: JimakuError(503, "unavailable")},
    )

    result = invoke(tmp_path, client, "--all", "--rename", "--overwrite")

    assert result.exit_code == 1
    assert client.downloaded == [(second.url, target)]
    assert target.read_bytes() == b"second"
    assert result.stderr.splitlines()[1:] == [
        f"  failed      E01  HTTP 503: {first.name}",
        f"  downloaded  E01  {second.name}",
        f"  skipped     E01  {third.name}",
        "",
        "1 downloaded, 1 skipped, 1 failed",
    ]


def test_overwrite_skips_target_already_written_for_earlier_video(tmp_path):
    (tmp_path / "Show - 01.mkv").touch()
    (tmp_path / "Show - 01.mp4").touch()
    target = tmp_path / "Show - 01.group.ja.srt"
    subtitle = remote_file("[Group] Show - 01.srt")
    client = BatchClient([subtitle], payloads={subtitle.url: b"once"})

    result = invoke(tmp_path, client, "--rename", "--overwrite")

    assert result.exit_code == 0, result.stderr
    assert client.downloaded == [(subtitle.url, target)]
    assert target.read_bytes() == b"once"
    assert result.stderr.splitlines()[1:] == [
        f"  downloaded  E01  {subtitle.name}",
        f"  skipped     E01  {subtitle.name}",
        "",
        "1 downloaded, 1 skipped",
    ]
