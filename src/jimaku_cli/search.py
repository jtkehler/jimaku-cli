"""Interactive setup; stdout contains only the resulting download command."""

import os
import re
import shlex
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Annotated, Literal

import anitopy
import guessit
import typer
from iterfzf import BUNDLED_EXECUTABLE

from .api import TRANSFER_ERRORS, Entry, JimakuClient
from .colorscheme import FZF_COLORS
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
from .parser import Listing, is_episode_type, parse_episode, parse_release
from .state import Quiet, State, Verbose

app = typer.Typer()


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
            help="Directory of video files to set up.",
        ),
    ] = Path("."),
    run_download: Annotated[
        bool,
        typer.Option(
            "--download/--no-download",
            "-d",
            envvar="JIMAKU_SEARCH_DOWNLOAD",
            help="Also download subtitles after setup; otherwise only print the command.",
        ),
    ] = False,
    anime: Annotated[
        bool,
        typer.Option(
            envvar="JIMAKU_SEARCH_ANIME",
            help="Search anime entries; --no-anime searches live action.",
        ),
    ] = True,
    prefer_format: Annotated[
        Literal["srt", "ass", "ssa", "vtt", "sub"],
        typer.Option(
            case_sensitive=False,
            envvar="JIMAKU_SEARCH_PREFER_FORMAT",
            help="Preferred format within each release.",
        ),
    ] = DEFAULT_PREFER_FORMAT,
    download_all: Annotated[
        bool,
        typer.Option(
            "--all/--no-all",
            envvar="JIMAKU_SEARCH_ALL",
            help="Download every matching subtitle.",
        ),
    ] = DEFAULT_DOWNLOAD_ALL,
    rename: Annotated[
        bool,
        typer.Option(
            "--rename/--no-rename",
            "-r",
            envvar="JIMAKU_SEARCH_RENAME",
            help="Name subtitles after their video files.",
        ),
    ] = DEFAULT_RENAME,
    overwrite: Annotated[
        bool,
        typer.Option(
            envvar="JIMAKU_SEARCH_OVERWRITE",
            help="Re-download existing subtitles.",
        ),
    ] = DEFAULT_OVERWRITE,
    sync: Annotated[
        bool,
        typer.Option(
            "--sync/--no-sync",
            "-s",
            envvar="JIMAKU_SEARCH_SYNC",
            help="Align subtitles to the video's audio.",
        ),
    ] = DEFAULT_SYNC,
    ffsubsync_args: Annotated[
        str,
        typer.Option(
            envvar="JIMAKU_SEARCH_FFSUBSYNC_ARGS",
            help="Extra ffsubsync options as one quoted string; used only with --sync.",
        ),
    ] = DEFAULT_FFSUBSYNC_ARGS,
    quiet: Quiet = False,
    verbose: Verbose = False,
) -> None:
    """Choose an entry and releases; print a download command and optionally run it."""
    state: State = ctx.obj
    client = state.client
    try:
        videos: list[tuple[Path, int | None]] = [
            (path, parse_episode(path.name))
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
    videos.sort(key=lambda item: (item[1] is None, item[1] or 0, item[0].name))
    first = videos[0][0]
    titles: list[object] = [
        (anitopy.parse(first.name) or {}).get("anime_title"),
        guessit.guessit(first.name).get("title"),
    ]
    if not anime:
        titles.reverse()
    queries: list[str] = []
    for title in titles:
        if isinstance(title, str) and title.strip() and title not in queries:
            queries.append(title)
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


def find_entries(client: JimakuClient, queries: list[str], *, anime: bool) -> list[Entry]:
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
            message += ". Use --no-anime to search live action."
        log_error(message)


def choose_releases(
    listing: Listing,
    videos: list[tuple[Path, int | None]],
    prefer_format: str,
) -> list[str] | None:
    """Prompt only for episodes the releases so far miss; None means choose another entry."""
    releases: list[str] = []
    failed = False
    for video, episode in videos:
        if episode is None and is_episode_type(video.name):
            log_error(f"{video.name}: could not determine an episode number")
            failed = True
            continue
        files = listing.for_episode(episode)
        if releases and filter_release(files, releases, prefer_format):
            continue
        candidates = filter_release(files, [], prefer_format)
        if not candidates:
            log_error(f"{video.name}: no subtitles available")
            continue
        typer.echo(f"Subtitles for {inline(video.name)}:", err=True)
        keys = {"esc": "Esc: back to entries"}
        if releases:
            keys["ctrl-x"] = "Ctrl-X: finish with earlier releases"
        key, selected = choose(
            "Subtitle release", [file.name for file in candidates], multi=True, keys=keys
        )
        if key == "esc":
            return None
        if key == "ctrl-x":
            # Later episodes need no prompt; download reports any still missing.
            break
        for index in selected:
            pattern = release_pattern(candidates[index].name)
            if pattern not in releases:
                releases.append(pattern)
    if failed:
        raise typer.Exit(1)
    if not releases:
        log_error("no subtitle releases selected; no command generated")
        raise typer.Exit(1)
    return releases


def release_pattern(filename: str) -> str:
    """Keep a parsed release, or match the stem with its episode generalized."""
    release = parse_release(filename)
    if release and not release.startswith("re:"):
        return release
    stem = Path(filename).stem
    pattern = re.escape(stem)
    episode = (anitopy.parse(filename) or {}).get("episode_number")
    if isinstance(episode, str) and episode.isdecimal():
        # Version suffixes stay literal; only the episode digits are candidates.
        candidates = list(
            re.finditer(
                rf"(?<!\w)(?:S\d+E)?({episode})(?:v\d+)?(?!\w)",
                stem,
                re.IGNORECASE,
            )
        )
        if len(candidates) == 1:
            start, end = candidates[0].span(1)
            episode_matches = guessit.guessit(filename, {"advanced": True}).get(
                "episode", []
            )
            if not isinstance(episode_matches, list):
                episode_matches = [episode_matches]
            if any(item.span == (start, end) for item in episode_matches):
                pattern = re.escape(stem[:start]) + r"\d+" + re.escape(stem[end:])
    # The shared matcher already filters extensions; format remains a preference.
    return "re:^" + pattern + r"\.[^.]+$"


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
    color = (
        "--no-color"
        if env.get("NO_COLOR") or env.get("TERM") == "dumb"
        else f"--color={FZF_COLORS}"
    )
    header = (
        "Tab/Shift-Tab: mark in priority order; Enter: accept"
        if multi
        else "Type to search; Enter: select"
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
                color,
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
