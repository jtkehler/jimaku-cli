from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from jimaku_cli import postprocess
from jimaku_cli.postprocess import (
    AlignError,
    AlignmentResult,
    sync_subtitle,
    temporary_path,
)


def test_temporary_path_reserves_unique_siblings(tmp_path: Path) -> None:
    subtitle = tmp_path / ("あ" * 82 + ".SRT")
    first = temporary_path(subtitle, "ffsubsync")
    second = temporary_path(subtitle, "ffsubsync")
    try:
        assert first != second
        assert first.parent == second.parent == subtitle.parent
        assert first.suffix == second.suffix == subtitle.suffix.casefold()
        assert first.exists() and second.exists()
        assert all(len(os.fsencode(path.name)) <= 255 for path in (first, second))
    finally:
        first.unlink(missing_ok=True)
        second.unlink(missing_ok=True)


class StubParser:
    def parse_args(self, arguments: list[str]) -> Path:
        return Path(arguments[arguments.index("-o") + 1])


def test_sync_subtitle_replaces_from_a_written_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subtitle = tmp_path / "dialogue.SRT"
    subtitle.write_text("original")
    subtitle.chmod(0o640)
    video = tmp_path / "video.mkv"
    video.touch()

    def run(output: Path) -> dict[str, bool]:
        assert output.suffix == ".srt"
        output.write_text("synced")
        return {"sync_was_successful": True}

    monkeypatch.setattr(
        "jimaku_cli.postprocess._load_ffsubsync",
        lambda: (SimpleNamespace(run=run), StubParser),
    )

    sync_subtitle(subtitle, video)

    assert subtitle.read_text() == "synced"
    assert subtitle.stat().st_mode & 0o777 == 0o640
    assert not list(tmp_path.glob(".ffsubsync-*"))


def test_sync_subtitle_does_not_replace_with_an_empty_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subtitle = tmp_path / "dialogue.srt"
    subtitle.write_text("original")
    video = tmp_path / "video.mkv"
    video.touch()
    monkeypatch.setattr(
        "jimaku_cli.postprocess._load_ffsubsync",
        lambda: (
            SimpleNamespace(run=lambda _: {"sync_was_successful": True}),
            StubParser,
        ),
    )

    with pytest.raises(AlignError):
        sync_subtitle(subtitle, video)

    assert subtitle.read_text() == "original"
    assert not list(tmp_path.glob(".ffsubsync-*"))


def test_sync_subtitle_cleans_up_when_argument_parsing_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subtitle = tmp_path / "dialogue.srt"
    subtitle.write_text("original")
    video = tmp_path / "video.mkv"
    video.touch()

    class BrokenParser:
        def parse_args(self, _arguments: list[str]) -> None:
            raise RuntimeError("bad arguments")

    monkeypatch.setattr(
        "jimaku_cli.postprocess._load_ffsubsync",
        lambda: (None, BrokenParser),
    )

    with pytest.raises(RuntimeError, match="bad arguments"):
        sync_subtitle(subtitle, video)

    assert subtitle.read_text() == "original"
    assert not list(tmp_path.glob(".ffsubsync-*"))


@pytest.mark.parametrize(
    ("ffsubsync_args", "expected"),
    [
        ("", []),
        (" \t ", []),
        (
            (
                "--reference-stream 0:s:2 --reference-stream 0:s:1 --no-fix-framerate "
                "--apply-offset-seconds -1.5 --ffmpeg-path '/opt/my ffmpeg/bin'"
            ),
            [
                "--reference-stream",
                "0:s:2",
                "--reference-stream",
                "0:s:1",
                "--no-fix-framerate",
                "--apply-offset-seconds",
                "-1.5",
                "--ffmpeg-path",
                "/opt/my ffmpeg/bin",
            ],
        ),
    ],
)
def test_sync_subtitle_appends_split_ffsubsync_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ffsubsync_args: str,
    expected: list[str],
) -> None:
    subtitle = tmp_path / "dialogue.srt"
    subtitle.write_text("original")
    video = tmp_path / "video.mkv"
    video.touch()
    parsed: list[list[str]] = []

    class RecordingParser:
        def parse_args(self, arguments: list[str]) -> Path:
            parsed.append(arguments)
            return Path(arguments[arguments.index("-o") + 1])

    def run(output: Path) -> dict[str, bool]:
        output.write_text("synced")
        return {"sync_was_successful": True}

    monkeypatch.setattr(
        "jimaku_cli.postprocess._load_ffsubsync",
        lambda: (SimpleNamespace(run=run), RecordingParser),
    )

    sync_subtitle(subtitle, video, ffsubsync_args=ffsubsync_args)

    [arguments] = parsed
    assert arguments[:4] == [str(video), "-i", str(subtitle), "-o"]
    assert arguments[5:] == ["--skip-sync-on-low-quality", *expected]
    assert subtitle.read_text() == "synced"


def cues(shift: float) -> str:
    """Sixty SRT cues at irregular intervals, moved `shift` seconds."""

    def stamp(seconds: float) -> str:
        minutes, seconds = divmod(seconds, 60)
        return f"00:{int(minutes):02d}:{seconds:06.3f}".replace(".", ",")

    blocks: list[str] = []
    start = 5.0
    for index in range(60):
        length = 1.0 + index % 4 * 0.5
        begin, end = stamp(start + shift), stamp(start + shift + length)
        blocks.append(f"{index + 1}\n{begin} --> {end}\nline {index + 1}\n")
        start += length + 2.0 + index * 7 % 11
    return "\n".join(blocks)


@pytest.fixture
def late_subtitle(tmp_path: Path) -> tuple[Path, Path]:
    """A subtitle 40 s behind its reference, which is past ffsubsync's 30 s limit.

    The reference is a subtitle file, so real ffsubsync runs without ffmpeg.
    """
    reference = tmp_path / "reference.srt"
    reference.write_text(cues(0))
    subtitle = tmp_path / "late.srt"
    subtitle.write_text(cues(40))
    return subtitle, reference


def test_sync_subtitle_keeps_the_download_when_ffsubsync_rejects_the_alignment(
    late_subtitle: tuple[Path, Path],
) -> None:
    subtitle, reference = late_subtitle

    with pytest.raises(AlignError):
        sync_subtitle(subtitle, reference)

    assert subtitle.read_text() == cues(40)
    assert not list(subtitle.parent.glob(".ffsubsync-*"))


def test_sync_subtitle_lets_ffsubsync_args_change_the_quality_limits(
    late_subtitle: tuple[Path, Path],
) -> None:
    subtitle, reference = late_subtitle

    result = sync_subtitle(
        subtitle, reference, ffsubsync_args="--quality-max-offset-seconds 60"
    )

    assert result.offset_seconds == pytest.approx(-40, abs=0.05)
    assert result.framerate_scale_factor == pytest.approx(1)
    assert "00:00:05,000 --> 00:00:06,000" in subtitle.read_text()


def test_alignment_has_no_metadata_when_ffsubsync_reports_none(tmp_path, monkeypatch):
    """--extract-subs-from-stream succeeds without an offset or a scale."""
    subtitle = tmp_path / "Show.srt"
    subtitle.write_text("original")

    def backend(output):
        output.write_text("extracted")
        return {
            "sync_was_successful": True,
            "offset_seconds": None,
            "framerate_scale_factor": None,
        }

    monkeypatch.setattr(
        postprocess,
        "_load_ffsubsync",
        lambda: (SimpleNamespace(run=backend), StubParser),
    )
    result = sync_subtitle(subtitle, tmp_path / "Show.mkv")
    assert result == AlignmentResult(None, None)


@pytest.mark.parametrize("fails", [False, True])
def test_what_ffsubsync_writes_to_stderr_is_captured(
    tmp_path, monkeypatch, capsys, fails
):
    """Its tqdm bar would otherwise draw over the spinner, and into cron mail."""
    subtitle = tmp_path / "Show.srt"
    subtitle.write_text("original")
    stderr = sys.stderr

    def backend(output):
        print("native progress bar", file=sys.stderr)
        if fails:
            raise KeyboardInterrupt
        output.write_text("synced")
        return {"sync_was_successful": True}

    monkeypatch.setattr(
        postprocess,
        "_load_ffsubsync",
        lambda: (SimpleNamespace(run=backend), StubParser),
    )

    if fails:
        with pytest.raises(KeyboardInterrupt):
            sync_subtitle(subtitle, tmp_path / "Show.mkv")
    else:
        sync_subtitle(subtitle, tmp_path / "Show.mkv")

    assert sys.stderr is stderr
    captured = capsys.readouterr()
    assert captured.out == captured.err == ""
    assert subtitle.read_text() == ("original" if fails else "synced")
    assert not list(tmp_path.glob(".ffsubsync-*"))
