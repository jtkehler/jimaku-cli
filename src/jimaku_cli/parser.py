"""Episodes, titles and releases parsed from filenames.

Remote files are matched to a video's episode from one listing request: a file answers
for the range in its NFKC-normalized name and for the range its entry's relation rules
move that range to. A video's own number is never renumbered.
"""

import json
import logging
import os
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Self

import anitopy
import guessit
import typer

from .api import TRANSFER_ERRORS, Entry, FileEntry, JimakuClient
from .output import cause_chain
from .postprocess import temporary_path

logger = logging.getLogger(__name__)

APP_NAME = "jimaku-cli"
RELATIONS_FILE = "anime-relations.json"

GUESSIT_OPTIONS = {
    "no_user_config": True,
    "name_only": True,  # NFKC can introduce a slash (／ → /) inside a basename.
    "episode_prefer_number": True,
    "date_year_first": True,
    "excludes": ["country"],
    "advanced_config": {
        "other": {"other": {"Subtitle Flag": ["sdh", "cc", "forced"]}},
        "episodes": {"episode_words": ["エピソード"]},
    },
}


@dataclass(frozen=True)
class EpisodeRange:
    """An anime-relations episode range as jimaku serializes it.

    `last` is None when the range is open-ended. A `single` destination receives
    every episode of its source range.
    """

    first: int
    last: int | None
    single: bool = False

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Self:
        match data["type"]:
            case "inclusive":
                return cls(data["begin"], data["end"])
            case "from":
                return cls(data["value"], None)
            case _:  # "number"
                return cls(data["value"], data["value"], single=True)


@dataclass(frozen=True)
class Rule:
    """An anime-relations rule that renumbers episodes within one AniList entry."""

    source: EpisodeRange
    destination: EpisodeRange


@dataclass(frozen=True)
class Listing:
    """An entry's files, each read once for the episodes it covers."""

    files: list[FileEntry]
    # Empty for movies; otherwise parallel to `files`: own range, then any renumbered one.
    ranges: list[list[tuple[int, int]]]
    movie: bool

    @classmethod
    def fetch(cls, client: JimakuClient, entry: Entry) -> Self:
        """One listing request, plus anime relations when the entry can be renumbered.

        A movie entry has no episodes, so its files are never read for one.
        """
        files = client.get_files(entry.id)
        if entry.flags.movie:
            return cls(files, [], movie=True)
        rules = load_rules(client, entry)
        return cls(files, [_readings(file.name, rules) for file in files], movie=False)

    def for_episode(self, episode: int | None) -> list[FileEntry]:
        """Files for a video's episode; all of them for numberless videos and movies.

        A file matches through either of its ranges; the video's number is taken as given.
        """
        if episode is None or self.movie:
            return self.files
        return [
            file
            for file, spans in zip(self.files, self.ranges, strict=True)
            if any(first <= episode <= last for first, last in spans)
        ]


def normalize(filename: str) -> str:
    """NFKC-normalize a filename before parsing so fullwidth forms parse like ASCII."""
    return unicodedata.normalize("NFKC", filename)


@cache
def _anitopy(normalized: str) -> Mapping[str, str | list[str]]:
    try:
        return anitopy.parse(normalized) or {}
    except AttributeError:
        # Anitopy 2.1.1 reads the category of a missing next token: after a final
        # episode or volume keyword, and after a final number that follows a bracket.
        return {}


@cache
def _guessit(normalized: str, movie: bool) -> Mapping[str, object]:
    # Non-movie entries can contain numberless OVAs. Let GuessIt infer their type.
    options = GUESSIT_OPTIONS | {"type": "movie"} if movie else GUESSIT_OPTIONS
    # A plain dict lets GuessIt's underlying match objects be released.
    return dict(guessit.guessit(normalized, options))


def parse_titles(filename: str) -> list[str]:
    """Distinct search queries in priority order, fresh for each search."""
    name = normalize(filename)
    titles = (_guessit(name, False).get("title"), _anitopy(name).get("anime_title"))
    return list(dict.fromkeys(t for t in titles if isinstance(t, str) and t.strip()))


def parse_episode(filename: str) -> int | None:
    """Prefer a single decimal episode from Anitopy, then an integer from GuessIt."""
    name = normalize(filename)
    episode = _anitopy(name).get("episode_number")
    if isinstance(episode, str) and episode.isdecimal():
        return int(episode)

    guessed = _guessit(name, False).get("episode")
    return guessed if isinstance(guessed, int) else None


def video_episode(filename: str, *, movie: bool) -> int | None:
    """Return the video's episode number or None for movies and numberless videos.

    Movie entries skip filename parsing. Otherwise, raise ValueError if the
    filename identifies an episode but yields no episode number.
    """
    if movie:
        return None
    episode = parse_episode(filename)
    if (
        episode is None
        and _guessit(normalize(filename), movie).get("type") == "episode"
    ):
        raise ValueError(filename)
    return episode


def parse_episode_range(filename: str) -> tuple[int, int] | None:
    """The first and last episode a remote filename names, after NFKC normalization."""
    numbers = _anitopy(normalize(filename)).get("episode_number")
    if isinstance(numbers, list):
        if not numbers or not numbers[0].isdecimal():
            return None
        first = int(numbers[0])
        last = int(numbers[1]) if len(numbers) > 1 and numbers[1].isdecimal() else first
        return first, last
    # A fractional subtitle must not serve the ordinary episode.
    if numbers is not None and not numbers.isdecimal():
        return None
    episode = parse_episode(filename)
    return (episode, episode) if episode is not None else None


def parse_release(filename: str, *, movie: bool) -> str | None:
    """The release group, falling back to the streaming service."""
    result = _guessit(normalize(filename), movie)
    for key in ("release_group", "streaming_service"):
        release = result.get(key)
        if isinstance(release, str):
            return release
    return None


def renumber(rules: Sequence[Rule], episode: int) -> int | None:
    """Where the entry's relation rules move an episode; None if no rule covers it."""
    for rule in rules:
        source, destination = rule.source, rule.destination
        if episode < source.first or (
            source.last is not None and episode > source.last
        ):
            continue
        found = (
            destination.first
            if destination.single
            else destination.first + episode - source.first
        )
        if destination.last is None or found <= destination.last:
            return found
    return None


def load_rules(client: JimakuClient, entry: Entry) -> list[Rule]:
    """anime-relations rules renumbering this entry's episodes within the entry.

    Entries without an AniList ID have none and make no request.
    """
    if entry.anilist_id is None:
        return []
    relations = _relations(client)
    return [
        Rule(
            EpisodeRange.from_json(item["source"]),
            EpisodeRange.from_json(item["destination"]),
        )
        for item in relations["relations"].get(str(entry.anilist_id), [])
        if item["anilist_id"] == entry.anilist_id
    ]


def _readings(filename: str, rules: Sequence[Rule]) -> list[tuple[int, int]]:
    """A remote file's own episode range, then its renumbered range if both ends move."""
    span = parse_episode_range(filename)
    if span is None:
        return []
    first, last = renumber(rules, span[0]), renumber(rules, span[1])
    if first is None or last is None:
        return [span]
    return [span, (first, last)]


def _relations(client: JimakuClient) -> dict[str, Any]:
    """jimaku's anime-relations document, cached in the app directory by content hash."""
    path = Path(typer.get_app_dir(APP_NAME)) / RELATIONS_FILE
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cached["hash"], str) or not isinstance(
            cached["relations"], dict
        ):
            cached = None
    except (OSError, ValueError, KeyError, TypeError):
        cached = None
    try:
        if cached is not None and client.get_anime_relations_hash() == cached["hash"]:
            return cached
        relations = client.get_anime_relations()
    except TRANSFER_ERRORS as error:
        if cached is None:
            raise
        # Class names only: a transfer error's message can hold a URL or a header.
        logger.debug("Using cached anime relations: %s", cause_chain(error))
        return cached
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = temporary_path(path, "jimaku")
        try:
            partial.write_text(json.dumps(relations), encoding="utf-8")
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)
    except OSError:
        logger.debug("Could not cache anime relations", exc_info=True)
    return relations
