"""The setup wizard emits a reproducible command, not subtitle downloads."""

import argparse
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
from jimaku_cli.search import app, choose, release_pattern

from .helpers import state


@pytest.fixture(autouse=True)
def fzf_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub only the terminal UI: test input is one-based indices per prompt.

    Space-separated indices represent items marked in that order. An input line
    naming an expected fzf key, such as `ctrl-r`, `esc`, or `ctrl-x`, presses that
    key. Manual title prompts still use real Typer input. Real fzf is exercised by
    the PTY tests.
    """
    for name in tuple(os.environ):
        if name.startswith("JIMAKU_SEARCH_"):
            monkeypatch.delenv(name)

    def select(
        args: list[str], *, input: bytes, **_options: object
    ) -> subprocess.CompletedProcess[bytes]:
        rows = input.decode("utf-8").splitlines()
        for number, row in enumerate(rows, 1):
            label = row.split("\t", 1)[1]
            typer.echo(f"{number}. {label}", err=True)
        prompt = next(
            arg.removeprefix("--prompt=") for arg in args if arg.startswith("--prompt=")
        )
        typer.echo(prompt, err=True)
        answer = sys.stdin.readline()
        if not answer:
            raise KeyboardInterrupt
        expected = [
            key
            for arg in args
            if arg.startswith("--expect=")
            for key in arg.removeprefix("--expect=").split(",")
        ]
        if answer.strip() in expected:
            return subprocess.CompletedProcess(
                args, 0, stdout=f"{answer.strip()}\n".encode()
            )
        indices = [int(value) - 1 for value in answer.split()]
        if "--multi" not in args:
            assert len(indices) == 1, "entry selection must be single-choice"
        selected = "".join(rows[index] + "\n" for index in indices).encode("utf-8")
        if expected:
            selected = b"\n" + selected
        return subprocess.CompletedProcess(args, 0, stdout=selected)

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", select)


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
        return self.entries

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


def test_search_selects_an_entry_with_fzf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    # Escaped names need no reverse lookup to identify the selected entry.
    client.entries = [
        Entry(42, "Show\n", "2026-01-01T00:00:00Z"),
        Entry(99, r"Show\n", "2026-01-01T00:00:00Z"),
    ]
    calls: list[tuple[list[str], list[str]]] = []

    def select(
        args: list[str], *, input: bytes, **options: object
    ) -> subprocess.CompletedProcess[bytes]:
        assert options["stdout"] == subprocess.PIPE
        assert (
            options["stderr"] is None
        )  # fzf needs the inherited terminal, not a pipe.
        assert options["check"] is False
        assert "capture_output" not in options
        rows = input.decode("utf-8").splitlines()
        calls.append((rows, args))
        row = rows[1] if len(calls) == 1 else rows[0]
        if any(arg.startswith("--expect=") for arg in args):
            row = "\n" + row
        return subprocess.CompletedProcess(args, 0, stdout=(row + "\n").encode("utf-8"))

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", select)
    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="")

    assert result.exit_code == 0, result.stderr
    assert client.listed == [99]
    assert len(calls) == 2
    assert "--no-multi" in calls[0][1]
    assert "--multi" in calls[1][1]
    assert "--sort" in calls[0][1]
    assert r"Show\n" in calls[0][0][1]
    assert "\n" not in calls[0][0][1]
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1


def test_search_selects_multiple_releases_in_mark_order(tmp_path: Path) -> None:
    for episode in (1, 2, 3):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 01.srt"),
            subtitle("[Beta] Show - 02.ass"),
            subtitle("[Gamma] Show - 03.srt"),
        ]
    )

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n2 1\n1\n"
    )

    assert result.exit_code == 0, result.stderr
    assert releases(shlex.split(result.stdout)) == ["Beta", "Alpha", "Gamma"]
    # Any selected release still covers an episode; no per-release completeness check.
    assert result.stderr.count("Subtitle release:") == 2
    assert client.listed == [42]
    assert result.stdout.count("\n") == 1


def test_esc_at_a_later_release_prompt_restarts_from_entry_selection(
    tmp_path: Path,
) -> None:
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Alpha] Show - 01.srt"),
            subtitle("[Beta] Show - 01.srt"),
            subtitle("[Gamma] Show - 02.srt"),
        ]
    )
    client.entries.append(Entry(99, "Other Show", "2026-01-01T00:00:00Z"))

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="1\n1\nesc\n2\n2\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert command[command.index("--id") + 1] == "99"
    # Alpha belonged to the abandoned entry; the new walk restarts at episode 1.
    assert releases(command) == ["Beta", "Gamma"]
    assert client.searched == [("Show", True)]
    assert client.listed == [42, 99]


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
        input="1\n2 3 1\n",
    )

    assert search.exit_code == 0, search.stderr
    assert releases(shlex.split(search.stdout)) == ["Beta", "Alpha"]
    monkeypatch.setattr(client, "download_file", save_subtitle)
    downloaded = runner.invoke(
        cli.app, shlex.split(search.stdout)[1:], catch_exceptions=False
    )

    assert downloaded.exit_code == 0, downloaded.stderr
    assert downloaded.stdout == ""
    assert (tmp_path / "[Beta] Show - 01.srt").read_bytes() == b"fixture"
    assert (tmp_path / "[Alpha] Show - 01.srt").exists() is download_all
    assert (tmp_path / "[Alpha] Show - 01.ass").exists() is download_all


def test_search_accumulates_releases_in_episode_order(tmp_path):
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
    assert client.searched == [("Show", True)]
    assert client.listed == [42]
    assert "[First] Show - 01.srt" in result.stderr
    assert "[Second] Show - 10.ass" in result.stderr
    assert result.stdout.count("\n") == 1
    assert not list(tmp_path.glob("*.srt"))


@pytest.mark.parametrize(
    "flag, anime",
    [
        ("--anime", True),
        ("--no-anime", False),
        ("--drama", False),
    ],
)
def test_search_uses_the_same_primary_title_for_each_genre_filter(
    tmp_path: Path, flag: str, anime: bool
) -> None:
    (tmp_path / "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv").touch()
    client = SearchClient([subtitle("[Group] Wedding Impossible - 07.srt")])

    result = CliRunner().invoke(
        app,
        [str(tmp_path), flag],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("Wedding Impossible", anime)]
    assert "Search title:" not in result.stderr
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1


@pytest.mark.parametrize(
    "filename, anime, episode, queries",
    [
        (
            "[Animax fix] Initial D Fifth Stage - ACT.04 因縁のリベンジバトル.ja.mkv",
            True,
            4,
            ["Initial D Fifth Stage", "Initial D Fifth Stage - ACT"],
        ),
        (
            "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv",
            False,
            7,
            ["Wedding Impossible", "Wedding Impossible 2024"],
        ),
    ],
)
def test_search_retries_other_parser_after_empty_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    anime: bool,
    episode: int,
    queries: list[str],
) -> None:
    (tmp_path / filename).touch()
    client = SearchClient([subtitle(f"[Group] Show - {episode:02}.srt")])

    def search_entries(query: str, *, anime: bool) -> list[Entry]:
        client.searched.append((query, anime))
        return client.entries if query == queries[-1] else []

    monkeypatch.setattr(client, "search_entries", search_entries)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--anime" if anime else "--no-anime"],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [(query, anime) for query in queries]
    assert "Search title:" not in result.stderr
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1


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
        [str(tmp_path), "--no-anime"],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [(query, False)]


@pytest.mark.parametrize("anime", [True, False])
def test_search_prompts_for_a_title_after_both_parsers_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, anime: bool
) -> None:
    (tmp_path / "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv").touch()
    client = SearchClient([subtitle("[Group] Wedding Impossible - 07.srt")])

    def search_entries(query: str, *, anime: bool) -> list[Entry]:
        client.searched.append((query, anime))
        return client.entries if query == "Correct title" else []

    monkeypatch.setattr(client, "search_entries", search_entries)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--anime" if anime else "--no-anime"],
        obj=state(client),
        input="   \nStill wrong\nCorrect title\n1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    queries = ["Wedding Impossible", "Wedding Impossible 2024"]
    assert client.searched == [
        (query, anime) for query in [*queries, "Still wrong", "Correct title"]
    ]
    assert "Search title:" in result.stderr
    assert "Still wrong" in result.stderr
    assert "Correct title" in result.stderr
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1
    assert "Correct title" not in result.stdout
    assert releases(shlex.split(result.stdout)) == ["Group"]


@pytest.mark.parametrize("fail_at", [0, 1, 2])
@pytest.mark.parametrize(
    "error, reason",
    [
        (JimakuError(429, "retry later"), "HTTP 429"),
        (requests.Timeout("/api/entries/search?query=private"), "timed out"),
    ],
)
def test_search_api_errors_stop_instead_of_trying_another_query(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail_at: int,
    error: Exception,
    reason: str,
) -> None:
    (tmp_path / "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv").touch()
    client = SearchClient([])
    queries = ["Wedding Impossible", "Wedding Impossible 2024", "Manual title"]

    def search_entries(query: str, *, anime: bool) -> list[Entry]:
        client.searched.append((query, anime))
        if len(client.searched) == fail_at + 1:
            raise error
        return []

    monkeypatch.setattr(client, "search_entries", search_entries)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--download"],
        obj=state(client),
        input="Manual title\n",
    )

    assert result.exit_code == 1
    assert f"error: could not search entries: {reason}" in result.stderr.splitlines()
    # Neither the server's text nor a request error's message is printed.
    assert "retry later" not in result.stderr and "private" not in result.stderr
    assert ("Search title:" in result.stderr) is (fail_at == 2)
    assert client.searched == [(query, True) for query in queries[: fail_at + 1]]
    assert client.listed == []
    assert result.stdout == ""


def test_manual_retry_api_failure_emits_no_command_or_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([])

    def search_entries(query: str, *, anime: bool) -> list[Entry]:
        client.searched.append((query, anime))
        if query == "Show":
            return client.entries
        raise requests.Timeout("/api/entries/search?query=private")

    monkeypatch.setattr(client, "search_entries", search_entries)
    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--download"],
        obj=state(client),
        input="ctrl-r\nManual title\nAnother title\n",
    )

    assert result.exit_code == 1
    assert "error: could not search entries: timed out" in result.stderr.splitlines()
    assert "private" not in result.stderr
    assert client.searched == [("Show", True), ("Manual title", True)]
    assert client.listed == []
    assert result.stdout == ""


@pytest.mark.parametrize("run_download", [False, True])
def test_cancelling_manual_title_search_emits_nothing(
    tmp_path: Path,
    run_download: bool,
) -> None:
    (tmp_path / "Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv").touch()
    client = SearchClient([])
    client.entries = []

    result = CliRunner().invoke(
        app,
        [str(tmp_path), "--download" if run_download else "--no-download"],
        obj=state(client),
        input="Manual title\n",
    )

    assert result.exit_code == 1
    assert "Search title:" in result.stderr
    assert client.searched == [
        ("Wedding Impossible", True),
        ("Wedding Impossible 2024", True),
        ("Manual title", True),
    ]
    assert client.listed == []
    assert result.stdout == ""


def test_search_uses_the_alternate_when_the_primary_title_is_missing(
    tmp_path: Path,
) -> None:
    (tmp_path / "[HYSUB][Hidan no Aria][01][JP].mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    result = CliRunner().invoke(
        app, [str(tmp_path)], obj=state(client), input="1\n1\n", catch_exceptions=False
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("Hidan no Aria", True)]
    assert "Searching for Hidan no Aria" in result.stderr
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1


def test_search_rejects_unusable_titles_before_api_calls(tmp_path: Path) -> None:
    (tmp_path / "S01E01.mkv").touch()
    client = SearchClient([])

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "error: could not determine a title from S01E01.mkv" in result.stderr
    assert client.searched == client.listed == []


def test_search_recovers_with_manual_title_when_parsing_fails(tmp_path: Path) -> None:
    (tmp_path / "S01E01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    result = CliRunner().invoke(
        app,
        [str(tmp_path)],
        obj=state(client),
        input="Show\n1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("Show", True)]
    assert client.listed == [42]
    assert "Search title:" in result.stderr
    assert result.stdout.startswith("jimaku download ")
    assert result.stdout.count("\n") == 1


@pytest.mark.parametrize(
    "flag, anime",
    [
        ("--anime", True),
        ("--no-anime", False),
        ("--drama", False),
    ],
)
def test_empty_results_suggest_live_action_only_for_anime_search(
    tmp_path: Path, flag: str, anime: bool
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([])
    client.entries = []

    result = CliRunner().invoke(app, [str(tmp_path), flag], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "error: no entries found for 'Show'" in result.stderr
    assert ("Use --no-anime or --drama to search live action" in result.stderr) is anime
    assert client.searched == [("Show", anime)]


def test_unknown_release_becomes_an_episode_independent_regex(tmp_path):
    for episode in (1, 2):
        (tmp_path / f"Show - {episode:02}.mkv").touch()
    first = subtitle("Show - 01 (CR 1920x1080 x264 AAC).srt")
    second = subtitle("Show - 02 (CR 1920x1080 x264 AAC).ass")
    client = SearchClient([first, second])

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    [pattern] = releases(shlex.split(result.stdout))
    assert pattern.startswith("re:")
    assert match(pattern, first.name, movie=False)
    assert match(pattern, second.name, movie=False)
    assert not match(pattern, "Show - 02 (Netflix 1920x1080 x264 AAC).srt", movie=False)
    assert not match(pattern, "Show - 02 (CR 1280x720 x264 AAC).srt", movie=False)
    assert result.stderr.count("Subtitle release:") == 1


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
        [str(directory), "--no-anime", "--prefer-format", "ASS", *flags],
        obj=state(client),
        input="2\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    command = shlex.split(result.stdout)
    assert command[:3] == ["jimaku", "download", str(directory.resolve())]
    assert command[command.index("--id") + 1] == "99"
    assert command[command.index("--prefer-format") + 1] == "ass"
    assert releases(command) == ["AssGroup"]
    for name in switches:
        assert (f"--{name}" in command) is enabled
        assert f"--no-{name}" not in command
    assert "--no-anime" not in command
    assert client.searched == [("Show", False)]
    assert client.listed == [99]


@pytest.mark.parametrize("case", ["missing", "file", "empty", "no-entries"])
def test_unusable_search_input_reports_an_error_without_a_command(tmp_path, case):
    directory = tmp_path / "videos"
    client = SearchClient([])
    if case == "file":
        directory.touch()
    elif case != "missing":
        directory.mkdir()
        if case == "no-entries":
            (directory / "Show - 01.mkv").touch()
            client.entries = []
        else:
            (directory / "not-a-video.txt").touch()
            (directory / "not-a-file.mkv").mkdir()

    result = CliRunner().invoke(app, [str(directory)], obj=state(client))

    assert result.exit_code in (1, 2)
    assert result.stdout == ""
    expected = {
        "missing": "Invalid value",
        "file": "Invalid value",
        "empty": "no video files",
        "no-entries": "no entries found",
    }[case]
    assert expected in result.stderr
    assert client.listed == []
    assert client.searched == ([("Show", True)] if case == "no-entries" else [])


@pytest.mark.parametrize("empty_only", [False, True])
def test_missing_subtitles_are_reported_without_prompting(tmp_path, empty_only):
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

    assert "error: Show - 01.mkv: no subtitles available" in result.stderr
    assert client.listed == [42]
    assert "Show - 01.zip" not in result.stderr
    if empty_only:
        assert result.exit_code == 1
        assert result.stdout == ""
        assert "Subtitle release:" not in result.stderr
    else:
        assert result.exit_code == 0, result.stderr
        assert releases(shlex.split(result.stdout)) == ["Group"]
        assert result.stderr.count("Subtitle release:") == 1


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
def test_listing_failure_exits_before_any_prompt(tmp_path, error, reason):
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
    assert "Subtitle release:" not in result.stderr
    assert client.listed == [42]


def test_directory_read_failure_is_reported_on_stderr(tmp_path, monkeypatch):
    def unreadable(path):
        raise PermissionError("directory read denied")

    monkeypatch.setattr(Path, "iterdir", unreadable)
    client = SearchClient([])
    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "directory read denied" in result.stderr
    assert client.searched == []


def test_unreadable_episode_is_not_treated_as_a_movie(tmp_path):
    (tmp_path / "Show.S01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "could not determine an episode number" in result.stderr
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


def test_movie_search_defaults_to_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "A Silent Voice.MKV").touch()
    client = SearchClient([subtitle("A Silent Voice.srt")])

    result = CliRunner().invoke(
        app, [], obj=state(client), input="1\n1\n", catch_exceptions=False
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("A Silent Voice", True)]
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
    assert client.searched == [("Show", True)]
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
    assert "Aborted" in result.stderr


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
        args: list[str], *, input: bytes, env: dict[str, str], **_options: object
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
        return subprocess.CompletedProcess(args, 0, stdout=input)

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", select)
    if outcome == "cancel":
        with pytest.raises(typer.Abort):
            _ = choose("Entry", ["Show"])
    elif outcome == "launch-error":
        with pytest.raises(typer.Exit) as error:
            _ = choose("Entry", ["Show"])
        assert error.value.exit_code == 1
    else:
        assert choose("Entry", ["Show"]) == ("", [0])
    parent_unchanged = dict(os.environ) == original
    assert parent_unchanged


def test_fzf_launch_failure_is_reported_without_a_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])

    def unavailable(*_args: object, **_kwargs: object) -> str:
        raise FileNotFoundError("fzf executable missing")

    monkeypatch.setattr("jimaku_cli.search.subprocess.run", unavailable)
    result = CliRunner().invoke(app, [str(tmp_path), "--download"], obj=state(client))

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "error: could not run fzf: fzf executable missing" in result.stderr
    assert client.listed == []


@pytest.mark.parametrize(
    "returncode, stdout", [(0, b""), (1, b""), (2, b"0\tShow\n"), (130, b"")]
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
    client = SearchClient(
        [
            subtitle("[SrtGroup] Show - 01.srt"),
            subtitle("[AssGroup] Show - 01.ass"),
        ]
    )
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    preferences = {
        "JIMAKU_SEARCH_PREFER_FORMAT": "ASS",
        "JIMAKU_SEARCH_ALL": "true",
        "JIMAKU_SEARCH_RENAME": "true",
        "JIMAKU_SEARCH_OVERWRITE": "true",
        "JIMAKU_SEARCH_SYNC": "true",
        "JIMAKU_SEARCH_ANIME": "false",
        "JIMAKU_SEARCH_DOWNLOAD": "true",
    }
    for name, value in preferences.items():
        monkeypatch.setenv(name, value)
    runner = CliRunner()
    switches = ["all", "rename", "overwrite", "sync"]
    base = ["jimaku", "download", str(tmp_path.resolve()), "--id", "42"]

    inherited = runner.invoke(
        cli.app,
        ["search", str(tmp_path), "--no-download"],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert inherited.exit_code == 0, inherited.stderr
    assert shlex.split(inherited.stdout) == [
        *base,
        "--release",
        "AssGroup",
        "--prefer-format",
        "ass",
        *(f"--{name}" for name in switches),
    ]
    assert client.searched == [("Show", False)]
    assert client.listed == [42]
    assert list(tmp_path.iterdir()) == [video]

    overridden = runner.invoke(
        cli.app,
        [
            "search",
            str(tmp_path),
            "--prefer-format",
            "SRT",
            *(f"--no-{name}" for name in switches),
            "--anime",
            "--no-download",
        ],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert overridden.exit_code == 0, overridden.stderr
    assert shlex.split(overridden.stdout) == [*base, "--release", "SrtGroup"]
    assert client.searched == [("Show", False), ("Show", True)]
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
    assert shlex.split(defaults.stdout) == [*base, "--release", "SrtGroup"]
    assert client.searched == [("Show", False), ("Show", True), ("Show", True)]
    assert client.listed == [42, 42, 42]
    assert list(tmp_path.iterdir()) == [video]


def test_search_environment_and_cli_use_native_last_occurrence_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient(
        [
            subtitle("[SrtGroup] Show - 01.srt"),
            subtitle("[AssGroup] Show - 01.ass"),
        ]
    )
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_SYNC", "true")
    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "ASS")

    result = CliRunner().invoke(
        cli.app,
        [
            "search",
            str(tmp_path),
            "--sync",
            "--no-sync",
            "--prefer-format",
            "ass",
            "--prefer-format",
            "srt",
        ],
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
        "SrtGroup",
        "--rename",
    ]
    assert list(tmp_path.iterdir()) == [video]


@pytest.mark.parametrize(
    "envvar, value, diagnostic",
    [
        ("JIMAKU_SEARCH_PREFER_FORMAT", "zip", "--prefer-format"),
        ("JIMAKU_SEARCH_SYNC", "maybe", "--sync"),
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


def test_cli_options_override_invalid_search_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "Show - 01.mkv"
    video.touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "invalid")
    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "zip")

    result = CliRunner().invoke(
        cli.app,
        ["search", str(tmp_path), "--rename", "--prefer-format", "SRT"],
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
        "--rename",
    ]
    assert list(tmp_path.iterdir()) == [video]


@pytest.mark.parametrize(
    "env_anime, flags, expected_anime",
    [
        ("true", ["--drama"], False),
        ("invalid", ["--drama"], False),
        ("true", ["--drama", "--anime"], True),
        ("false", ["--anime", "--drama"], False),
        ("true", ["--no-anime", "--drama"], False),
        ("true", ["--drama", "--no-anime"], False),
    ],
)
def test_drama_alias_participates_in_anime_option_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env_anime: str,
    flags: list[str],
    expected_anime: bool,
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = SearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_SEARCH_ANIME", env_anime)

    result = CliRunner().invoke(
        app,
        [str(tmp_path), *flags],
        obj=state(client),
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stderr
    assert client.searched == [("Show", expected_anime)]
    command = shlex.split(result.stdout)
    assert not {"--anime", "--no-anime", "--drama"} & set(command)


@pytest.mark.parametrize(
    "flags", [["--release", "Group"], ["--prefer-format", "zip"], ["--no-drama"]]
)
def test_invalid_options_are_rejected_before_searching(tmp_path, flags):
    client = SearchClient([])

    result = CliRunner().invoke(app, [str(tmp_path), *flags], obj=state(client))

    assert result.exit_code == 2
    assert result.stdout == ""
    assert client.searched == client.listed == []


def test_api_labels_cannot_inject_terminal_control_characters(tmp_path):
    (tmp_path / "Show.mkv").touch()
    client = SearchClient(
        [
            subtitle("[Group] Show - 01.srt"),
            subtitle("evil\n\x1b[31m.srt"),
        ]
    )
    client.entries = [Entry(42, "Show\n\x1b[31m", "2026-01-01T00:00:00Z")]

    result = CliRunner().invoke(app, [str(tmp_path)], obj=state(client), input="1\n1\n")

    assert result.exit_code == 0, result.stderr
    assert r"Show\n\x1b[31m" in result.stderr
    assert r"evil\n\x1b[31m.srt" in result.stderr
    assert "\x1b" not in result.stderr
    assert result.stdout.count("\n") == 1


def test_emitted_command_preserves_ansi_directory(tmp_path):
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
    assert r"Show\x1b[31m" in result.stderr
    assert "\x1b" not in result.stderr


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
    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "ass")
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
    assert list(directory.iterdir()) == [video]

    replay_directory = tmp_path / "replay"
    replay_directory.mkdir()
    monkeypatch.chdir(replay_directory)
    monkeypatch.setenv("JIMAKU_SEARCH_RENAME", "invalid")
    monkeypatch.setenv("JIMAKU_SEARCH_PREFER_FORMAT", "zip")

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
        Entry(42, "Series", "2026-01-01T00:00:00Z"),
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


def test_unparsed_release_command_replay_preserves_codec(tmp_path, monkeypatch):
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
            "--prefer-format",
            "srt",
        ],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert search.stderr.count("Subtitle release:") == 1
    assert len(releases(shlex.split(search.stdout))) == 1
    assert not list(tmp_path.glob("*.srt"))
    assert not list(tmp_path.glob("*.ass"))

    # Replay the real matcher: an unrelated codec must not win on format preference.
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str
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
        ["search", str(tmp_path), "--no-anime"],
        input="1\n1\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert client.searched == [("水曜日の情事", False)]
    assert search.stderr.count("Subtitle release:") == 1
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


def test_versioned_release_command_replay_preserves_dotted_codec(tmp_path, monkeypatch):
    (tmp_path / "Show - 264v2.mkv").touch()
    selected = subtitle("Show - 264v2 (CR 1920x1080 h.264 AAC).ass")
    wrong_codec = subtitle("Show - 264v2 (CR 1920x1080 h.265 AAC).srt")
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
            "--prefer-format",
            "srt",
        ],
        input="1\n2\n",
        catch_exceptions=False,
    )

    assert search.exit_code == 0, search.stderr
    assert f"2. {selected.name}" in search.stderr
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
    assert result.stderr.splitlines()[-4:] == [
        f"Show (https://jimaku.cc/entry/42) -> {tmp_path.name}/",
        "  downloaded  E01  [Group] Show - 01.srt",
        "",
        "1 downloaded",
    ]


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
        *expected,
    ]


class LoggingSearchClient(SearchClient):
    """Logs the way the real client does, so diagnostics have something to show."""

    def get_files(self, entry_id: int) -> list[FileEntry]:
        logging.getLogger("jimaku_cli.api").debug("listing fixture")
        return super().get_files(entry_id)


def test_search_verbosity_never_reaches_the_command_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "Show - 01.mkv").touch()
    client = LoggingSearchClient([subtitle("[Group] Show - 01.srt")])
    monkeypatch.setenv("JIMAKU_API_KEY", "fixture-key")
    monkeypatch.setattr(cli, "JimakuClient", lambda **kwargs: client)
    runner = CliRunner()
    directory = str(tmp_path)

    plain = runner.invoke(
        cli.app, ["search", directory], input="1\n1\n", catch_exceptions=False
    )

    assert plain.exit_code == 0, plain.stderr
    assert "listing fixture" not in plain.stderr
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
        assert result.stderr.count("listing fixture") == (1 if verbose else 0)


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
