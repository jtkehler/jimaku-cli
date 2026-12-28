"""Interactive setup; stdout contains only the resulting download command."""

import logging
import os
import re
import shlex
import subprocess
import sys
import sysconfig
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated

import typer

from .api import TRANSFER_ERRORS, Entry, JimakuClient
from .download import (
    DEFAULT_DOWNLOAD_ALL,
    DEFAULT_FFSUBSYNC_ARGS,
    DEFAULT_OVERWRITE,
    DEFAULT_RELEASE_TAG,
    DEFAULT_RENAME,
    DEFAULT_SYNC,
    VIDEO_EXTS,
    SubtitleFormat,
    download,
    filter_release,
)
from .output import describe, inline, log_error
from .parser import (
    Listing,
    parse_episode,
    parse_episode_range,
    parse_release,
    parse_title,
    video_episode,
)
from .state import Quiet, State, Verbose

logger = logging.getLogger(__name__)
app = typer.Typer()

# fzf-bin installs fzf beside `jimaku` and has no Python module that could locate it.
FZF_EXECUTABLE = Path(
    sysconfig.get_path("scripts"), "fzf.exe" if os.name == "nt" else "fzf"
)

# Capture only the episode digits, keeping season prefixes and revisions literal.
EPISODE_DIGITS = re.compile(
    r"(?<![a-zａ-ｚ\d])(?:[sｓ]\d+[eｅ]|[eｅ][pｐ]?)?(\d+)(?:[vｖ]\d+)?(?![a-zａ-ｚ\d])",
    re.IGNORECASE,
)


@app.command()
def search(
    ctx: typer.Context,
    directory: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            readable=True,
            resolve_path=True,
            help="Directory of video files to subtitle.",
        ),
    ] = Path("."),
    run_download: Annotated[
        bool,
        typer.Option(
            "--download/--no-download",
            "-d",
            envvar="JIMAKU_SEARCH_DOWNLOAD",
            help="Run the download after printing the command.",
        ),
    ] = False,
    rename: Annotated[
        bool,
        typer.Option(
            "--rename/--no-rename",
            "-r",
            envvar="JIMAKU_SEARCH_RENAME",
            help="Rename subtitles to match their video files.",
        ),
    ] = DEFAULT_RENAME,
    release_tag: Annotated[
        bool,
        typer.Option(
            envvar="JIMAKU_SEARCH_RELEASE_TAG",
            help="Add a release suffix to renamed filenames; ignored without --rename.",
        ),
    ] = DEFAULT_RELEASE_TAG,
    sync: Annotated[
        bool,
        typer.Option(
            "--sync/--no-sync",
            "-s",
            envvar="JIMAKU_SEARCH_SYNC",
            help="Sync subtitle timing to the video with ffsubsync.",
        ),
    ] = DEFAULT_SYNC,
    ffsubsync_args: Annotated[
        str,
        typer.Option(
            envvar="JIMAKU_SEARCH_FFSUBSYNC_ARGS",
            help="Extra ffsubsync options as one quoted string; ignored without --sync.",
        ),
    ] = DEFAULT_FFSUBSYNC_ARGS,
    overwrite: Annotated[
        bool,
        typer.Option(
            envvar="JIMAKU_SEARCH_OVERWRITE",
            help="Overwrite existing output files instead of skipping them.",
        ),
    ] = DEFAULT_OVERWRITE,
    download_all: Annotated[
        bool,
        typer.Option(
            "--all/--no-all",
            envvar="JIMAKU_SEARCH_ALL",
            help="Download every matching subtitle instead of only the best match.",
        ),
    ] = DEFAULT_DOWNLOAD_ALL,
    quiet: Quiet = False,
    verbose: Verbose = False,
) -> None:
    """Choose an entry and releases; print a download command and optionally run it."""
    state: State = ctx.obj
    client = state.client
    try:
        videos = [
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in VIDEO_EXTS
        ]
    except OSError as exc:
        log_error(f"could not read {directory}: {exc}")
        raise typer.Exit(1) from exc
    if not videos:
        log_error(f"no video files in {directory}")
        raise typer.Exit(1)
    # Numbered episodes first; numberless movies/specials last, ordered by name.
    videos.sort(
        key=lambda path: ((ep := parse_episode(path.name)) is None, ep or 0, path.name)
    )
    query = parse_title(videos[0].name) or ""
    entries = fetch_entries(client, query)
    if not entries:
        query, entries = "", fetch_entries(client, "")
    entry_filter = ""
    while True:
        entry, entry_filter = choose_entry(entries, query, entry_filter=entry_filter)
        if entry is None:  # Ctrl-R
            query, entries = "", fetch_entries(client, "")
            continue
        try:
            listing = Listing.fetch(client, entry)
        except TRANSFER_ERRORS as exc:
            log_error(f"could not retrieve files for entry {entry.id}: {describe(exc)}")
            raise typer.Exit(1) from exc
        choices = choose_releases(listing, videos, title=entry.name)
        if choices is not None:
            releases, formats = choices
            break

    command: list[str] = ["jimaku", "download", str(directory), "--id", str(entry.id)]
    for release in releases:
        command.extend(["--release", release])
    for subtitle_format in formats:
        command.extend(["--format", subtitle_format])
    for name, enabled, default in (
        ("all", download_all, DEFAULT_DOWNLOAD_ALL),
        ("rename", rename, DEFAULT_RENAME),
        *([("release-tag", release_tag, DEFAULT_RELEASE_TAG)] if rename else []),
        ("overwrite", overwrite, DEFAULT_OVERWRITE),
        ("sync", sync, DEFAULT_SYNC),
    ):
        if enabled != default:
            command.append(f"--{'' if enabled else 'no-'}{name}")
    if sync and ffsubsync_args.strip():
        command.extend(["--ffsubsync-args", ffsubsync_args])
    # Preserve shell argument data; echo strips ANSI sequences on redirected stdout.
    print(shlex.join(command), flush=run_download)
    if run_download:
        print(file=sys.stderr)
        download(
            ctx,
            entry_id=entry.id,
            directory=directory,
            release=releases,
            formats=formats,
            download_all=download_all,
            rename=rename,
            release_tag=release_tag,
            overwrite=overwrite,
            sync=sync,
            ffsubsync_args=ffsubsync_args,
        )


def fetch_entries(client: JimakuClient, query: str) -> list[Entry]:
    """Return title matches, closest first, or the sorted catalog for an empty query."""
    try:
        anime = client.search_entries(query=query, anime=True)
        live_action = client.search_entries(query=query, anime=False)
    except TRANSFER_ERRORS as exc:
        log_error(f"could not search entries: {describe(exc)}")
        raise typer.Exit(1) from exc
    entries = anime + live_action
    if query:
        # Ties keep this order: anime first, then Jimaku's own ranking.
        return sorted(
            entries, key=lambda entry: title_similarity(query, entry), reverse=True
        )
    if not entries:
        log_error("no entries found")
        raise typer.Exit(1)
    return sorted(entries, key=lambda entry: entry.name.casefold())


def title_similarity(query: str, entry: Entry) -> float:
    """Similarity from 0 to 1 between the query and the closest of the entry's names."""
    return max(
        SequenceMatcher(None, query.casefold(), name.casefold()).ratio()
        for name in (entry.name, entry.english_name, entry.japanese_name)
        if name is not None
    )


def choose_entry(
    entries: list[Entry], query: str, *, entry_filter: str
) -> tuple[Entry | None, str]:
    """Return the chosen entry and local filter, or request the full catalog."""
    labels: list[str] = []
    for entry in entries:
        category = "anime" if entry.flags.anime else "live action"
        movie = " movie" if entry.flags.movie else ""
        details = f"({category}{movie}) ({entry.id})"
        labels.append(f"{inline(entry.name)}\t\x1b[2m{details}\x1b[0m")

    if query:
        header = f"Results for {query}"
        keys = ("ctrl-r",)
        footer = "Enter: select / Esc: cancel\nCtrl-R: all entries"
    else:
        header, keys = "All entries", ()
        footer = "Enter: select / Esc: cancel"
    key, selected, entry_filter = choose(
        "Entry",
        labels,
        header=header,
        footer=footer,
        keys=keys,
        options=("--ansi", "--delimiter=\t", "--tabstop=1", "--freeze-right=1"),
        filter_text=entry_filter,
    )
    if key == "ctrl-r":
        return None, ""
    [index] = selected
    return entries[index], entry_filter


def choose_releases(
    listing: Listing, videos: list[Path], *, title: str
) -> tuple[list[str], list[SubtitleFormat]] | None:
    """Prompt for uncovered episodes; return the picked releases and formats.

    None reopens entries. Two empty lists accept any release and format.
    """
    releases: list[str] = []
    formats: list[SubtitleFormat] = []
    errors: list[str] = []
    # Undo stack of (video_index, releases, formats, errors) before each accepted
    # prompt. Esc pops the last one; lists are copied because the walk appends to them.
    history: list[tuple[int, list[str], list[SubtitleFormat], list[str]]] = []
    next_video = 0
    while next_video < len(videos):
        video_index = next_video
        video = videos[video_index]
        next_video += 1
        try:
            episode = video_episode(video.name, movie=listing.movie)
        except ValueError:
            errors.append(f"{video.name}: could not determine an episode number")
            continue
        files = listing.for_episode(episode)
        if releases and filter_release(files, releases, formats, movie=listing.movie):
            continue
        candidates = filter_release(files, [], [], movie=listing.movie)
        if not candidates:
            logger.debug("No subtitles for %s", video.name)
            continue
        logger.debug("Choosing a release for %s", video.name)
        header = title if episode is None else f"E{episode:02d} - {title}"
        finish = (
            " -> ".join(inline(release) for release in releases)
            if releases
            else "any release"
        )
        key, selected, _ = choose(
            "Subtitle release",
            [inline(file.name) for file in candidates],
            header=header,
            footer=(
                "Enter: select / Tab: select multiple\n"
                f"Esc: back / Ctrl-X: finish ({finish})"
            ),
            multi=True,
            keys=("esc", "ctrl-x"),
        )
        if key == "esc":
            if not history:
                return None
            next_video, releases, formats, errors = history.pop()
            continue
        if key == "ctrl-x":
            break
        history.append((video_index, releases.copy(), formats.copy(), errors.copy()))
        for index in selected:
            filename = candidates[index].name
            pattern = release_pattern(filename, movie=listing.movie)
            if pattern not in releases:
                releases.append(pattern)
            subtitle_format = SubtitleFormat(
                Path(filename).suffix.lower().removeprefix(".")
            )
            if subtitle_format not in formats:
                formats.append(subtitle_format)
    else:
        if not releases and not errors:
            errors.append(f"{title}: no subtitles available for any video")
    if errors:
        for message in errors:
            log_error(message)
        raise typer.Exit(1)
    return releases, formats


def release_pattern(filename: str, *, movie: bool) -> str:
    """Keep a parsed release, or match the stem with its episode generalized."""
    release = parse_release(filename, movie=movie)
    if release and not release.startswith("re:"):
        return release
    stem = Path(filename).stem
    pattern = re.escape(stem)
    # Use the remote file's own number, before relation rules renumber it.
    episodes = None if movie else parse_episode_range(filename)
    if episodes is not None and episodes[0] == episodes[1]:
        span = _episode_span(stem, episodes[0])
        if span is not None:
            start, end = span
            pattern = re.escape(stem[:start]) + r"\d+" + re.escape(stem[end:])
    # Accept any extension: --format decides which formats are downloaded.
    return "re:^" + pattern + r"\.[^.]+$"


def _episode_span(stem: str, episode: int) -> tuple[int, int] | None:
    """Locate an unambiguous decimal run in the original, unnormalized stem."""
    spans = [match.span(1) for match in EPISODE_DIGITS.finditer(stem)]
    candidates = [(a, b) for a, b in spans if int(stem[a:b]) == episode]
    if len(candidates) != 1:
        return None
    start, end = candidates[0]
    # Adjacent numbers can be part of the title ("Akumaizer 3 001") or a list.
    for left, right in spans:
        if left == start:
            continue
        gap = stem[right:start] if left < start else stem[end:left]
        if not gap.strip(" ,\u3000，"):
            return None
    return start, end


def choose(
    message: str,
    labels: list[str],
    *,
    header: str,
    footer: str,
    multi: bool = False,
    keys: tuple[str, ...] = (),
    options: tuple[str, ...] = (),
    filter_text: str = "",
) -> tuple[str, list[int], str]:
    """Return the extra key ("" for Enter), indices in mark order and the filter.

    Callers escape label data before adding any formatting. An extra key
    discards the current marks, including when the filter has no matches.
    """
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in {"FZF_DEFAULT_OPTS", "FZF_DEFAULT_OPTS_FILE"}
    }
    try:
        # run() drains stdout while fzf is still running. Waiting for fzf to exit first
        # would deadlock once a large multi-selection fills the result pipe.
        process = subprocess.run(
            [
                str(FZF_EXECUTABLE),
                "--multi" if multi else "--no-multi",
                "--sort",
                f"--prompt={message}: ",
                "--header-first",
                f"--header={inline(header)}",
                f"--footer={footer}",
                "--accept-nth={n}",
                "--height=~40%",
                "--layout=reverse",
                "--ellipsis=… ",
                "--bind=enter:accept-non-empty",
                f"--query={filter_text}",
                "--print-query",
                *options,
                *((f"--expect={','.join(keys)}",) if keys else ()),
            ],
            input="".join(f"{label}\n" for label in labels).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=None,
            env=env,
            check=False,
        )
    except KeyboardInterrupt as exc:
        raise typer.Abort() from exc
    except OSError as exc:
        log_error(f"could not run fzf: {exc}")
        raise typer.Exit(1) from exc
    line, _, output = process.stdout.partition(b"\n")
    filter_text = line.decode()
    if keys:
        line, _, output = output.partition(b"\n")
        key = line.decode()
        # fzf exits 1 if the local filter has no matches, even with an expected key.
        if key in keys and process.returncode in (0, 1):
            return key, [], filter_text
    if process.returncode != 0 or not output:
        raise typer.Abort()
    return "", [int(row) for row in output.splitlines()], filter_text
