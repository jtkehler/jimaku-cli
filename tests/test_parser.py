"""Filename parsing and client-side episode matching through anime relations."""

import json
from pathlib import Path
from typing import Any

import pytest
import typer

from jimaku_cli import parser
from jimaku_cli.api import Entry, EntryFlags, FileEntry, JimakuClient, JimakuError
from jimaku_cli.parser import (
    Listing,
    parse_episode,
    parse_episode_range,
    parse_release,
    parse_title,
    video_episode,
)

from .helpers import logging_session

RULE = {
    "anilist_id": 200,
    "source": {"type": "inclusive", "begin": 13, "end": 24},
    "destination": {"type": "inclusive", "begin": 1, "end": 12},
}


@pytest.fixture
def fresh_parsers(request: pytest.FixtureRequest) -> None:
    """Isolate mocked library results from the other tests."""
    for parse in (parser._anitopy, parser._guessit):
        parse.cache_clear()
        request.addfinalizer(parse.cache_clear)


@pytest.fixture(autouse=True)
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(typer, "get_app_dir", lambda name: str(tmp_path / name))
    return tmp_path / "jimaku-cli" / "anime-relations.json"


def remote(name: str) -> FileEntry:
    return FileEntry(
        "https://example.invalid/subtitle", name, 8, "2026-01-01T00:00:00Z"
    )


def entry(anilist_id: int | None = 200, *, movie: bool = False) -> Entry:
    return Entry(
        1,
        "Show",
        "2026-01-01T00:00:00Z",
        EntryFlags(anime=True, movie=movie),
        anilist_id=anilist_id,
    )


def names(files: list[FileEntry]) -> list[str]:
    return [file.name for file in files]


class RelationsClient(JimakuClient):
    """One entry's listing and an anime-relations document, recording each request.

    It never starts a session, so a request not stubbed here fails instead of
    reaching jimaku.cc.
    """

    def __init__(  # pyright: ignore[reportMissingSuperCall]
        self,
        names: list[str],
        relations: dict[str, list[dict[str, Any]]] | None = None,
        hash: str = "v1",
    ) -> None:
        self.files = [remote(name) for name in names]
        self.document: dict[str, Any] = {
            "hash": hash,
            "created_at": "2026-01-01T00:00:00Z",
            "relations": relations or {},
        }
        self.requests: list[str] = []
        self.offline = False

    def get_files(self, entry_id: int) -> list[FileEntry]:
        self.requests.append("files")
        return self.files

    def get_anime_relations_hash(self) -> str:
        self.requests.append("date")
        if self.offline:
            raise JimakuError(503, "offline")
        return self.document["hash"]

    def get_anime_relations(self) -> dict[str, Any]:
        self.requests.append("relations")
        if self.offline:
            raise JimakuError(503, "offline")
        return self.document


def test_renumbering_applies_to_remote_files_only() -> None:
    client = RelationsClient(
        ["Show S01E13.srt", "Show S02E01.srt", "Show S02E02.srt"], {"200": [RULE]}
    )

    listing = Listing.fetch(client, entry())

    assert names(listing.for_episode(1)) == ["Show S01E13.srt", "Show S02E01.srt"]
    assert names(listing.for_episode(13)) == ["Show S01E13.srt"]
    assert names(listing.for_episode(14)) == []


def test_rules_moving_episodes_to_another_anime_are_ignored() -> None:
    sequel = {
        "anilist_id": 300,
        "source": {"type": "inclusive", "begin": 14, "end": 26},
        "destination": {"type": "inclusive", "begin": 1, "end": 13},
    }
    client = RelationsClient(["Show - 01.srt", "Show - 14.srt"], {"200": [sequel]})

    listing = Listing.fetch(client, entry())

    assert names(listing.for_episode(1)) == ["Show - 01.srt"]
    assert names(listing.for_episode(14)) == ["Show - 14.srt"]


@pytest.mark.parametrize(
    "source, destination, episode, files",
    [
        (
            {"type": "inclusive", "begin": 13, "end": 24},
            {"type": "inclusive", "begin": 1, "end": 12},
            2,
            ["Show - 14.srt", "Show - 15.srt"],
        ),
        (
            {"type": "from", "value": 25},
            {"type": "from", "value": 1},
            6,
            ["Show - 30.srt", "Show - 29.srt"],
        ),
        (
            {"type": "inclusive", "begin": 1, "end": 2},
            {"type": "number", "value": 1},
            1,
            ["Show - 02.srt", "Show - 03.srt"],
        ),
    ],
    ids=["inclusive", "from", "number"],
)
def test_each_relation_range_type_renumbers(
    source: dict[str, Any], destination: dict[str, Any], episode: int, files: list[str]
) -> None:
    rule = {"anilist_id": 200, "source": source, "destination": destination}
    client = RelationsClient(files, {"200": [rule]})

    listing = Listing.fetch(client, entry())

    assert names(listing.for_episode(episode)) == files[:1]


def test_numberless_videos_receive_the_whole_listing() -> None:
    files = ["Show - 01.srt", "Show - OVA.srt"]
    client = RelationsClient(files)
    listing = Listing.fetch(client, entry(anilist_id=None))

    assert names(listing.for_episode(None)) == files
    assert names(listing.for_episode(1)) == ["Show - 01.srt"]
    assert client.requests == ["files"]


def test_a_movie_entry_reads_no_remote_file_for_an_episode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def read(filename: str) -> tuple[int, int] | None:
        raise AssertionError(f"read {filename} for an episode")

    monkeypatch.setattr(parser, "parse_episode_range", read)
    files = ["Show - 01.srt", "Show - OVA.srt"]

    client = RelationsClient(files, {"200": [RULE]})

    listing = Listing.fetch(client, entry(movie=True))

    assert names(listing.for_episode(13)) == files
    assert client.requests == ["files"]


def test_video_episode_classifies_numbered_numberless_and_unreadable() -> None:
    assert video_episode("Show - 13.mkv", movie=False) == 13
    assert video_episode("水曜日の情事 ＃01.mkv", movie=False) == 1
    assert video_episode("A Silent Voice.mkv", movie=False) is None
    assert video_episode("Show - OVA.mkv", movie=False) is None
    with pytest.raises(ValueError):
        _ = video_episode("Show.S01.mkv", movie=False)
    with pytest.raises(ValueError) as exc_info:
        _ = video_episode("Show．Ｓ０１．mkv", movie=False)
    assert exc_info.value.args == ("Show．Ｓ０１．mkv",)


def test_video_episode_reads_no_filename_for_a_movie_listing() -> None:
    assert video_episode("Pocket Monsters Movie 07.mkv", movie=True) is None
    assert video_episode("Show.S01.mkv", movie=True) is None


@pytest.mark.usefixtures("fresh_parsers")
def test_parsers_share_normalized_results_across_fields_and_entry_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parsed: list[str] = []
    guessed: list[tuple[str, dict[str, object]]] = []

    def anitopy(name: str) -> dict[str, str]:
        parsed.append(name)
        return {"episode_number": "01", "anime_title": "Alternate"}

    def guessit(name: str, options: dict[str, object]) -> dict[str, object]:
        guessed.append((name, options.copy()))
        group = "Movie" if options.get("type") == "movie" else "Series"
        return {"episode": 20, "title": "Primary", "release_group": group}

    monkeypatch.setattr("jimaku_cli.parser.anitopy.parse", anitopy)
    monkeypatch.setattr("jimaku_cli.parser.guessit.guessit", guessit)
    raw = "Ｓｈｏｗ／… ＃０１.srt"
    normalized = "Show/... #01.srt"
    assert parse_episode(raw) == 1
    assert parse_episode_range(normalized) == (1, 1)
    assert guessed == []
    assert parse_title(raw) == "Primary"
    assert parse_title(normalized) == "Primary"
    assert parse_release(normalized, movie=False) == "Series"
    assert parse_release(raw, movie=True) == "Movie"
    assert parse_release(raw, movie=False) == "Series"
    assert parse_episode(raw) == 1
    assert parsed == [normalized]
    assert "type" not in parser.GUESSIT_OPTIONS
    assert guessed == [
        (normalized, parser.GUESSIT_OPTIONS),
        (normalized, parser.GUESSIT_OPTIONS | {"type": "movie"}),
    ]


@pytest.mark.usefixtures("fresh_parsers")
@pytest.mark.parametrize("unusable", [None, "", "   ", ["Show"]])
def test_title_ignores_unusable_values(
    monkeypatch: pytest.MonkeyPatch, unusable: object
) -> None:
    def guessit(_name: str, _options: dict[str, object]) -> dict[str, object]:
        return {"title": unusable}

    monkeypatch.setattr("jimaku_cli.parser.guessit.guessit", guessit)
    assert parse_title("Show - 01.mkv") is None


def test_title_uses_only_guessit(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(name: str) -> None:
        pytest.fail(f"Anitopy called for title of {name}")

    monkeypatch.setattr(parser, "_anitopy", unexpected)
    assert parse_title("Ｓｈｏｗ ＵＳ - ０２.mkv") == "Show US"
    assert parse_title("[HYSUB][Hidan no Aria][01][JP].mkv") is None
    assert parse_title("S01E01.mkv") is None


def test_hi_in_a_title_preserves_the_title_and_release() -> None:
    stem = "[CoalGuys] Ano Hi Mita Hana no Namae - 01"
    assert parse_title(f"{stem}.mkv") == "Ano Hi Mita Hana no Namae"
    assert parse_release(f"{stem}.ass", movie=False) == "CoalGuys"


@pytest.mark.parametrize(
    "filename, expected",
    [
        ("水曜日の情事 ＃01.mkv", 1),
        ("水曜日の情事\u3000＃０１.mkv", 1),
        ("Show．Ｓ０１Ｅ０１.mkv", 1),
        ("極工夫道.S01.エピソード10.mkv", 10),
        ("Show - 01-02.mkv", None),
        ("Show - 01／02.mkv", None),
    ],
)
def test_single_episodes(filename: str, expected: int | None) -> None:
    assert parse_episode(filename) == expected


@pytest.mark.parametrize(
    "filename, expected",
    [
        ("[Group] Show - 01v2 [1080p].srt", (1, 1)),
        ("Show - 01-02.srt", (1, 2)),
        ("ショー 第03話.srt", (3, 3)),
        ("水曜日の情事 ＃01.srt", (1, 1)),
        ("水曜日の情事\u3000＃０１.srt", (1, 1)),
        ("Show\u3000＃０１－０２.srt", (1, 2)),
        ("Show．Ｓ０１Ｅ０１.srt", (1, 1)),
        ("極工夫道.S01.エピソード10.srt", (10, 10)),
        ("Show-213.srt", (213, 213)),
        ("Show - 00.srt", (0, 0)),
        ("Show - 01／02.srt", None),
        ("Show - 03.5.srt", None),
        ("Show - OVA.srt", None),
    ],
)
def test_remote_episode_ranges(filename: str, expected: tuple[int, int] | None) -> None:
    assert parse_episode_range(filename) == expected


@pytest.mark.parametrize(
    "stem, episode, title",
    [
        ("Show Ep", None, "Show Ep"),
        ("Show - Episode", None, "Show"),
        ("Show Vol", None, "Show Vol"),
        ("[Group] Show Ep", None, "Show Ep"),
        ("Rozen_Maiden_(2013)_004", 4, "Rozen Maiden"),
    ],
)
def test_guessit_alone_reads_a_name_anitopy_raises_on(
    stem: str, episode: int | None, title: str
) -> None:
    span = None if episode is None else (episode, episode)

    assert video_episode(f"{stem}.mkv", movie=False) == episode
    assert parse_episode_range(f"{stem}.srt") == span
    assert parse_title(f"{stem}.mkv") == title


def test_a_remote_name_anitopy_raises_on_does_not_fail_the_listing() -> None:
    files = ["Show - 01.srt", "Show Ep.srt"]
    listing = Listing.fetch(RelationsClient(files), entry(anilist_id=None))

    assert names(listing.for_episode(1)) == ["Show - 01.srt"]
    assert names(listing.for_episode(None)) == files


def test_listing_matches_fullwidth_remote_names_and_preserves_raw_names() -> None:
    files = ["水曜日の情事 ＃01.srt", "水曜日の情事 ＃02.srt"]
    listing = Listing.fetch(RelationsClient(files), entry(anilist_id=None))

    assert names(listing.for_episode(1)) == ["水曜日の情事 ＃01.srt"]
    assert names(listing.for_episode(2)) == ["水曜日の情事 ＃02.srt"]


@pytest.mark.parametrize(
    "filename, expected",
    [
        ("[Ｇｒｏｕｐ] Show.S01E01.AMZN.WEB-DL.ja[sdh].srt", "Group"),
        ("Show.S01E01.WEBRip.Amazon.ja[sdh].srt", "Amazon"),
        ("Show - 01.SDH.srt", None),
        (
            "[WOWOWrip] Fate／stay night [Heaven's Feel] I.presage flower.ja.srt",
            "WOWOWrip",
        ),
    ],
)
def test_parse_release_normalizes_and_prefers_the_group(
    filename: str, expected: str | None
) -> None:
    assert parse_release(filename, movie=False) == expected


@pytest.mark.parametrize("flag", ["sdh", "cc", "hi", "forced"])
def test_subtitle_flags_do_not_hide_the_service(flag: str) -> None:
    name = f"Show.S01E01.1080p.AMZN.WEB-DL.ja[{flag}].srt"
    assert parse_release(name, movie=False) == "Amazon Prime"


def test_relations_are_cached_and_revalidated_by_hash(cache: Path) -> None:
    client = RelationsClient(["Show - 13.srt"], {"200": [RULE]})

    assert names(Listing.fetch(client, entry()).for_episode(1)) == ["Show - 13.srt"]
    assert client.requests == ["files", "relations"]
    assert json.loads(cache.read_text(encoding="utf-8"))["hash"] == "v1"

    client.requests.clear()
    assert names(Listing.fetch(client, entry()).for_episode(1)) == ["Show - 13.srt"]
    assert client.requests == ["files", "date"]

    client.document = {**client.document, "hash": "v2", "relations": {}}
    client.requests.clear()
    assert Listing.fetch(client, entry()).for_episode(1) == []
    assert client.requests == ["files", "date", "relations"]
    assert json.loads(cache.read_text(encoding="utf-8"))["hash"] == "v2"


def test_cached_relations_survive_an_unreachable_jimaku() -> None:
    client = RelationsClient(["Show - 13.srt"], {"200": [RULE]})
    _ = Listing.fetch(client, entry())
    client.offline = True

    assert names(Listing.fetch(client, entry()).for_episode(1)) == ["Show - 13.srt"]


def test_the_cache_fallback_logs_class_names_and_no_message(
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = RelationsClient(["Show - 13.srt"], {"200": [RULE]})
    _ = Listing.fetch(client, entry())
    client.offline = True

    with logging_session():
        _ = Listing.fetch(client, entry())

    # A transfer error's message can hold a URL or a header value, and so can its traceback.
    assert capsys.readouterr().err.splitlines() == [
        "DEBUG jimaku_cli.parser: Using cached anime relations: JimakuError"
    ]


def test_unreachable_relations_without_a_cache_fail() -> None:
    client = RelationsClient(["Show - 13.srt"], {"200": [RULE]})
    client.offline = True

    with pytest.raises(JimakuError):
        _ = Listing.fetch(client, entry())


def test_a_corrupt_cache_is_replaced(cache: Path) -> None:
    cache.parent.mkdir(parents=True)
    _ = cache.write_text("{", encoding="utf-8")
    client = RelationsClient(["Show - 13.srt"], {"200": [RULE]})

    assert names(Listing.fetch(client, entry()).for_episode(1)) == ["Show - 13.srt"]
    assert client.requests == ["files", "relations"]
    assert json.loads(cache.read_text(encoding="utf-8"))["hash"] == "v1"


def test_an_unwritable_cache_does_not_fail_the_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "blocker"
    blocker.touch()
    monkeypatch.setattr(typer, "get_app_dir", lambda name: str(blocker / name))
    client = RelationsClient(["Show - 13.srt"], {"200": [RULE]})

    assert names(Listing.fetch(client, entry()).for_episode(1)) == ["Show - 13.srt"]
