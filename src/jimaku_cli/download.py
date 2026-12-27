import logging
import re
import shutil
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from . import postprocess
from .api import TRANSFER_ERRORS, FileEntry
from .output import Report, cause_chain, describe, log_error
from .parser import Listing, normalize, parse_release, video_episode
from .state import Quiet, State, Verbose

logger = logging.getLogger(__name__)

VIDEO_EXTS = frozenset({".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts", ".ogm"})

LANG = "ja"


class SubtitleFormat(StrEnum):
    """Supported subtitle formats, named by their file extension."""

    srt = "srt"
    ass = "ass"
    ssa = "ssa"
    vtt = "vtt"
    sub = "sub"


DEFAULT_RELEASE: list[str] = []
DEFAULT_FORMAT: list[SubtitleFormat] = []
DEFAULT_DOWNLOAD_ALL = False
DEFAULT_RENAME = False
DEFAULT_RELEASE_TAG = True
DEFAULT_OVERWRITE = False
DEFAULT_SYNC = False
DEFAULT_FFSUBSYNC_ARGS = ""

app = typer.Typer()


@app.command()
def download(
    ctx: typer.Context,
    entry_id: Annotated[int, typer.Option("--id", help="Jimaku entry ID.")],
    directory: Annotated[
        Path, typer.Argument(help="Directory of video files to subtitle.")
    ] = Path("."),
    release: Annotated[
        list[str],
        typer.Option(
            help=(
                "Preferred release pattern, repeatable in priority order. "
                "Matched against the parsed release group or streaming service, or "
                "prefix with 're:' for a filename regex (both ignore case). "
                "Omit to accept any release."
            ),
        ),
    ] = DEFAULT_RELEASE,
    formats: Annotated[
        list[SubtitleFormat],
        typer.Option(
            "--format",
            case_sensitive=False,
            help=(
                "Subtitle format to download, repeatable in priority order. "
                "Other formats are never downloaded. "
                "Omit to accept any format."
            ),
        ),
    ] = DEFAULT_FORMAT,
    rename: Annotated[
        bool,
        typer.Option(
            "--rename/--no-rename",
            "-r",
            help="Rename subtitles to match their video files.",
        ),
    ] = DEFAULT_RENAME,
    release_tag: Annotated[
        bool,
        typer.Option(
            help="Add a release suffix to renamed filenames; ignored without --rename.",
        ),
    ] = DEFAULT_RELEASE_TAG,
    sync: Annotated[
        bool,
        typer.Option(
            "--sync/--no-sync",
            "-s",
            help="Sync subtitle timing to the video with ffsubsync.",
        ),
    ] = DEFAULT_SYNC,
    ffsubsync_args: Annotated[
        str,
        typer.Option(
            help="Extra ffsubsync options as one quoted string; ignored without --sync.",
        ),
    ] = DEFAULT_FFSUBSYNC_ARGS,
    overwrite: Annotated[
        bool,
        typer.Option(
            help="Overwrite existing output files instead of skipping them.",
        ),
    ] = DEFAULT_OVERWRITE,
    download_all: Annotated[
        bool,
        typer.Option(
            "--all/--no-all",
            help="Download every matching subtitle instead of only the best match.",
        ),
    ] = DEFAULT_DOWNLOAD_ALL,
    quiet: Quiet = False,
    verbose: Verbose = False,
):
    """Download subtitles for the video files in a directory."""
    state: State = ctx.obj
    client = state.client

    directory = directory.expanduser()
    if not directory.is_dir():
        log_error(f"{directory} is not a directory")
        raise typer.Exit(1)

    siblings = sorted(path for path in directory.iterdir() if path.is_file())
    videos = [path for path in siblings if path.suffix.lower() in VIDEO_EXTS]
    if not videos:
        log_error(f"no video files in {directory}")
        raise typer.Exit(1)

    # Before any download: the next run would skip a subtitle saved without its sync.
    if (
        sync
        and shutil.which("ffmpeg") is None
        and "--ffmpeg-path" not in ffsubsync_args
    ):
        log_error("--sync needs ffmpeg on PATH")
        raise typer.Exit(1)

    try:
        entry = client.get_entry(entry_id)
        # The resolved name: the default directory is `.`, whose own name is empty.
        report = Report(
            f"{entry.name} (https://jimaku.cc/entry/{entry_id}) -> {directory.resolve().name}/",
            quiet=state.quiet,
            live=not (state.quiet or state.verbose),
        )
        # Before the listing request, so a default run never looks hung. A quiet
        # run prints its header with the first row it shows, if there is one.
        if not state.quiet:
            report.start()
        listing = Listing.fetch(client, entry)
    except TRANSFER_ERRORS as e:
        log_error(f"could not retrieve files for entry {entry_id}: {describe(e)}")
        logger.debug("Listing failed for entry %s: %s", entry_id, cause_chain(e))
        raise typer.Exit(1) from e

    downloaded: set[Path] = set()
    for video in videos:
        try:
            episode = video_episode(video.name, movie=listing.movie)
        except ValueError:
            report.row("failed", video.name, "could not determine an episode number")
            continue
        subject = f"E{episode:02d}" if episode is not None else video.name
        candidates = listing.for_episode(episode)
        filtered = filter_release(candidates, release, formats, movie=listing.movie)
        to_download = filtered if download_all else filtered[:1]

        if not to_download:
            # Supported subtitles that the lists excluded mean the command needs
            # another look; none at all is normal for an airing series.
            excluded = filter_release(candidates, [], [], movie=listing.movie)
            report.row(
                "missing",
                subject,
                "no subtitles match --release or --format"
                if excluded
                else "no subtitles",
            )
            continue

        for file in to_download:
            output_filename = file.name
            if rename:
                provider = (
                    parse_release(file.name, movie=listing.movie)
                    if release_tag
                    else None
                )
                output_filename = output_name(video, file.name, provider)
            output_path = directory / output_filename
            # Normalize before both skip detection and processing; ffsubsync
            # derives its input format from the case-sensitive extension.
            output_path = output_path.with_suffix(output_path.suffix.lower())
            if output_path in downloaded or (output_path.exists() and not overwrite):
                report.row("skipped", subject, file.name)
                continue

            try:
                client.download_file(file.url, output_path)
            except TRANSFER_ERRORS as e:
                report.row("failed", subject, f"{describe(e)}: {file.name}")
                logger.debug("Download failed for %s: %s", file.name, cause_chain(e))
                continue
            # download_file installs the completed file atomically, so recording
            # and reporting only after it returns keeps a failed transfer from
            # claiming the target path.
            downloaded.add(output_path)
            report.row("downloaded", subject, file.name)

            if sync:
                # ffsubsync reaches ffmpeg, the filesystem and a stack of parsers, so
                # its failure modes are not worth enumerating: report and move on
                # rather than discard a subtitle that downloaded successfully. The
                # row is printed after the `with` exits, once the line is erased.
                try:
                    with report.working("syncing", subject):
                        aligned = postprocess.sync_subtitle(
                            output_path, video, ffsubsync_args=ffsubsync_args
                        )
                except Exception as e:
                    # The class, not the message: AlignError's names the renamed
                    # local file, and other messages name no file at all.
                    reason = f"alignment failed ({type(e).__name__})"
                    report.row("failed", subject, f"{reason}: {file.name}")
                    logger.debug(
                        "Alignment failed for %s", output_path.name, exc_info=True
                    )
                else:
                    report.row("synced", subject, alignment_detail(aligned))

    report.summary()
    raise typer.Exit(report.exit_code)


def alignment_detail(result: postprocess.AlignmentResult) -> str:
    """The offset and scale ffsubsync applied; it can report neither."""
    parts: list[str] = []
    if result.offset_seconds is not None:
        parts.append(f"offset {result.offset_seconds:+.3f}s")
    if result.framerate_scale_factor is not None:
        parts.append(f"scale {result.framerate_scale_factor:.3f}")
    return ", ".join(parts)


def match(pattern: str, filename: str, *, movie: bool) -> bool:
    """Return whether a subtitle matches one `--release` pattern.

    If the pattern starts with `re:`, search the original filename with the
    remaining regex. After NFKC normalization, a plain name must match the
    parsed release group exactly, or the streaming service if no group was
    found. Both checks ignore case.
    """
    if pattern.startswith("re:"):
        return re.search(pattern[3:], filename, re.IGNORECASE) is not None
    release = parse_release(filename, movie=movie)
    return release is not None and normalize(pattern).lower() == release.lower()


def filter_release(
    file_candidates: list[FileEntry],
    release_patterns: list[str],
    formats: list[SubtitleFormat],
    *,
    movie: bool,
) -> list[FileEntry]:
    """Keep subtitles in the listed releases and formats; an empty list accepts any.

    Sort by release priority, then format priority, recency and filename.
    """
    extensions = [f".{name}" for name in formats or SubtitleFormat]
    valid_subtitles = [
        file for file in file_candidates if Path(file.name).suffix.lower() in extensions
    ]
    valid_subtitles.sort(key=lambda file: file.name)
    valid_subtitles.sort(key=lambda file: file.last_modified, reverse=True)
    if formats:
        valid_subtitles.sort(
            key=lambda file: extensions.index(Path(file.name).suffix.lower())
        )
    if not release_patterns:
        return valid_subtitles
    filtered: list[FileEntry] = []
    for pattern in release_patterns:
        filtered.extend(
            file for file in valid_subtitles if match(pattern, file.name, movie=movie)
        )
    return filtered


def output_name(video: Path, remote_name: str, provider: str | None) -> str:
    """Sidecar filename: the video's stem, an optional provider, then the language.

    Language goes last because media servers scan suffix tokens right-to-left and
    take the first one that resolves as a language.
    """
    parts = [video.stem]
    if provider:
        # NFKC can turn a fullwidth slash in the release into a path separator.
        parts.append(provider.lower().replace("/", "／").replace("\\", "＼"))
    parts.append(LANG)
    return ".".join(parts) + Path(remote_name).suffix.lower()
