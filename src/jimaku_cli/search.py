"""Interactive setup; stdout contains only the resulting download command."""

import os
import re
import shlex
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Annotated, Literal

import typer
from iterfzf import BUNDLED_EXECUTABLE

from .api import TRANSFER_ERRORS, Entry, JimakuClient
from .download import (
    DEFAULT_DOWNLOAD_ALL,
    DEFAULT_FFSUBSYNC_ARGS,
    DEFAULT_OVERWRITE,
    DEFAULT_PREFER_FORMAT,
    DEFAULT_RENAME,
    DEFAULT_SYNC,
    VIDEO_EXTS,
    download,
    filter_release,
)
from .output import describe, inline, log_error
from .parser import (
    Listing,
    parse_episode,
    parse_episode_range,
    parse_release,
    parse_titles,
    video_episode,
)
from .state import Quiet, State, Verbose

app = typer.Typer()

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
    anime: Annotated[
        bool,
        typer.Option(
            "--anime/--no-anime",
            # Leading space attaches --drama as a secondary (false) flag.
            " /--drama",
            envvar="JIMAKU_SEARCH_ANIME",
            help="Search anime entries; --no-anime or --drama searches live action.",
        ),
    ] = True,
    rename: Annotated[
        bool,
        typer.Option(
            "--rename/--no-rename",
            "-r",
            envvar="JIMAKU_SEARCH_RENAME",
            help="Rename subtitles to match their video files.",
        ),
    ] = DEFAULT_RENAME,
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
    prefer_format: Annotated[
        Literal["srt", "ass", "ssa", "vtt", "sub"],
        typer.Option(
            case_sensitive=False,
            envvar="JIMAKU_SEARCH_PREFER_FORMAT",
            help=(
                "Preferred subtitle format within each release; "
                "other formats remain eligible."
            ),
        ),
    ] = DEFAULT_PREFER_FORMAT,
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
    first = videos[0]
    queries = parse_titles(first.name)
    if not queries:
        log_error(f"could not determine a title from {first.name}")
    entries = find_entries(client, queries, anime=anime)
    while True:
        key, selected = choose(
            "Entry",
            [f"{entry.name} (ID {entry.id})" for entry in entries],
            keys={"ctrl-r": "Ctrl-R: new search"},
        )
        if key == "ctrl-r":
            # A manual search skips any remaining automatic title.
            entries = find_entries(client, [], anime=anime)
            continue
        [entry_index] = selected
        entry = entries[entry_index]
        try:
            listing = Listing.fetch(client, entry)
        except TRANSFER_ERRORS as exc:
            log_error(f"could not retrieve files for entry {entry.id}: {describe(exc)}")
            raise typer.Exit(1) from exc
        releases = choose_releases(listing, videos, prefer_format)
        if releases is not None:
            break

    command: list[str] = ["jimaku", "download", str(directory), "--id", str(entry.id)]
    for release in releases:
        command.extend(["--release", release])
    if prefer_format != DEFAULT_PREFER_FORMAT:
        command.extend(["--prefer-format", prefer_format])
    for name, enabled, default in (
        ("all", download_all, DEFAULT_DOWNLOAD_ALL),
        ("rename", rename, DEFAULT_RENAME),
        ("overwrite", overwrite, DEFAULT_OVERWRITE),
        ("sync", sync, DEFAULT_SYNC),
    ):
        if enabled != default:
            command.append(f"--{'' if enabled else 'no-'}{name}")
    if sync and ffsubsync_args.strip():
        command.extend(["--ffsubsync-args", ffsubsync_args])
    # Preserve shell argument data; echo strips ANSI sequences on redirected stdout.
    sys.stdout.write(shlex.join(command) + "\n")
    if run_download:
        download(
            ctx,
            entry_id=entry.id,
            directory=directory,
            release=releases,
            prefer_format=prefer_format,
            download_all=download_all,
            rename=rename,
            overwrite=overwrite,
            sync=sync,
            ffsubsync_args=ffsubsync_args,
        )


def find_entries(
    client: JimakuClient, queries: list[str], *, anime: bool
) -> list[Entry]:
    """Search queries in order (consuming them), then manual titles, until one finds entries."""
    while True:
        if queries:
            query: str = queries.pop(0)
        else:
            # Keep the prompt and input echo out of the command payload.
            with redirect_stdout(sys.stderr):
                query = typer.prompt("Search title", err=True).strip()
            if not query:
                continue
        typer.echo(f"Searching for {inline(query)}…", err=True)
        try:
            entries = client.search_entries(query=query, anime=anime)
        except TRANSFER_ERRORS as exc:
            log_error(f"could not search entries: {describe(exc)}")
            raise typer.Exit(1) from exc
        if entries:
            return entries
        message = f"no entries found for {query!r}"
        if anime:
            message += ". Use --no-anime or --drama to search live action."
        log_error(message)


def choose_releases(
    listing: Listing,
    videos: list[Path],
    prefer_format: str,
) -> list[str] | None:
    """Prompt only for episodes the releases so far miss; None means choose another entry."""
    releases: list[str] = []
    failed = False
    for video in videos:
        try:
            episode = video_episode(video.name, movie=listing.movie)
        except ValueError:
            log_error(f"{video.name}: could not determine an episode number")
            failed = True
            continue
        files = listing.for_episode(episode)
        if releases and filter_release(
            files, releases, prefer_format, movie=listing.movie
        ):
            continue
        candidates = filter_release(files, [], prefer_format, movie=listing.movie)
        if not candidates:
            log_error(f"{video.name}: no subtitles available")
            continue
        typer.echo(f"Subtitles for {inline(video.name)}:", err=True)
        keys = {"esc": "Esc: back to entries"}
        if releases:
            keys["ctrl-x"] = "Ctrl-X: finish with earlier releases"
        key, selected = choose(
            "Subtitle release",
            [file.name for file in candidates],
            multi=True,
            keys=keys,
        )
        if key == "esc":
            return None
        if key == "ctrl-x":
            # Later episodes need no prompt; download reports any still missing.
            break
        for index in selected:
            pattern = release_pattern(candidates[index].name, movie=listing.movie)
            if pattern not in releases:
                releases.append(pattern)
    if failed:
        raise typer.Exit(1)
    if not releases:
        log_error("no subtitle releases selected; no command generated")
        raise typer.Exit(1)
    return releases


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
    # The shared matcher already filters extensions; format remains a preference.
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
    multi: bool = False,
    keys: dict[str, str] | None = None,
) -> tuple[str, list[int]]:
    """Choose by hidden index; return the extra key pressed ("" for Enter) and indices.

    `keys` maps extra fzf keys to header hints; an extra key returns no indices.
    fzf's UI uses stderr, not the command payload.
    """
    keys = keys or {}
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in {"FZF_DEFAULT_OPTS", "FZF_DEFAULT_OPTS_FILE"}
    }
    header = (
        "Tab/Shift-Tab: mark in priority order; Enter: accept"
        if multi
        else "Type to filter; Enter: select"
    )
    # Key hints get their own line; fzf truncates long header lines on narrow terminals.
    header += "\n" + "; ".join(
        [*keys.values(), "Ctrl-C: cancel" if "esc" in keys else "Esc: cancel"]
    )
    try:
        # iterfzf's callable waits before reading stdout and can fill the result pipe.
        # run() uses communicate() to drain it while fzf is still running.
        process = subprocess.run(
            [
                str(BUNDLED_EXECUTABLE or "fzf"),
                "--multi" if multi else "--no-multi",
                "--sort",
                f"--prompt={message}: ",
                f"--header={header}",
                "--delimiter=\t",
                "--with-nth=2..",
                "--height=40%",
                "--layout=reverse",
                *((f"--expect={','.join(keys)}",) if keys else ()),
            ],
            input="".join(
                f"{index}\t{inline(label)}\n" for index, label in enumerate(labels)
            ).encode("utf-8"),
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
    output = process.stdout
    if keys:
        line, _, output = output.partition(b"\n")
        key = line.decode()
        # fzf exits 1 if the local filter has no matches, even with an expected key.
        if key in keys and process.returncode in (0, 1):
            return key, []
    if process.returncode != 0 or not output:
        raise typer.Abort()
    return "", [int(row.split(b"\t", 1)[0]) for row in output.splitlines()]
