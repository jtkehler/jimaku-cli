"""The setup wizard emits a reproducible command, not subtitle downloads."""

import argparse
import io
import logging
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import typer
from typer.testing import CliRunner

from jimaku_cli import cli, postprocess
from jimaku_cli.api import Entry, EntryFlags, FileEntry, JimakuError
from jimaku_cli.download import match
from jimaku_cli.search import app, choose, choose_entry, fetch_entries, release_pattern

from .helpers import state

type FzfCalls = list[tuple[list[str], list[str]]]


@pytest.fixture(autouse=True)
def fzf_input(monkeypatch: pytest.MonkeyPatch) -> FzfCalls:
    """Record arguments and rows without leaving picker output on stderr.

    Supply one-based indices in mark order or an expected key per input line.
    The PTY tests exercise real filtering and keyboard input.
    """
    for name in tuple(os.environ):
        if name.startswith("JIMAKU_SEARCH_"):
            monkeypatch.delenv(name)
    calls: FzfCalls = []

    def select(
        args: list[str], *, input: bytes, **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        assert options["stdout"] == subprocess.PIPE
        assert options["stderr"] is None  # fzf needs the inherited terminal.
        assert options["check"] is False
        assert "capture_output" not in options
        rows = input.decode().splitlines()
        calls.append((args, rows))
        answer = sys.stdin.readline()
        if not answer:
            raise KeyboardInterrupt
        output = ""
        if "--print-query" in args:
            query = next(arg for arg in args if arg.startswith("--query="))
            output = query.removeprefix("--query=") + "\n"
        expected = [
            key
            for arg in args
            if arg.startswith("--expect=")
            for key in arg.removeprefix("--expect=").split(",")
        ]
        if answer.strip() in expected:
            output += answer.strip() + "\n"
        else:
            if expected:
                output += "\n"
            indices = [int(value) - 1 for value in answer.split()]
            if "--multi" not in args:
                assert len(indices) == 1, "entry selection must be single-choice"
            output += "".join(f"{index}\n" for index in indices)
        return subprocess.CompletedProcess(args, 0, stdout=output.encode())

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", select)
    return calls


class SearchClient:
    api_key = "fixture-key"

    def __init__(self, listing: list[FileEntry] | Exception) -> None:
        self.entries: list[Entry] = [
            Entry(42, "Show", "2026-01-01T00:00:00Z", EntryFlags(anime=True))
        ]
        self.listing = listing
        self.searched: list[tuple[str, bool]] = []
        self.listed: list[int] = []

    def search_entries(self, query: str, *, anime: bool) -> list[Entry]:
        self.searched.append((query, anime))
        return [entry for entry in self.entries if entry.flags.anime == anime]

    def get_entry(self, entry_id: int) -> Entry:
        return next(entry for entry in self.entries if entry.id == entry_id)

    def get_files(self, entry_id: int) -> list[FileEntry]:
        self.listed.append(entry_id)
        if isinstance(self.listing, Exception):
            raise self.listing
        return self.listing

    def download_file(self, *_args: object) -> None:
        raise AssertionError("search must not download files")


def subtitle(name: str) -> FileEntry:
    return FileEntry(
        "https://example.invalid/subtitle", name, 8, "2026-01-01T00:00:00Z"
    )


def releases(command: list[str]) -> list[str]:
    return [command[i + 1] for i, arg in enumerate(command) if arg == "--release"]


def formats(command: list[str]) -> list[str]:
    return [command[i + 1] for i, arg in enumerate(command) if arg == "--format"]


@pytest.mark.parametrize("choice, entry_id", [(2, 4450), (3, 5728)])
def test_search_distinguishes_same_name_entries(
    tmp_path: Path, fzf_input: FzfCalls, choice: int, entry_id: int
) -> None:
    (tmp_path / "Ao Haru Ride - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Ao Haru Ride - 01.srt")])
    client.entries = [
        Entry(1337, "Ao Haru Ride", "2026-01-01", EntryFlags(anime=True)),
        Entry(2132, "Other", "2026-01-01", EntryFlags(anime=True, movie=True)),
        Entry(4450, "Ao Haru Ride", "2026-01-01"),
        Entry(5728, "Ao Haru Ride", "2026-01-01", EntryFlags(movie=True)),
    ]

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input=f"{choice}\n1\n"
    )

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    assert client.searched == [("Ao Haru Ride", True), ("Ao Haru Ride", False)]
    assert client.listed == [entry_id]
    assert shlex.split(result.stdout)[3:5] == ["--id", str(entry_id)]
    (entry_args, labels), (release_args, files) = fzf_input
    assert labels == [
        "Ao Haru Ride\t\x1b[2m(anime) (1337)\x1b[0m",
        "Ao Haru Ride\t\x1b[2m(live action) (4450)\x1b[0m",
        "Ao Haru Ride\t\x1b[2m(live action movie) (5728)\x1b[0m",
        "Other\t\x1b[2m(anime movie) (2132)\x1b[0m",
    ]
    assert files == ["[Group] Ao Haru Ride - 01.srt"]
    for args in (entry_args, release_args):
        assert {
            "--sort",
            "--header-first",
            "--height=~40%",
            "--ellipsis=… ",
            "--bind=enter:accept-non-empty",
            "--query=",
            "--print-query",
            "--accept-nth={n}",
        } <= set(args)
    assert "--no-multi" in entry_args
    assert "--header=Results for Ao Haru Ride" in entry_args
    assert "--expect=ctrl-r" in entry_args
    entry_options = {"--ansi", "--delimiter=\t", "--tabstop=1", "--freeze-right=1"}
    assert entry_options <= set(entry_args)
    assert entry_options.isdisjoint(release_args)
    assert "--multi" in release_args
    assert "--expect=esc,ctrl-x" in release_args
    header = "Ao Haru Ride" if entry_id == 5728 else "E01 - Ao Haru Ride"
    assert f"--header={header}" in release_args


@pytest.mark.parametrize("query", ["Show", ""])
def test_choose_entry_preserves_filter_spaces_and_original_entry(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    entries = [Entry(1, "Show\n", ""), Entry(2, r"Show\n", "")]
    monkeypatch.setattr(sys, "stdin", io.StringIO("2\n"))
    selected, saved = choose_entry(entries, query, entry_filter="  Show  ")
    assert selected is entries[1]
    assert saved == "  Show  "


def test_choose_entry_ctrl_r_clears_filter_and_esc_aborts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = [Entry(1, "Show", "")]
    monkeypatch.setattr(sys, "stdin", io.StringIO("ctrl-r\n"))
    assert choose_entry(entries, "Show", entry_filter="old") == (None, "")

    def escape(
        args: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, 130, stdout=b"")

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", escape)
    with pytest.raises(typer.Abort):
        _ = choose_entry(entries, "", entry_filter="old")


def test_search_selects_multiple_releases_in_mark_order(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2, 3):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 01.srt"),
            subtitle("[Beta] Show - 02.srt"),
            subtitle("[Gamma] Show - 03.srt"),
        ]
    )

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n2 1\n1\n"
    )

    assert result.exit_code == 0, result.stderr
    assert releases(shlex.split(result.stdout)) == ["Beta", "Alpha", "Gamma"]
    # Any selected release still covers an episode; no per-release completeness check.
    assert len(fzf_input) == 3
    assert result.stderr == ""
    assert client.listed == [42]
    assert result.stdout.count("\n") == 1


def test_search_records_formats_in_mark_order(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Alpha] Show - 01.zip"),
            subtitle("[Beta] Show - 01.ASS"),
            subtitle("[Beta] Show - 01.vtt"),
            subtitle("[Alpha] Show - 02.ass"),
        ]
    )

    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--rename"],
        obj=state(client),
        input="1\n2 1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    # Any picked release in any picked format covers the second episode.
    [_, (_, rows)] = fzf_input
    assert rows == [
        "[Alpha] Show - 01.srt",
        "[Beta] Show - 01.ASS",
        "[Beta] Show - 01.vtt",
    ]
    assert shlex.split(result.stdout)[5:] == [
        "--release",
        "Beta",
        "--release",
        "Alpha",
        "--format",
        "ass",
        "--format",
        "srt",
        "--rename",
    ]


def test_a_picked_release_in_another_format_prompts_again(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2, 3):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Group] Show - 01.srt"),
            subtitle("[Group] Show - 02.ass"),
            subtitle("[Other] Show - 02.srt"),
            subtitle("[Group] Show - 03.ass"),
        ]
    )

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    [_, _, (args, rows)] = fzf_input  # The third episode is covered by then.
    assert rows == ["[Group] Show - 02.ass", "[Other] Show - 02.srt"]
    assert "--header=E02 - Show" in args
    [footer] = [arg for arg in args if arg.startswith("--footer=")]
    assert footer.endswith("Ctrl-X: finish (Group)")
    command = shlex.split(result.stdout)
    assert releases(command) == ["Group"]
    assert formats(command) == ["srt", "ass"]


@pytest.mark.parametrize(
    "flags, expected",
    [
        ([], ["[Beta] Show - 01.ass", "[Alpha] Show - 02.srt"]),
        (
            ["--all"],
            [
                "[Beta] Show - 01.ass",
                "[Beta] Show - 01.srt",
                "[Alpha] Show - 01.srt",
                "[Alpha] Show - 02.srt",
            ],
        ),
    ],
)
def test_picked_formats_are_the_same_when_run_directly_or_replayed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: list[str],
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    files = [
        subtitle("[Alpha] Show - 01.srt"),
        subtitle("[Beta] Show - 01.ass"),
        subtitle("[Beta] Show - 01.srt"),
        subtitle("[Beta] Show - 01.vtt"),
        subtitle("[Alpha] Show - 02.srt"),
        subtitle("[Beta] Show - 02.vtt"),
    ]
    client = SearchClient(files)
    saved: list[str] = []

    def make_client(**_kwargs: object) -> SearchClient:
        return client

    def save_subtitle(_url: str, dest: Path) -> None:
        saved.append(dest.name)  # Left unwritten, so the replay does not skip it.

    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", make_client)
    monkeypatch.setattr(client, "download_file", save_subtitle)
    runner = CliRunner()
    search = runner.invoke(
        cli.app,
        ["search", str(tmp_path), "--download", *flags],
        input="1\n2 1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert saved == expected
    saved.clear()
    replay = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )
    assert replay.exit_code == 0, replay.stderr
    assert saved == expected


def test_the_removed_format_variable_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "zip")

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    assert formats(shlex.split(result.stdout)) == ["srt"]


def test_esc_undoes_a_whole_prompt_and_rechecks_covered_episodes(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2, 7):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 01.srt"),
            subtitle("[Gamma] Show - 01.srt"),
            subtitle("[Beta] Show - 02.srt"),
            subtitle("[Delta] Show - 07.srt"),
        ]
    )

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n3 2\nesc\n1\n1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    assert releases(shlex.split(result.stdout)) == ["Alpha", "Beta", "Delta"]
    assert [
        arg for args, _ in fzf_input[1:] for arg in args if arg.startswith("--header=")
    ] == [f"--header=E{ep:02} - Show" for ep in (1, 7, 1, 2, 7)]
    assert (
        "--footer=Enter: select / Esc: cancel\nCtrl-R: all entries" in fzf_input[0][0]
    )
    assert [
        arg for args, _ in fzf_input[1:] for arg in args if arg.startswith("--footer=")
    ] == [
        f"--footer=Enter: select / Tab: select multiple\nEsc: back / Ctrl-X: finish ({finish})"
        for finish in (
            "any release",
            "Gamma -> Beta",
            "any release",
            "Alpha",
            "Alpha -> Beta",
        )
    ]
    assert client.searched == [("Show", True), ("Show", False)]
    assert client.listed == [42]


def test_esc_preserves_earlier_priorities_after_duplicate_patterns(
    tmp_path: Path,
) -> None:
    for episode in (1, 2, 3):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 01.srt"),
            subtitle("[Gamma] Show - 02.srt"),
            subtitle("[Gamma] Show - 02.ass"),
            subtitle("[Delta] Show - 03.srt"),
        ]
    )

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n2 1\n1 2\nesc\nctrl-x\n"
    )

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert releases(command) == ["Beta", "Alpha"]
    assert formats(command) == ["srt"]  # Esc also dropped the second prompt's ass.
    assert client.listed == [42]


def test_repeated_esc_returns_to_entries_past_a_missing_first_subtitle(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2, 3):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 02.srt"),
            subtitle("[Beta] Show - 02.srt"),
            subtitle("[Gamma] Show - 03.srt"),
        ]
    )
    client.entries.append(Entry(99, "Other Show", "2026-01-01T00:00:00Z"))

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n1\nesc\nesc\n2\n2\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    command = shlex.split(result.stdout)
    assert command[command.index("--id") + 1] == "99"
    assert releases(command) == ["Beta", "Gamma"]
    assert "--header=E02 - Show" in fzf_input[1][0]
    assert fzf_input[1] == fzf_input[3]
    assert fzf_input[0] == fzf_input[4]
    assert client.searched == [("Show", True), ("Show", False)]
    assert client.listed == [42, 99]


@pytest.mark.parametrize(
    "unreadable, finish, reported",
    [
        ((2,), "ctrl-x\n", ()),
        ((2,), "1\n1\n", (2,)),
        ((0, 2), "ctrl-x\n", (0,)),
    ],
)
def test_esc_restores_only_errors_from_before_the_previous_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unreadable: tuple[int, ...],
    finish: str,
    reported: tuple[int, ...],
) -> None:
    # Place unreadable videos around prompts. Normally they sort last.
    def episode(name: str, *, movie: bool) -> int:
        assert not movie
        number = int(Path(name).stem[-2:])
        if number in unreadable:
            raise ValueError(name)
        return number

    monkeypatch.setattr("jimaku_cli.search.video_episode", episode)
    for number in (1, 3, *unreadable):
        (tmp_path / f"Show - {number:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 03.srt"),
        ]
    )
    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n1\nesc\n" + finish
    )

    assert result.stderr.splitlines() == [
        f"error: Show - {number:02}.mkv: could not determine an episode number"
        for number in reported
    ]
    if reported:
        assert result.exit_code == 1
        assert result.stdout == ""
    else:
        assert result.exit_code == 0, result.stderr
        command = shlex.split(result.stdout)
        assert releases(command) == formats(command) == []


def test_ctrl_x_finishes_with_earlier_releases(tmp_path: Path) -> None:
    for episode in (1, 2, 3):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 02.srt"),
            subtitle("[Beta] Show - 03.srt"),
        ]
    )

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n1\nctrl-x\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert releases(shlex.split(result.stdout)) == ["Alpha"]
    # Continuing the walk would prompt for episode 3 and abort on EOF.
    assert client.listed == [42]


@pytest.mark.parametrize("flags, expected", [([], [2, 3]), (["--all"], [0, 1, 2, 3])])
def test_ctrl_x_at_first_prompt_accepts_any_release_and_replays_the_same_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: list[int],
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    files = [
        FileEntry("a", "[Alpha] Show - 01.srt", 8, "2026-01-01T00:00:00Z"),
        FileEntry("b", "[Beta] Show - 01.srt", 8, "2026-01-02T00:00:00Z"),
        FileEntry("c", "[Gamma] Show - 01.ass", 8, "2026-01-03T00:00:00Z"),
        FileEntry("d", "[Alpha] Show - 02.srt", 8, "2026-01-01T00:00:00Z"),
    ]
    client = SearchClient(files)
    saved: list[str] = []

    def make_client(**_kwargs: object) -> SearchClient:
        return client

    def save_subtitle(url: str, dest: Path) -> None:
        saved.append(url)
        _ = dest.write_text(url)

    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", make_client)
    monkeypatch.setattr(client, "download_file", save_subtitle)
    runner = CliRunner()
    result = runner.invoke(
        cli.app,
        ["search", str(tmp_path), "--download", "--overwrite", *flags],
        input="1\nctrl-x\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert "--release" not in command and "--format" not in command
    assert sorted(saved) == [files[i].url for i in expected]
    immediate = saved.copy()
    saved.clear()
    replay = runner.invoke(cli.app, command[1:], catch_exceptions=False)
    assert replay.exit_code == 0, replay.stderr
    assert saved == immediate
    assert result.stderr == "\n" + replay.stderr


@pytest.mark.parametrize("download_all", [False, True])
def test_multi_selection_deduplicates_releases_and_replays_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, download_all: bool
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 01.srt"),
            subtitle("[Alpha] Show - 01.ass"),
        ]
    )

    def make_client(**_kwargs: object) -> SearchClient:
        return client

    def save_subtitle(_url: str, destination: Path) -> None:
        _ = destination.write_bytes(b"fixture")

    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", make_client)
    runner = CliRunner()
    search = runner.invoke(
        cli.app,
        [
            "search",
            str(tmp_path),
            "--all" if download_all else "--no-all",
            "--no-rename",
            "--no-overwrite",
            "--no-sync",
        ],
        input="1\n3 1 2\n",
    )

    assert search.exit_code == 0, search.stderr
    command = shlex.split(search.stdout)
    assert releases(command) == ["Beta", "Alpha"]
    assert formats(command) == ["srt", "ass"]
    monkeypatch.setattr(client, "download_file", save_subtitle)
    downloaded = runner.invoke(cli.app, command[1:], catch_exceptions=False)

    assert downloaded.exit_code == 0, downloaded.stderr
    assert downloaded.stdout == ""
    assert (tmp_path / "[Beta] Show - 01.srt").read_bytes() == b"fixture"
    assert (tmp_path / "[Alpha] Show - 01.srt").exists() is download_all
    assert (tmp_path / "[Alpha] Show - 01.ass").exists() is download_all


def test_search_accumulates_releases_in_episode_order(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (10, 2, 1):
        (tmp_path / f"[Local] Show - {episode}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[First] Show - 01.srt"),
            subtitle("[First] Show - 02.srt"),
            subtitle("[Second] Show - 10.ass"),
        ]
    )

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert command[:3] == ["jimaku", "download", str(tmp_path.resolve())]
    assert command[command.index("--id") + 1] == "42"
    assert releases(command) == ["First", "Second"]
    assert formats(command) == ["srt", "ass"]
    assert client.searched == [("Show", True), ("Show", False)]
    assert client.listed == [42]
    assert result.stderr == ""
    assert [rows for _, rows in fzf_input[1:]] == [
        ["[First] Show - 01.srt"],
        ["[Second] Show - 10.ass"],
    ]
    assert result.stdout.count("\n") == 1
    assert not list(tmp_path.glob("*.srt"))


@pytest.mark.parametrize(
    "query, ids",
    [
        ("EDEN", [4, 3, 1, 2, 5]),  # English name
        ("進撃の巨人", [5, 1, 2, 3, 4]),  # Japanese name; the rest tie
        ("", [5, 2, 4, 3, 1]),
    ],
)
def test_fetch_entries_ranks_hits_by_title_and_sorts_the_catalog(
    query: str, ids: list[int]
) -> None:
    client = SearchClient([])
    client.entries = [
        Entry(1, "zulu", "", EntryFlags(anime=True)),
        Entry(2, "Bravo", "", EntryFlags(anime=True)),
        Entry(3, "Mike", "", EntryFlags(anime=True)),
        Entry(4, "Bravo", "", english_name="Eden"),
        Entry(5, "alpha", "", japanese_name="進撃の巨人"),
    ]

    entries = fetch_entries(state(client).client, query)
    assert [entry.id for entry in entries] == ids
    assert client.searched == [(query, True), (query, False)]


@pytest.mark.parametrize("anime", [True, False])
def test_a_hit_in_either_partition_skips_the_catalog(
    tmp_path: Path, anime: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv").touch()
    client = SearchClient([subtitle("[Group] Wedding Impossible - 07.srt")])
    client.entries = [Entry(42, "Wedding Impossible", "", EntryFlags(anime=anime))]
    monkeypatch.setenv("JIMAKU_SEARCH_ANIME", "invalid")

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n1\n", catch_exceptions=False
    )

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    assert client.searched == [
        ("Wedding Impossible", True),
        ("Wedding Impossible", False),
    ]
    assert client.listed == [42]


@pytest.mark.parametrize(
    "filename, episode, query",
    [
        (
            "作りたい女と食べたい女（０６） - [1440-1920x1080@KFMVFR.hevc10_crf 20][字].mkv",
            6,
            "作りたい女と食べたい女",
        ),
        ("水曜日の情事 ＃01.mkv", 1, "水曜日の情事"),
        (
            "ダウンタウンのガキの使いやあらへんで.絶対に笑ってはいけない／罰ゲーム.シリーズ"
            + ".S20E01.2020年.絶対に笑ってはいけない大貧民GoToラスベガス24時.Part.1.WEB-DL.Hulu.ja.mkv",
            1,
            "ダウンタウンのガキの使いやあらへんで 絶対に笑ってはいけない",
        ),
    ],
)
def test_search_normalizes_fullwidth_and_slash_titles_on_first_query(
    tmp_path: Path, filename: str, episode: int, query: str
) -> None:
    (tmp_path / filename).touch()
    client = SearchClient([subtitle(f"[Group] Show - {episode:02}.srt")])

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [(query, True), (query, False)]


@pytest.mark.parametrize(
    "filename, title, retry",
    [
        ("[HYSUB][Hidan no Aria][01][JP].mkv", "", False),
        ("S01E01.mkv", "", False),
        (
            "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv",
            "Wedding Impossible",
            False,
        ),
        ("Show - 01.mkv", "Show", True),
    ],
)
def test_search_opens_the_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fzf_input: FzfCalls,
    filename: str,
    title: str,
    retry: bool,
) -> None:
    (tmp_path / filename).touch()
    client = SearchClient(
        [subtitle("[Group] Show - 01.srt"), subtitle("[Group] Show - 07.srt")]
    )
    if title and not retry:
        search_entries = client.search_entries

        def miss_title(query: str, *, anime: bool) -> list[Entry]:
            entries = search_entries(query, anime=anime)
            return [] if query else entries

        monkeypatch.setattr(client, "search_entries", miss_title)

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input=("ctrl-r\n" if retry else "") + "1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    assert releases(shlex.split(result.stdout)) == ["Group"]
    queries = [title, ""] if title else [""]
    assert client.searched == [(q, anime) for q in queries for anime in (True, False)]
    assert client.listed == [42]
    assert len(fzf_input) == (3 if retry else 2)
    if retry:
        assert "--expect=ctrl-r" in fzf_input[0][0]
        assert (
            "--footer=Enter: select / Esc: cancel\nCtrl-R: all entries"
            in fzf_input[0][0]
        )
    args, _ = fzf_input[-2]
    assert "--header=All entries" in args
    assert "--query=" in args and "--print-query" in args
    assert "--footer=Enter: select / Esc: cancel" in args
    assert not any(arg.startswith("--expect=") for arg in args)


@pytest.mark.parametrize("fail_at", [0, 1, 2, 3])
@pytest.mark.parametrize(
    "error, reason",
    [
        (JimakuError(429, "retry later"), "HTTP 429"),
        (requests.Timeout("/api/entries/search?query=private"), "timed out"),
    ],
)
def test_search_api_errors_stop_immediately_without_showing_partial_results(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fzf_input: FzfCalls,
    fail_at: int,
    error: Exception,
    reason: str,
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([])
    calls = [("Show", True), ("Show", False), ("", True), ("", False)]

    def search_entries(query: str, *, anime: bool) -> list[Entry]:
        client.searched.append((query, anime))
        if len(client.searched) == fail_at + 1:
            raise error
        # A successful first half must not hide an error in the second.
        return client.entries if query == calls[fail_at][0] else []

    monkeypatch.setattr(client, "search_entries", search_entries)
    result = CliRunner().invoke(app, [str(tmp_path), "--download"], obj=state(client))

    assert result.exit_code == 1
    assert result.stderr == f"error: could not search entries: {reason}\n"
    assert client.searched == calls[: fail_at + 1]
    assert client.listed == []
    assert fzf_input == []
    assert result.stdout == ""


@pytest.mark.parametrize("filename", ["S01E01.mkv", "Show - 01.mkv"])
def test_empty_catalog_fails_once_without_opening_fzf(
    tmp_path: Path, filename: str, fzf_input: FzfCalls
) -> None:
    (tmp_path / filename).touch()
    client = SearchClient([])
    client.entries = []

    result = CliRunner().invoke(app, [str(tmp_path), "--download"], obj=state(client))

    assert result.exit_code == 1
    assert result.stderr == "error: no entries found\n"
    assert result.stdout == ""
    queries = [""] if filename == "S01E01.mkv" else ["Show", ""]
    assert client.searched == [(q, anime) for q in queries for anime in (True, False)]
    assert client.listed == []
    assert fzf_input == []


def test_unknown_release_becomes_an_episode_independent_regex(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    first = subtitle("Show - 01 (CR 1920x1080 x264 AAC).srt")
    second = subtitle("Show - 02 (CR 1920x1080 x264 AAC).srt")
    client = SearchClient([first, second])

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    [pattern] = releases(shlex.split(result.stdout))
    assert pattern.startswith("re:")
    assert match(pattern, first.name, movie=False)
    assert match(pattern, second.name, movie=False)
    assert not match(pattern, "Show - 02 (Netflix 1920x1080 x264 AAC).srt", movie=False)
    assert not match(pattern, "Show - 02 (CR 1280x720 x264 AAC).srt", movie=False)
    assert len(fzf_input) == 2


@pytest.mark.parametrize(
    "filename, later_episode, changed_metadata",
    [
        ("ごちそうさん ＃001.srt", "ごちそうさん ＃002.ass", "ごちそうさん #001.srt"),
        ("作品／…第０１話.srt", "作品／…第１２話.ass", "作品／...第０１話.srt"),
        ("Show．Ｓ０１Ｅ０１.srt", "Show．Ｓ０１Ｅ０２.ass", "Show．Ｓ０２Ｅ０１.srt"),
        ("Show - EP01.srt", "Show - EP02.ass", "Show - E01.srt"),
        (
            "Show.S01.エピソード1.srt",
            "Show.S01.エピソード2.ass",
            "Show.S02.エピソード1.srt",
        ),
        (
            "[re:Group] Show - 01.srt",
            "[re:Group] Show - 02.ass",
            "[Group] Show - 01.srt",
        ),
        (
            "Show - 264 (CR 1920x1080 x264 AAC).srt",
            "Show - 265 (CR 1920x1080 x264 AAC).ass",
            "Show - 264 (CR 1920x1080 x265 AAC).srt",
        ),
        (
            "Show - 1080 (CR 1920x1080 x264 AAC).srt",
            "Show - 1081 (CR 1920x1080 x264 AAC).srt",
            "Show - 1080 (CR 1920x720 x264 AAC).srt",
        ),
        (
            "Show.S01E01 (CR 1920x1080 x264 AAC).srt",
            "Show.S01E12 (CR 1920x1080 x264 AAC).srt",
            "Show.S02E01 (CR 1920x1080 x264 AAC).srt",
        ),
        (
            "Show.S01E01v2 (CR 1920x1080 x264 AAC).srt",
            "Show.S01E02v2 (CR 1920x1080 x264 AAC).ass",
            "Show.S02E01v2 (CR 1920x1080 x264 AAC).srt",
        ),
        (
            "Show - 01 (CR 1920x1080 x264 AAC).srt",
            "Show - 123 (CR 1920x1080 x264 AAC).srt",
            "Other Show - 01 (CR 1920x1080 x264 AAC).srt",
        ),
    ],
)
def test_release_pattern_generalizes_only_the_episode(
    filename, later_episode, changed_metadata
):
    pattern = release_pattern(filename, movie=False)

    assert pattern.startswith("re:")
    assert match(pattern, filename, movie=False)
    assert match(pattern, later_episode, movie=False)
    assert not match(pattern, changed_metadata, movie=False)


@pytest.mark.parametrize(
    "filename",
    [
        "Show 01 - 01 (CR 1920x1080 x264 AAC).srt",
        "Show - 01 - 01 (CR 1920x1080 x264 AAC).srt",
        "Show 01 - 01v2 (CR 1920x1080 x264 AAC).srt",
        "Show - 264v2 (CR 1920x1080 h.264 AAC).ass",
        "Show - ①.srt",
        "７人の秘書 ＃07.srt",
        "Akumaizer 3 001.srt",
        "Akumaizer 3\u3000001.srt",
        "Show 01,02.srt",
        "Show 01，02.srt",
        "Show #02-2022-02-04.srt",
        "Show - 01-02.srt",
        "Show - 03.5.srt",
    ],
)
def test_release_pattern_keeps_exact_stem_when_episode_span_is_uncertain(filename):
    pattern = release_pattern(filename, movie=False)

    assert pattern == "re:^" + re.escape(Path(filename).stem) + r"\.[^.]+$"
    assert match(pattern, filename, movie=False)


@pytest.mark.parametrize("prefix", ["Show - ", "Show.S01E"])
def test_versioned_release_pattern_preserves_revision_and_metadata(prefix: str) -> None:
    filename = prefix + "01v2 (CR 1920x1080 x264 AAC).srt"
    pattern = release_pattern(filename, movie=False)

    assert match(pattern, filename, movie=False)
    assert match(pattern, prefix + "02v2 (CR 1920x1080 x264 AAC).ass", movie=False)
    assert not match(pattern, filename.replace("v2", "v3"), movie=False)
    assert not match(pattern, filename.replace("x264", "x265"), movie=False)


def test_unnamed_numbered_movie_keeps_its_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(filename: str) -> None:
        pytest.fail(f"Read a movie episode from {filename}")

    monkeypatch.setattr("jimaku_cli.search.parse_episode_range", unexpected)
    pattern = release_pattern("Show - 01.srt", movie=True)

    assert match(pattern, "Show - 01.ass", movie=True)
    assert not match(pattern, "Show - 02.srt", movie=True)


@pytest.mark.parametrize("enabled", [True, False])
def test_search_passes_handling_options_to_the_emitted_command(tmp_path, enabled):
    directory = tmp_path / "Jack's 日本語 $(not-a-command)"
    directory.mkdir()
    (directory / "Show - 01.mkv").touch()
    client = SearchClient(
        [
            subtitle("[SrtGroup] Show - 01.srt"),
            subtitle("[AssGroup] Show - 01.ass"),
        ]
    )
    client.entries.append(Entry(99, "Other Show", "2026-01-01T00:00:00Z"))
    switches = ["all", "rename", "overwrite", "sync"]
    flags = [f"--{'' if enabled else 'no-'}{name}" for name in switches]

    result = CliRunner().invoke(
        app,
        [str(directory), *flags],
        obj=state(client),
        input="2\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert command[:3] == ["jimaku", "download", str(directory.resolve())]
    assert command[command.index("--id") + 1] == "99"
    assert releases(command) == ["AssGroup"]
    assert formats(command) == ["ass"]
    for name in switches:
        assert (f"--{name}" in command) is enabled
        assert f"--no-{name}" not in command
    assert client.searched == [("Show", True), ("Show", False)]
    assert client.listed == [99]


@pytest.mark.parametrize("case", ["missing", "file", "empty"])
def test_unusable_search_input_reports_an_error_without_a_command(tmp_path, case):
    directory = tmp_path / "videos"
    client = SearchClient([])
    if case == "file":
        directory.touch()
    elif case != "missing":
        directory.mkdir()
        (directory / "not-a-video.txt").touch()
        (directory / "not-a-file.mkv").mkdir()

    result = CliRunner().invoke(app, [str(directory)], obj=state(client))

    assert result.exit_code in (1, 2)
    assert result.stdout == ""
    expected = {
        "missing": "Invalid value",
        "file": "Invalid value",
        "empty": "no video files",
    }[case]
    assert expected in result.stderr
    assert client.listed == []
    assert client.searched == []


@pytest.mark.parametrize("empty_only", [False, True])
def test_missing_subtitles_only_fail_when_no_video_has_candidates(
    tmp_path: Path, empty_only: bool, fzf_input: FzfCalls
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    (tmp_path / "Show - 02.mkv").touch()
    client = SearchClient(
        [
            subtitle("Show - 01.zip"),
            *([] if empty_only else [subtitle("[Group] Show - 02.srt")]),
        ]
    )

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n1\n", catch_exceptions=False
    )

    assert client.listed == [42]
    if empty_only:
        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == "error: Show: no subtitles available for any video\n"
        assert len(fzf_input) == 1
    else:
        assert result.exit_code == 0, result.stderr
        assert result.stderr == ""
        assert releases(shlex.split(result.stdout)) == ["Group"]
        assert len(fzf_input) == 2
        assert "--header=E02 - Show" in fzf_input[1][0]


@pytest.mark.parametrize(
    "error, reason",
    [
        (JimakuError(429, "retry later"), "HTTP 429"),
        (
            requests.ConnectionError("/api/entries/42/files?private"),
            "connection failed",
        ),
    ],
)
def test_listing_failure_exits_before_any_release_prompt(
    tmp_path, error, reason, fzf_input: FzfCalls
):
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient(error)

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n")

    assert result.exit_code == 1
    assert result.stdout == ""
    assert (
        f"error: could not retrieve files for entry 42: {reason}"
        in result.stderr.splitlines()
    )
    assert "retry later" not in result.stderr and "private" not in result.stderr
    assert len(fzf_input) == 1
    assert client.listed == [42]


def test_directory_read_failure_is_reported_on_stderr(tmp_path, monkeypatch):
    def unreadable(path):
        raise PermissionError("directory read denied")

    monkeypatch.setattr(Path, "iterdir", unreadable)
    client = SearchClient([])
    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr == f"error: could not read {tmp_path}: directory read denied\n"
    assert client.searched == []


@pytest.mark.parametrize("videos", [["Show.S01.mkv"], ["Show.S01.mkv", "Show.S02.mkv"]])
def test_unreadable_episodes_fail_once_per_video(
    tmp_path: Path, videos: list[str]
) -> None:
    for name in videos:
        (tmp_path / name).touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        f"error: {name}: could not determine an episode number" for name in videos
    ]
    assert client.listed == [42]


def test_a_movie_entry_takes_a_video_guessit_types_as_an_episode(
    tmp_path: Path,
) -> None:
    video = (
        "[Okay-Subs] The Girl Who Leapt Through Time (2006) (BD 1080p) [97C1E39D].mkv"
    )
    (tmp_path / video).touch()
    client = SearchClient(
        [subtitle("[Group] The Girl Who Leapt Through Time (BD 1080p).srt")]
    )
    client.entries = [
        Entry(42, "Show", "2026-01-01T00:00:00Z", EntryFlags(anime=True, movie=True))
    ]

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert command[command.index("--id") + 1] == "42"
    assert "could not determine an episode number" not in result.stderr


def test_movie_search_defaults_to_current_directory(
    tmp_path, monkeypatch, fzf_input: FzfCalls
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "A Silent Voice.MKV").touch()
    client = SearchClient([subtitle("A Silent Voice.srt")])

    result = CliRunner().invoke(
        app, [], obj=state(client), input="1\n1\n", catch_exceptions=False
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("A Silent Voice", True), ("A Silent Voice", False)]
    assert "--header=Show" in fzf_input[1][0]  # Numberless video in a non-movie entry.
    assert client.listed == [42]
    assert shlex.split(result.stdout)[2] == str(tmp_path.resolve())
    [pattern] = releases(shlex.split(result.stdout))
    assert match(pattern, "A Silent Voice.srt", movie=False)


def test_numberless_videos_follow_numbered_episodes(tmp_path):
    for name in ("A Movie.mkv", "Show - 01.mkv", "Z Movie.mkv"):
        (tmp_path / name).touch()
    client = SearchClient(
        [
            subtitle("[Group] Show - 01.srt"),
            subtitle("[Group] Movie.srt"),
        ]
    )

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("Show", True), ("Show", False)]
    assert client.listed == [42]


@pytest.mark.parametrize("answers", ["", "1\n", "1\n1\n"])
@pytest.mark.parametrize("flags", [[], ["--download"]])
def test_cancelled_search_leaves_stdout_empty(
    tmp_path: Path, answers: str, flags: list[str]
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    (tmp_path / "Show - 02.mkv").touch()
    client = SearchClient(
        [
            subtitle("[First] Show - 01.srt"),
            subtitle("[Second] Show - 02.srt"),
        ]
    )

    result = CliRunner().invoke(
        app, [str(tmp_path), *flags], obj=state(client), input=answers
    )

    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr in ("Aborted.\n", "Aborted!\n")


@pytest.mark.parametrize("value", [None, "", "--filter=Show --print-query --multi"])
@pytest.mark.parametrize("outcome", ["success", "cancel", "launch-error"])
def test_selection_isolated_from_shell_fzf_defaults(
    monkeypatch: pytest.MonkeyPatch, value: str | None, outcome: str
) -> None:
    defaults = ("FZF_DEFAULT_OPTS", "FZF_DEFAULT_OPTS_FILE")
    for name in defaults:
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    original = dict(os.environ)

    def select(
        args: list[str], *, env: dict[str, str], **_options: object
    ) -> subprocess.CompletedProcess[bytes]:
        # Only the child environment is filtered; even during selection the parent
        # retains absent, empty, and nonempty values without a restoration window.
        filtered_correctly = env == {
            name: value for name, value in original.items() if name not in defaults
        }
        parent_unchanged = dict(os.environ) == original
        # Keep pytest failure introspection from displaying unrelated credentials.
        assert filtered_correctly
        assert parent_unchanged
        if outcome == "cancel":
            raise KeyboardInterrupt
        if outcome == "launch-error":
            raise OSError("fzf launch failed")
        return subprocess.CompletedProcess(args, 0, stdout=b"\n0\n")

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", select)
    if outcome == "cancel":
        with pytest.raises(typer.Abort):
            _ = choose("Entry", ["Show"], header="Shows", footer="Esc cancel")
    elif outcome == "launch-error":
        with pytest.raises(typer.Exit) as error:
            _ = choose("Entry", ["Show"], header="Shows", footer="Esc cancel")
        assert error.value.exit_code == 1
    else:
        assert choose("Entry", ["Show"], header="Shows", footer="Esc cancel") == (
            "",
            [0],
            "",
        )
    parent_unchanged = dict(os.environ) == original
    assert parent_unchanged


def test_fzf_launch_failure_is_reported_without_a_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    executable = tmp_path / "fzf"

    def unavailable(args: list[str], **_kwargs: object) -> str:
        raise FileNotFoundError(f"{args[0]} missing")

    monkeypatch.setattr("jimaku_cli.search.FZF_EXECUTABLE", executable)
    monkeypatch.setattr("jimaku_cli.search.subprocess.run", unavailable)
    result = CliRunner().invoke(app, [str(tmp_path), "--download"], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    # The environment's fzf is the only one tried, never a system fzf on PATH.
    assert f"error: could not run fzf: {executable} missing" in result.stderr
    assert client.listed == []


@pytest.mark.parametrize(
    "returncode, stdout", [(0, b""), (1, b""), (2, b"\n\n0\n"), (130, b"")]
)
def test_unsuccessful_fzf_selection_aborts_without_a_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: bytes
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    def no_match(
        args: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, returncode, stdout=stdout)

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", no_match)

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert client.listed == []
    assert "Aborted" in result.stderr


def test_search_resolves_environment_preferences_on_each_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    preferences = {
        "JIMAKU_SEARCH_ALL": "true",
        "JIMAKU_SEARCH_RENAME": "true",
        "JIMAKU_SEARCH_RELEASE_TAG": "false",
        "JIMAKU_SEARCH_OVERWRITE": "true",
        "JIMAKU_SEARCH_SYNC": "true",
        "JIMAKU_SEARCH_DOWNLOAD": "true",
    }
    for name, value in preferences.items():
        monkeypatch.setenv(name, value)
    runner = CliRunner()
    switches = ["all", "rename", "overwrite", "sync"]
    base = ["jimaku", "download", str(tmp_path.resolve()), "--id", "42"]
    base += ["--release", "Group", "--format", "srt"]

    inherited = runner.invoke(
        cli.app,
        ["search", str(tmp_path), "--no-download"],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert inherited.exit_code == 0, inherited.stderr
    assert shlex.split(inherited.stdout) == [
        *base,
        "--all",
        "--rename",
        "--no-release-tag",
        "--overwrite",
        "--sync",
    ]
    assert client.searched == [("Show", True), ("Show", False)]
    assert client.listed == [42]
    assert list(tmp_path.iterdir()) == [video]

    overridden = runner.invoke(
        cli.app,
        [
            "search",
            str(tmp_path),
            *(f"--no-{name}" for name in switches),
            "--no-download",
        ],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert overridden.exit_code == 0, overridden.stderr
    assert shlex.split(overridden.stdout) == base
    assert client.searched == [("Show", True), ("Show", False)] * 2
    assert client.listed == [42, 42]
    assert list(tmp_path.iterdir()) == [video]

    for name in preferences:
        monkeypatch.delenv(name)
    defaults = runner.invoke(
        cli.app,
        ["search", str(tmp_path)],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert defaults.exit_code == 0, defaults.stderr
    assert shlex.split(defaults.stdout) == base
    assert client.searched == [("Show", True), ("Show", False)] * 3
    assert client.listed == [42, 42, 42]
    assert list(tmp_path.iterdir()) == [video]


def test_search_environment_and_cli_use_native_last_occurrence_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_SYNC", "true")

    result = CliRunner().invoke(
        cli.app,
        ["search", str(tmp_path), "--sync", "--no-sync"],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert shlex.split(result.stdout) == [
        "jimaku",
        "download",
        str(tmp_path.resolve()),
        "--id",
        "42",
        "--release",
        "Group",
        "--format",
        "srt",
        "--rename",
    ]
    assert list(tmp_path.iterdir()) == [video]


@pytest.mark.parametrize(
    "envvar, value, diagnostic",
    [
        ("JIMAKU_SEARCH_SYNC", "maybe", "--sync"),
        ("JIMAKU_SEARCH_RELEASE_TAG", "maybe", "--release-tag"),
    ],
)
def test_invalid_search_environment_is_rejected_before_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    envvar: str,
    value: str,
    diagnostic: str,
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv(envvar, value)

    result = CliRunner().invoke(
        cli.app, ["search", str(tmp_path)], catch_exceptions=False
    )

    assert result.exit_code == 2, result.stderr
    assert envvar in result.stderr
    assert diagnostic in result.stderr
    assert result.stdout == ""
    assert client.searched == client.listed == []
    assert list(tmp_path.iterdir()) == [video]


@pytest.mark.parametrize(
    "flag, emitted",
    [("--release-tag", []), ("--no-release-tag", ["--no-release-tag"])],
)
def test_cli_options_override_invalid_search_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str, emitted: list[str]
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "invalid")
    monkeypatch.setenv("JIMAKU_SEARCH_RELEASE_TAG", "invalid")

    result = CliRunner().invoke(
        cli.app,
        ["search", str(tmp_path), "--rename", flag],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert shlex.split(result.stdout) == [
        "jimaku",
        "download",
        str(tmp_path.resolve()),
        "--id",
        "42",
        "--release",
        "Group",
        "--format",
        "srt",
        "--rename",
        *emitted,
    ]
    assert list(tmp_path.iterdir()) == [video]


@pytest.mark.parametrize(
    "flags",
    [
        ["--release", "Group"],
        ["--format", "srt"],
        ["--prefer-format", "srt"],
        ["--no-drama"],
        ["--anime"],
        ["--no-anime"],
        ["--drama"],
    ],
)
def test_invalid_options_are_rejected_before_searching(tmp_path, flags):
    client = SearchClient([])

    result = CliRunner().invoke(app, [str(tmp_path), *flags], obj=state(client))

    assert result.exit_code == 2
    assert result.stdout == ""
    assert client.searched == client.listed == []


def test_api_labels_cannot_inject_terminal_control_characters(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    (tmp_path / "Show.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Group] Show - 01.srt"),
            subtitle("evil\t\n\x1b[31m.srt"),
        ]
    )
    client.entries = [Entry(42, "Show\t\n\x1b[31m", "2026-01-01T00:00:00Z")]

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    (_, labels), (args, files) = fzf_input
    assert labels == ["Show\\t\\n\\x1b[31m\t\x1b[2m(live action) (42)\x1b[0m"]
    assert r"--header=Show\t\n\x1b[31m" in args
    assert files == ["[Group] Show - 01.srt", "evil\\t\\n\\x1b[31m.srt"]
    assert result.stdout.count("\n") == 1


def test_footer_escapes_control_characters_in_prior_releases(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("evil\t\n\x1b[31m - 01.srt"),
            subtitle("[Group] Show - 02.srt"),
        ]
    )

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n1\nctrl-x\n"
    )

    assert result.exit_code == 0, result.stderr
    assert result.stderr == ""
    [footer] = [arg for arg in fzf_input[2][0] if arg.startswith("--footer=")]
    assert footer.count("\n") == 1
    assert "\t" not in footer
    assert "\x1b" not in footer
    assert r"evil\\t\\n\x1b\[31m" in footer


def test_emitted_command_preserves_ansi_directory(
    tmp_path: Path, fzf_input: FzfCalls
) -> None:
    directory = tmp_path / "Show\x1b[31m"
    directory.mkdir()
    (directory / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    client.entries = [Entry(42, directory.name, "2026-01-01T00:00:00Z")]

    result = CliRunner().invoke(
        app, [str(directory)], obj=state(client), input="1\n1\n", catch_exceptions=False
    )

    assert result.exit_code == 0, result.stderr
    assert shlex.split(result.stdout)[:3] == [
        "jimaku",
        "download",
        str(directory.resolve()),
    ]
    assert result.stdout.count("\n") == 1
    assert result.stderr == ""
    assert r"Show\x1b[31m" in fzf_input[0][1][0]
    assert "\x1b[31m" not in fzf_input[0][1][0]


@pytest.mark.parametrize(
    "stem, release",
    [
        ("[Group] Show - 01", "Group"),
        ("Show.S01E01.1080p.AMZN.WEB-DL.ja[sdh]", "Amazon Prime"),
        ("Show.S01E01.1080p.WEBRip.Amazon.ja[sdh]", "Amazon"),
    ],
)
def test_emitted_command_runs_through_the_real_download_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stem: str, release: str
) -> None:
    directory = tmp_path / "Jack's 日本語 $(not-a-command)"
    directory.mkdir()
    video = directory / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle(stem + ".ass"), subtitle(stem + ".srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "true")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    runner = CliRunner()
    search = runner.invoke(
        cli.app,
        ["search", str(directory)],
        input="1\n1\n",
        catch_exceptions=False,
    )
    assert search.exit_code == 0, search.stderr
    assert shlex.split(search.stdout)[:3] == [
        "jimaku",
        "download",
        str(directory.resolve()),
    ]
    assert releases(shlex.split(search.stdout)) == [release]
    assert formats(shlex.split(search.stdout)) == ["ass"]
    assert list(directory.iterdir()) == [video]

    replay_directory = tmp_path / "replay"
    replay_directory.mkdir()
    monkeypatch.chdir(replay_directory)
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "invalid")

    # Only the remote transfer is a fixture; replay the actual generated arguments.
    monkeypatch.setattr(
        client, "download_file", lambda url, dest: dest.write_bytes(b"subtitle")
    )
    download = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )

    assert download.exit_code == 0, download.stderr
    assert download.stdout == ""
    saved = directory / f"Show - 01.{release.lower()}.ja.ass"
    assert saved.read_bytes() == b"subtitle"
    assert set(directory.iterdir()) == {video, saved}
    assert list(replay_directory.iterdir()) == []
    assert client.listed == [42, 42]


@pytest.mark.parametrize("movie, expected", [(False, "Alpha"), (True, "Beta")])
def test_current_entry_controls_release_selection_filtering_and_renaming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, movie: bool, expected: str
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01 (1080p Beta).srt"),
            subtitle("[Alpha] Show - 02 (1080p Beta).srt"),
        ]
    )
    client.entries = [
        Entry(42, "Show", "2026-01-01T00:00:00Z"),
        Entry(99, "Movie", "2026-01-01T00:00:00Z", EntryFlags(movie=True)),
    ]

    def save_subtitle(_url: str, dest: Path) -> None:
        _ = dest.write_bytes(b"subtitle")

    monkeypatch.setattr(client, "download_file", save_subtitle)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--download", "--rename"],
        obj=state(client),
        input="1\nesc\n2\n1\n" if movie else "2\nesc\n1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert releases(shlex.split(result.stdout)) == [expected]
    assert client.listed == ([42, 99, 99] if movie else [99, 42, 42])
    for episode in (1, 2):
        assert (tmp_path / f"Show - {episode:02}.{expected.lower()}.ja.srt").is_file()


def test_unparsed_release_command_replay_preserves_codec(
    tmp_path, monkeypatch, fzf_input: FzfCalls
):
    for episode in (264, 265):
        (tmp_path / f"Show - {episode}.mkv").touch()
    first = subtitle("Show - 264 (CR 1920x1080 x264 AAC).srt")
    second = subtitle("Show - 265 (CR 1920x1080 x264 AAC).ass")
    wrong_codec = subtitle("Show - 265 (CR 1920x1080 x265 AAC).srt")
    client = SearchClient([first, wrong_codec, second])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    runner = CliRunner()

    search = runner.invoke(
        cli.app,
        [
            "search",
            str(tmp_path),
            "--no-all",
            "--no-rename",
            "--no-overwrite",
            "--no-sync",
        ],
        input="1\n1\n1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    # The second episode has the picked release only as ass, so it prompts too.
    assert fzf_input[2][1] == [second.name, wrong_codec.name]
    assert len(releases(shlex.split(search.stdout))) == 1
    assert formats(shlex.split(search.stdout)) == ["srt", "ass"]
    assert not list(tmp_path.glob("*.srt"))
    assert not list(tmp_path.glob("*.ass"))

    # Replay the real matcher: an unrelated codec must not win on format order.
    monkeypatch.setattr(
        client, "download_file", lambda url, dest: dest.write_bytes(b"subtitle")
    )
    download = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )

    assert download.exit_code == 0, download.stderr
    assert download.stdout == ""
    assert (tmp_path / first.name).read_bytes() == b"subtitle"
    assert not (tmp_path / wrong_codec.name).exists()
    assert (tmp_path / second.name).read_bytes() == b"subtitle"
    assert client.listed == [42, 42]


@pytest.mark.parametrize("prefix", ["[Group] ", ""])
def test_fullwidth_search_and_download_replay_preserves_raw_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str, fzf_input: FzfCalls
) -> None:
    for episode in (1, 2):
        (tmp_path / f"水曜日の情事 ＃{episode:02}.mkv").touch()
    first = subtitle(prefix + "水曜日の情事 ＃01.srt")
    second = subtitle(prefix + "水曜日の情事 ＃02.srt")
    client = SearchClient([first, second])

    def make_client(**_kwargs: object) -> SearchClient:
        return client

    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", make_client)
    runner = CliRunner()

    search = runner.invoke(
        cli.app,
        ["search", str(tmp_path)],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert client.searched == [("水曜日の情事", True), ("水曜日の情事", False)]
    assert len(fzf_input) == 2
    [pattern] = releases(shlex.split(search.stdout))
    if prefix:
        assert pattern == "Group"
    else:
        assert pattern.startswith("re:")

    def save_subtitle(_url: str, dest: Path) -> None:
        _ = dest.write_bytes(b"subtitle")

    monkeypatch.setattr(client, "download_file", save_subtitle)
    replay = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )

    assert replay.exit_code == 0, replay.stderr
    assert (tmp_path / first.name).read_bytes() == b"subtitle"
    assert (tmp_path / second.name).read_bytes() == b"subtitle"
    assert not (tmp_path / first.name.replace("＃", "#")).exists()
    assert not (tmp_path / second.name.replace("＃", "#")).exists()


def test_versioned_release_command_replay_preserves_dotted_codec(
    tmp_path, monkeypatch, fzf_input: FzfCalls
):
    (tmp_path / "Show - 264v2.mkv").touch()
    selected = subtitle("Show - 264v2 (CR 1920x1080 h.265 AAC).ass")
    # Ranked first in the same format, so only the release pattern can reject it.
    wrong_codec = subtitle("Show - 264v2 (CR 1920x1080 h.264 AAC).ass")
    client = SearchClient([selected, wrong_codec])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    runner = CliRunner()

    search = runner.invoke(
        cli.app,
        [
            "search",
            str(tmp_path),
            "--no-all",
            "--no-rename",
            "--no-overwrite",
            "--no-sync",
        ],
        input="1\n2\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert fzf_input[1][1][1] == selected.name
    assert not list(tmp_path.glob("*.srt"))
    assert not list(tmp_path.glob("*.ass"))

    # Only external I/O is a fixture; replay must not prefer a different codec.
    monkeypatch.setattr(
        client, "download_file", lambda url, dest: dest.write_bytes(b"subtitle")
    )
    download = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )

    assert download.exit_code == 0, download.stderr
    assert download.stdout == ""
    assert not (tmp_path / wrong_codec.name).exists()
    assert (tmp_path / selected.name).read_bytes() == b"subtitle"
    assert client.listed == [42, 42]


@pytest.mark.parametrize(
    "flags, env_download",
    [(["--download"], ""), (["-d"], "false"), ([], "true")],
)
def test_search_can_download_after_selecting_releases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flags: list[str], env_download: str
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_SEARCH_DOWNLOAD", env_download)

    def save_subtitle(_url: str, destination: Path) -> None:
        _ = destination.write_bytes(b"fixture subtitle")

    monkeypatch.setattr(client, "download_file", save_subtitle)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), *flags],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert (tmp_path / "[Group] Show - 01.srt").read_bytes() == b"fixture subtitle"
    assert client.listed == [42, 42]
    command = shlex.split(result.stdout)
    assert command[:3] == ["jimaku", "download", str(tmp_path.resolve())]
    assert releases(command) == ["Group"]
    assert not {
        "--download",
        "--no-download",
        "-d",
        "--anime",
        "--no-anime",
        "--drama",
    } & set(command)
    assert result.stdout.count("\n") == 1
    assert result.stderr.splitlines() == [
        "",  # Separates the command from the download's output on a terminal.
        f"Show (https://jimaku.cc/entry/42) -> {tmp_path.name}/",
        "  downloaded  E01  [Group] Show - 01.srt",
        "",
        "1 downloaded",
    ]


def test_command_is_flushed_before_the_download_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    flushed: list[str] = []

    def save_subtitle(_url: str, destination: Path) -> None:
        # The buffer holds only what has left the text layer, as a pipe would.
        assert isinstance(sys.stdout.buffer, io.BytesIO)
        flushed.append(sys.stdout.buffer.getvalue().decode())
        _ = destination.write_bytes(b"fixture subtitle")

    monkeypatch.setattr(client, "download_file", save_subtitle)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--download"],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert flushed == [result.stdout]


@pytest.mark.parametrize(
    "flags", [[], ["--no-download"], ["--download", "--no-download"]]
)
def test_search_download_opt_out_only_emits_the_command(
    tmp_path: Path, flags: list[str]
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    result = CliRunner().invoke(
        app,
        [str(tmp_path), *flags],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert list(tmp_path.iterdir()) == [video]
    assert client.listed == [42]
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1
    assert "downloaded" not in result.stderr
    assert "https://jimaku.cc/entry/42" not in result.stderr


def test_search_propagates_download_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    def fail_transfer(_url: str, _destination: Path) -> None:
        raise requests.ConnectionError("/files/sub.srt?X-Signature=private")

    monkeypatch.setattr(client, "download_file", fail_transfer)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--download"],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 1
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1
    assert result.stderr.splitlines()[-3:] == [
        "  failed      E01  connection failed: [Group] Show - 01.srt",
        "",
        "1 failed",
    ]
    assert "private" not in result.stderr
    assert list(tmp_path.iterdir()) == [video]


def test_print_only_search_with_sync_does_not_need_ffmpeg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("PATH", str(tmp_path))

    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--sync"],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert "--sync" in shlex.split(result.stdout)


@pytest.mark.parametrize("argument_source", ["cli", "env", "override"])
def test_search_command_and_direct_download_forward_the_same_ffsubsync_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argument_source: str
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setattr(
        client, "download_file", lambda url, dest: dest.write_bytes(b"subtitle")
    )
    # ffsubsync's real parser reads the forwarded argv; only alignment is a fixture.
    _, make_parser = postprocess._load_ffsubsync()
    aligned: list[argparse.Namespace] = []

    def align(args: argparse.Namespace) -> dict[str, bool]:
        aligned.append(args)
        _ = Path(args.srtout).write_text("synced")
        return {"sync_was_successful": True}

    monkeypatch.setattr(
        postprocess,
        "_load_ffsubsync",
        lambda: (SimpleNamespace(run=align), make_parser),
    )
    value = "--reference-stream 0:s:1 --no-fix-framerate --ffmpeg-path '/opt/my ffmpeg'"
    if argument_source != "cli":
        monkeypatch.setenv(
            "JIMAKU_SEARCH_FFSUBSYNC_ARGS",
            value if argument_source == "env" else "--reference-stream 0:s:9",
        )
    flags = [] if argument_source == "env" else ["--ffsubsync-args", value]
    runner = CliRunner()

    search = runner.invoke(
        cli.app,
        ["search", str(tmp_path), "--download", "--overwrite", "--sync", *flags],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert search.stdout.count("\n") == 1
    command = shlex.split(search.stdout)
    assert "--sync" in command
    assert command[command.index("--ffsubsync-args") + 1] == value
    monkeypatch.setenv("JIMAKU_SEARCH_FFSUBSYNC_ARGS", "--invalid-option")
    replay = runner.invoke(cli.app, command[1:], catch_exceptions=False)

    assert replay.exit_code == 0, replay.stderr
    assert [
        (args.reference, args.reference_stream, args.no_fix_framerate, args.ffmpeg_path)
        for args in aligned
    ] == [
        (str(tmp_path.resolve() / "Show - 01.mkv"), "0:s:1", True, "/opt/my ffmpeg")
    ] * 2
    assert (tmp_path / "[Group] Show - 01.srt").read_text() == "synced"


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ([], []),
        (["--ffsubsync-args", "--no-fix-framerate"], []),
        (["--sync", "--ffsubsync-args", ""], ["--sync"]),
        (["--sync", "--ffsubsync-args", " \t "], ["--sync"]),
    ],
)
def test_ffsubsync_args_are_omitted_when_blank_or_not_syncing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: list[str],
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_SEARCH_FFSUBSYNC_ARGS", "--no-fix-framerate")

    result = CliRunner().invoke(
        app,
        [str(tmp_path), *flags],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert shlex.split(result.stdout) == [
        "jimaku",
        "download",
        str(tmp_path.resolve()),
        "--id",
        "42",
        "--release",
        "Group",
        "--format",
        "srt",
        *expected,
    ]


@pytest.mark.parametrize(
    ("env", "flags", "expected"),
    [
        ("false", [], []),
        ("false", ["--no-rename", "--no-release-tag"], []),
        ("false", ["--rename"], ["--rename", "--no-release-tag"]),
        ("false", ["--rename", "--release-tag"], ["--rename"]),
        ("", ["--rename"], ["--rename"]),  # Empty means unset, not false.
    ],
)
def test_release_tag_is_omitted_when_on_or_not_renaming(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: str,
    flags: list[str],
    expected: list[str],
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_SEARCH_RELEASE_TAG", env)

    result = CliRunner().invoke(
        app,
        [str(tmp_path), *flags],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert shlex.split(result.stdout) == [
        "jimaku",
        "download",
        str(tmp_path.resolve()),
        "--id",
        "42",
        "--release",
        "Group",
        "--format",
        "srt",
        *expected,
    ]


@pytest.mark.parametrize("flags, env", [(["--no-release-tag"], ""), ([], "false")])
def test_untagged_rename_is_the_same_when_run_directly_or_replayed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flags: list[str], env: str
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    saved: list[str] = []

    def make_client(**_kwargs: object) -> SearchClient:
        return client

    def save_subtitle(_url: str, dest: Path) -> None:
        saved.append(dest.name)  # Left unwritten, so the replay does not skip it.

    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setenv("JIMAKU_SEARCH_RELEASE_TAG", env)
    monkeypatch.setattr(cli, "JimakuClient", make_client)
    monkeypatch.setattr(client, "download_file", save_subtitle)
    runner = CliRunner()
    search = runner.invoke(
        cli.app,
        ["search", str(tmp_path), "--rename", "--download", *flags],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    # Only search reads the variable, so a bad value cannot reach the replay.
    monkeypatch.setenv("JIMAKU_SEARCH_RELEASE_TAG", "invalid")
    replay = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )

    assert replay.exit_code == 0, replay.stderr
    assert saved == ["Show - 01.ja.srt"] * 2


@pytest.mark.parametrize("command", ["search", "download"])
def test_help_lists_release_tag_beneath_rename(command: str) -> None:
    # Wide enough to keep each option on one line, its variable's name uncropped.
    result = CliRunner().invoke(
        cli.app,
        [command, "--help"],
        env={"JIMAKU_API_KEY": "fixture-key", "COLUMNS": "300"},
    )

    assert result.exit_code == 0, result.stderr
    lines = result.stdout.splitlines()
    [rename] = [i for i, line in enumerate(lines) if "--no-rename" in line]
    row = lines[rename + 1]
    assert "--release-tag " in row and "--no-release-tag " in row
    assert "Add a release suffix to renamed filenames; ignored without --rename." in row
    assert ("JIMAKU_SEARCH_RELEASE_TAG" in row) == (command == "search")


class LoggingSearchClient(SearchClient):
    """Logs the way the real client does, so diagnostics have something to show."""

    def get_files(self, entry_id: int) -> list[FileEntry]:
        logging.getLogger("jimaku_cli.api").debug("listing fixture")
        return super().get_files(entry_id)


def test_search_verbosity_never_reaches_the_command_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    (tmp_path / "Show - 02.mkv").touch()
    client = LoggingSearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    runner = CliRunner()
    directory = str(tmp_path)

    plain = runner.invoke(
        cli.app, ["search", directory], input="1\n1\n", catch_exceptions=False
    )

    assert plain.exit_code == 0, plain.stderr
    assert plain.stderr == ""
    assert "--quiet" not in plain.stdout and "--verbose" not in plain.stdout
    for args in (
        ["-v", "search", directory],
        ["search", "-v", directory],
        ["search", directory, "--verbose"],
        ["-q", "search", directory],
        ["search", directory, "--quiet"],
    ):
        result = runner.invoke(cli.app, args, input="1\n1\n", catch_exceptions=False)
        assert result.exit_code == 0, result.stderr
        assert result.stdout == plain.stdout
        verbose = "-v" in args or "--verbose" in args
        if verbose:
            assert result.stderr.splitlines() == [
                "DEBUG jimaku_cli.api: listing fixture",
                "DEBUG jimaku_cli.search: Choosing a release for Show - 01.mkv",
                "DEBUG jimaku_cli.search: No subtitles for Show - 02.mkv",
            ]
        else:
            assert result.stderr == ""


@pytest.mark.parametrize("flag", ["-q", "-v"])
@pytest.mark.parametrize("before_subcommand", [True, False])
def test_search_download_runs_at_the_verbosity_search_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str, before_subcommand: bool
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02d}.mkv").touch()
    client = LoggingSearchClient([subtitle("[Group] Show - 01.srt")])

    def save_subtitle(_url: str, destination: Path) -> None:
        _ = destination.write_bytes(b"fixture")

    monkeypatch.setattr(client, "download_file", save_subtitle)
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    command = ["search", str(tmp_path), "--download"]
    args = [flag, *command] if before_subcommand else [*command, flag]

    result = CliRunner().invoke(cli.app, args, input="1\n1\n", catch_exceptions=False)

    assert result.exit_code == 0, result.stderr
    assert (tmp_path / "[Group] Show - 01.srt").read_bytes() == b"fixture"
    lines = result.stderr.splitlines()
    assert "  downloaded  E01  [Group] Show - 01.srt" in lines
    # Episode 2 has no subtitle; the download reports that unless it is quiet.
    assert ("  missing     E02  no subtitles" in lines) == (flag == "-v")
    assert lines[-2:] == ["", "1 downloaded, 1 missing"]
    # Search lists the entry and so does the download it runs: each is logged once.
    assert result.stderr.count("listing fixture") == (2 if flag == "-v" else 0)
    assert "--quiet" not in result.stdout and "--verbose" not in result.stdout
