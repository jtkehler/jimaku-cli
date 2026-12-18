# Filename parsing for search and download

Implemented on 2026-12-15. The 2026-12-14 proposal used `95d270e` plus the
working tree on `fix/movie-entry-episodes` as its baseline. Measurements below come
from local probes with Anitopy 2.1.1, GuessIt 4.5.5 and Rebulk 6.0.3, the CLI's
installed versions.

**Keep separate parsing functions and cache the two library calls.** Callers
pass original basenames and receive numbers, ranges, titles or release names.
Both libraries read the same NFKC-normalized input. Keep the original string
for display, errors, file paths, regex matching and locating episode digits.
The goal is for a selection like `ごちそうさん ＃001.srt` to carry over to
`ごちそうさん ＃002.ass` without a second parser confirming the digits.

### Implementation checks

- 345 focused tests and 445 total passed. Ruff and `uv lock --check` passed.
  Basedpyright reported zero errors and 1,235 warnings, down from 1,267.
- The implemented code reproduced the episode, release and pattern counts
  below on both local manifests. The first video and title queries matched
  the GuessIt-first simulation for all 11,697 Kitsunekko and 323 Jimaku
  directories in the replay. The API and transfers were stubbed.
- A 12-video search and immediate download used 48 Anitopy calls and 37
  GuessIt calls with two named patterns. The `ごちそうさん` run took one
  release prompt. Replaying its command with cold caches selected all 12
  files, as did a separate run mapping remote episodes 13–24 to local 1–12.
- Two additional checks cover fullwidth separators. Spaces and commas
  between adjacent numbers keep the stem exact in either width. Sidecar
  labels use fullwidth slashes so NFKC cannot turn a group like `My／Group`
  into a directory path. Release matching uses the normalized `My/Group`.

## 1. Centralize parsing and reuse the results

- [x] Keep the library imports, normalization and field extraction in
  `parser.py`. Replace `guess()` and all direct library calls with the two
  private functions below. Public functions take the raw filename and use
  the existing `normalize()` before a cache lookup.
- [x] Keep `Listing`, `FileEntry`, `_readings(filename, rules)` and the
  handoff from search to download unchanged. Search sorts paths, reads
  titles from the first path, then lets the user switch entries. Immediate
  download fetches its own listing. Reuse the library results across those
  steps without attaching extra state to paths or files.
- [x] Use [`functools.cache`](https://docs.python.org/3/library/functools.html#functools.cache)
  on the library calls alone. Anitopy depends on the normalized basename.
  GuessIt also depends on the effective movie flag. Always pass both
  arguments to `_guessit` positionally so identical inputs share a key.
  Keep cached mappings private and treat them as read-only. Copy GuessIt's
  result to a plain `dict` so its Rebulk matches can be released.

```python
@cache
def _anitopy(normalized: str) -> Mapping[str, str | list[str]]:
    return anitopy.parse(normalized) or {}


@cache
def _guessit(normalized: str, movie: bool) -> Mapping[str, object]:
    options = GUESSIT_OPTIONS | {"type": "movie"} if movie else GUESSIT_OPTIONS
    return dict(guessit.guessit(normalized, options))


def parse_release(filename: str, *, movie: bool) -> str | None:
    result = _guessit(normalize(filename), movie)
    for key in ("release_group", "streaming_service"):
        value = result.get(key)
        if isinstance(value, str):
            return value
    return None
```

### Where the hint goes

Use the shared `GUESSIT_OPTIONS` from section 2. Set the type only for movies,
leaving the shared options unchanged when the user switches entries.

| Stage | Effective movie flag | Behavior |
|---|---|---|
| Search ordering and title queries | `False` | No entry yet. Let GuessIt infer the type. |
| Non-movie listing | `False` | Read episode numbers and ranges. Reuse preselection results for the same names. |
| Movie listing | `True` | Skip episode parsing. Use `type="movie"` for release lookups. |

`Listing.fetch` already skips remote ranges when `entry.flags.movie` is true.
`video_episode(filename, movie=listing.movie)` does the same for local videos. Thus
`parse_episode`, `parse_episode_range` and the initial `parse_titles` can use
the inferred type. Release selection, filtering and renaming run for both
kinds of entries and must pass `listing.movie`.

GuessIt's [type rule](https://github.com/guessit-io/guessit/blob/develop/guessit/rules/properties/type.py#L62-L66)
returns any supplied type unconditionally. Forcing `type="episode"` would
make the video check reject every numberless OVA.

**Checked on one-episode OVAs.** I joined the local anime entries by AniList
ID to [Kanso's AniList snapshot](https://github.com/Kanso-Project/database.anime.kanso/blob/f48bc6a293566118715ec25f7a5be04457c15f84/data/anime_metadata_anilist_catalog.db)
(2026-12-15 00:13 UTC) and selected `format = 'OVA' AND episodes = 1`.
This counts works independently of how many subtitle versions are available.
Jimaku records `flags.movie` directly. For Kitsunekko I used
[`anime_tv` for false and `anime_movie` for true](https://github.com/Ajatt-Tools/kitsunekko-tools/blob/3a07961f58e083fcc68b8e2038642a80371bb794/kitsunekko_tools/entry.py#L25-L26)
from `.kitsuinfo.json`. The flags agreed across all 345 shared entry IDs.

| Local corpus | Anime entries joined | One-episode OVAs with `movie=False` | Of those, with subtitles |
|---|---:|---:|---:|
| Jimaku manifest | 163 / 165 | 7 / 7 | 6 |
| Kitsunekko mirror | 4,655 / 4,731 | 183 / 183 | 147 |

All seven Jimaku OVAs also appear in the mirror. Of its 183 OVAs, 90 had
one subtitle, 57 had several and 36 had none. I changed the extensions of
the 246 subtitle filenames to `.mkv` to exercise the video check. Forcing
`type="episode"` newly rejected 132 names across 91 entries, including both
`ARIA The OVA～ARIETTA～` files. The other 101 still yielded a number and
13 already failed. These are filename simulations. Across all 6,506
non-movie Jimaku subtitle names the forced type gained zero remote ranges
and caused 34 new failures in the same video simulation.

### Search

- [x] Move the two title lookups from `search.py` into
  `parse_titles(filename)` in `parser.py`. Always try GuessIt's title first
  and Anitopy's title second. Keep the anime flag on `find_entries` to
  filter the Jimaku catalog. Episode parsing still prefers Anitopy.
  Return a fresh list because `find_entries` consumes it.

```python
def parse_titles(filename: str) -> list[str]:
    name = normalize(filename)
    titles = (_guessit(name, False).get("title"), _anitopy(name).get("anime_title"))
    return list(dict.fromkeys(t for t in titles if isinstance(t, str) and t.strip()))
```

- [x] Keep the existing sort, picker keys, error reporting, entry loop,
  command generation and download handoff. These excerpts show the calls
  that read filenames.

```python
# Before entry selection
videos.sort(
    key=lambda path: ((ep := parse_episode(path.name)) is None, ep or 0, path.name)
)
queries = parse_titles(videos[0].name)
entries = find_entries(client, queries, anime=anime)

# After selection
listing = Listing.fetch(client, entry)
releases = choose_releases(listing, videos, prefer_format)
```

Inside `choose_releases`, use the current listing for every iteration.

```python
releases = []
for video in videos:
    episode = video_episode(video.name, movie=listing.movie)
    files = listing.for_episode(episode)
    if releases and filter_release(files, releases, prefer_format, movie=listing.movie):
        continue
    candidates = filter_release(files, [], prefer_format, movie=listing.movie)
    if not candidates:
        continue
    key, selected = choose(
        "Subtitle release",
        [file.name for file in candidates],
        multi=True,
        keys=keys,
    )
    # Keep the existing Esc and Ctrl-X handling here.
    for index in selected:
        pattern = release_pattern(candidates[index].name, movie=listing.movie)
        if pattern not in releases:
            releases.append(pattern)
```

### Why use a fixed title order

**Checked locally.** I replayed [Jimaku's search](https://github.com/Rapptz/jimaku/blob/76cebf216e5f939398584881866a8f0099ae4f97/src/routes/api/entries.rs#L189-L264)
with its [pinned matcher](https://github.com/Rapptz/jimaku/blob/76cebf216e5f939398584881866a8f0099ae4f97/Cargo.lock#L3004-L3007)
against all 12,607 local Kitsunekko entries with metadata. I used the
anime filter and the best score across the three names, with a minimum
score of 100. The CLI tries the alternate title only after an empty result.
An unrelated result can therefore prevent a useful fallback.

I simulated one search per nonempty entry by changing subtitle extensions
to `.mkv`, sorting as the CLI does and using the first video. Five of
11,702 directories hit Anitopy errors during sorting and were excluded.
A hit means the source entry ID appeared in the results.

| Order | First query hits | Second queries | Hits after fallback | Highest score (including ties) |
|---|---:|---:|---:|---:|
| Current genre order | 8,456 | 1,913 | 9,039 | 8,836 |
| GuessIt first | 8,928 | 1,401 | 9,039 | 8,825 |
| Anitopy first | 6,346 | 4,029 | 9,025 | 8,825 |

Only anime changes with GuessIt first. Among 4,117 anime searches, first
query hits rose from 2,722 to 3,194. Seven entries became reachable and
seven were lost. Six losses came from GuessIt returning `jap` for names
ending in `.jap.mkv`. Stripping common subtitle tags from the same selected
names gave eight gains and one loss. The remaining loss was `mono`, where
GuessIt queried `01` and received unrelated results.

Broader titles can make the picker harder to use. For
`Lupin_III_Part_III_001-002.mkv`, Anitopy's `Lupin III Part III` returned
one entry. GuessIt's `Lupin III` returned 45, with 39 scoring above the
source. Keep the alternate title. Across both categories it recovered
156 entries that GuessIt alone missed, including 45 with no usable
GuessIt title.

As a cross-check, treating each distinct simulated filename per entry as
a separate search saved 9,279 second queries and gained 96 hits overall
across 195,137 names. The overlapping Jimaku sample of 323 directories
gave 251 hits under both orders and 28 fewer second queries with GuessIt
first. These are subtitle-derived filenames and local catalog snapshots.

### Download and shared release filtering

- [x] Add a required keyword-only `movie: bool` to `filter_release`, `match`,
  `release_pattern` and `parse_release`. Pass the flag through every call,
  including the empty-pattern check for a missing download. Keep the
  existing extension filtering, sort order and release priority.
- [x] In `filter_release`, call `match(pattern, file.name, movie=movie)`.
  For `re:` patterns, match the original filename directly. For a named
  pattern, compare it case-insensitively with
  `parse_release(filename, movie=movie)`. With no patterns, return the
  sorted files without looking up any releases.

```python
listing = Listing.fetch(client, entry)
for video in videos:
    episode = video_episode(video.name, movie=listing.movie)
    files = listing.for_episode(episode)
    matches = filter_release(files, release, prefer_format, movie=listing.movie)
    if not matches:
        unmatched = release and filter_release(files, [], movie=listing.movie)
        # Keep the existing missing-subtitle report.
        continue
    to_download = matches if download_all else matches[:1]
    for file in to_download:
        filename = file.name
        if rename:
            provider = parse_release(file.name, movie=listing.movie)
            filename = output_name(video, file.name, provider)
        # Existing skip checks, transfer from file.url, reporting and sync.
```

Moving the output-name lookup into the rename branch lets regex-only and
unfiltered downloads with `--no-rename` skip release parsing. Keep the
per-video `ValueError` handling in both commands.

### Why cache here

Checked with 12 videos, three remote groups per episode, two selected groups
and `search --download --rename`. The picker, API and transfers were stubbed.
All versions selected 12 downloads.

| Approach | Anitopy calls | GuessIt calls |
|---|---:|---:|
| Working tree | 109 | 153 |
| Cache only `parse_release` | 109 | 37 |
| Cache `_anitopy` and `_guessit` | 48 | 37 |

The object-based prototype constructed 109 filename objects for 48 distinct
names in that run. It made the same 48 Anitopy calls and 37 GuessIt calls
as the separate functions. Keeping the existing file records avoids carrying
a second representation through the picker and download.

Caching Anitopy saves repeated work during sorting, title lookup, episode
matching and the second listing. Caching GuessIt lets the type check reuse
the result of a failed episode lookup. GuessIt's own [configuration
cache](https://github.com/guessit-io/guessit/blob/develop/guessit/api.py)
still runs the matcher for each filename call.

With NFKC on every call, the largest listing needed 58 GuessIt calls to
read 475 ranges, 66 total after reading releases for episode 1, and 475
total after reading every release. This removes the need for separate raw
and normalized GuessIt results. No additional release cache is needed.

### Local episodes and remote ranges

- [x] Keep `parse_episode(filename)` as the single-number decision for
  sorting and local videos. First read `_anitopy(name).get("episode_number")`
  on the normalized name. Prefer a single decimal string. Otherwise accept
  only an integer from `_guessit(name, False).get("episode")`. Never take
  the first element of a GuessIt list.
- [x] In `video_episode(filename, *, movie)`, return `None` immediately for
  movies. Otherwise call `parse_episode`. If the number is missing, use the
  cached GuessIt result for the type check. Raise `ValueError(filename)`
  with the original name only when the type is `episode`. Keep numberless
  specials eligible for all files.
- [x] In `parse_episode_range(filename)`, read the same cached Anitopy
  token. For an absent token or a single decimal, delegate to
  `parse_episode(filename)` and turn an integer `n` into `(n, n)`.
  Preserve the existing handling of explicit lists and nondecimal tokens.
  A subtitle covering 1–2 still serves both videos. A video spanning 1–2
  still has no single episode. Apply relation rules in `_readings` only
  after reading the remote range.

The distinction matters. `Show - 03.5.srt` currently gives 3 locally and no
remote range. Yet nine `Bloody Heart` files have tokens
like `1.ja` for which GuessIt recovers the local number. Sharing the library
results leaves these policy decisions independent. Track changes to specials,
fractions and malformed names separately in [known issues 1 and 2](../../known-issues.md).

## 2. Apply one GuessIt configuration

- [x] Use the static options from the GuessIt audit plus the tested Japanese
  episode word. Use the same configuration for title, type, episode and
  release. Keep release group first, then streaming service.

```python
GUESSIT_OPTIONS = {
    "no_user_config": True,
    "name_only": True,
    "episode_prefer_number": True,
    "date_year_first": True,
    "excludes": ["country"],
    "advanced_config": {
        "other": {"other": {"Subtitle Flag": ["sdh", "cc", "forced"]}},
        "episodes": {"episode_words": ["エピソード"]},
    },
}
```

The first two settings isolate the CLI from local GuessIt defaults and keep
NFKC-generated slashes inside names. Prefer absolute numbers for `Show.213`,
year-first dates for `24.01.03`, and keep country-like title tokens such as
`US` in `Show US - 02`. The date and country settings had no measured benefit
to the CLI fields on the Jimaku sample. The flag list keeps tags such as
`[sdh]` out of release selection. Leave `hi` out so GuessIt keeps titles like
`Ano Hi Mita Hana no Namae` intact. The episode word covers `極工夫道.S01.エピソード1`.

**Checked on 6,735 Jimaku names.** The 6,506 series files yielded 6,418
remote ranges, up from 6,408. All ten gains came from one show. The 87
multi-episode ranges stayed unchanged. Compared with the working tree,
322 release values changed.

| Change | Files | Observed release values |
|---|---:|---|
| Subtitle flags | 316 | 305 `sdh` to `Amazon`, nine to `NanakoRaws`, one `SDH` to no release, one `SDH +1s` to the questionable `1s` |
| NFKC for releases | 3 | Two `字` to `のれん` and one absent to `映画` from `HERO（映画）` |
| Movie hint | 3 | Three `Conan06` to `Chap` on Doraemon movies |

The last six changes are misidentified labels. Keep the requested
normalization and hint consistent across fields and record these as
GuessIt cases. No filename-specific overrides.

- [x] Test saved commands and sidecar paths. Old `--release sdh` selections
  will change. `WEBRip.Amazon` and `AMZN.WEB-DL` can produce `Amazon` and
  `Amazon Prime` respectively. Keep the exact parsed identity for matching.
  Leave service aliases and output-label migration to
  [issue 4](../../known-issues.md#4-different-releases-can-collapse-into-one-output).

**Leave out of the shared defaults.** The more elaborate suffix and conflict
rules changed language and edition data but gave identical releases, titles
and episode decisions here. Entry aliases via `suggested_expected` recovered
no fallback episodes. Search also has no entry at initial title lookup.
If title hints earn their place later, include them in the cache key.
Test broadcast tags separately.
Removing them left 534 files without a named release, which affects how often
the picker prompts. Adding nine service names produced no additional changes
to the selected release in that trial.

## 3. Build the pattern from the selected remote file

- [x] Keep `search.release_pattern(filename, *, movie)` in charge of the
  `re:` syntax. Call `parse_release(filename, movie=movie)` first. Return
  a usable release immediately, except when it starts with the reserved
  `re:` prefix. For unnamed movies, always escape the entire stem and
  skip episode parsing.
- [x] For a non-movie, call `parse_episode_range(filename)` on the original
  remote name. This shares the single-number decision with `parse_episode`
  and preserves the rules for remote ranges and fractions. Only generalize
  a range whose endpoints agree. A remote 13 matched to video 1 through
  relations must widen the digits of 13. Never use the video's number or
  a renumbered range to find them.
- [x] Locate the episode digits in `Path(filename).stem` on the raw string.
  Use one case-insensitive scan. The capture is the only replaceable part.
  This is the expression tested, including fullwidth Latin letters.

```python
r"(?<![a-zａ-ｚ\d])(?:[sｓ]\d+[eｅ]|[eｅ][pｐ]?)?(\d+)(?:[vｖ]\d+)?(?![a-zａ-ｚ\d])"
```

- [x] Compare the captured decimal runs by integer value, so `001` and `０１`
  both work. Require exactly one equal candidate. Keep the stem exact if
  another candidate touches that run through only spaces or commas. This
  treats `3 001` and `01,02` as ambiguous. The selector still misreads
  `Akumaizer 3 001` as episode 3. The renderer must not turn the title into
  `Akumaizer \d+ 001`.
- [x] Escape the raw prefix and suffix around that span and insert only
  `\d+`. Keep the existing anchors and `\.[^.]+$` extension rule. This
  preserves season, revision, codec, resolution and punctuation, even when
  NFKC changes the length. Remove both direct parser imports from search and
  delete the `advanced=True` check. No additional parser or sibling lookup.

**Checked on the same 2,000 series files** with no release and an integer
from `parse_episode`. Each pattern was tested against the original filename
and every other file in its entry. A useful match here means the pattern
also matched a file with a different parsed episode.

| Method | Wildcard stems | Useful matches | Entries with useful matches |
|---|---:|---:|---:|
| Current agreement check | 557 | 270 | 15 |
| Unique decimal of equal value anywhere | 1,959 | 1,524 | 66 |
| Scan above, equal value only | 1,975 | 1,537 | 66 |
| Scan plus adjacent-number ambiguity rule | 1,930 | 1,537 | 66 |

All 6,735 proposed selections matched their source. No wildcard captured
digits different from the matched sibling's parsed episode. This checks
consistency with the parser. The title-number case shows why that alone
cannot establish accuracy. The last rule leaves 70 exact stems. A further
393 wildcard stems had no other episode match. Varying episode titles,
air dates and other literal differences can still require another prompt.

## 4. Verify and document

- [x] In `tests/test_parser.py`, assert that all library inputs are NFKC,
  including release parsing. Replace the raw-release expectation with a
  test that the original name survives for regex matching and file I/O.
  Exercise the same filename before selection, under a movie and under a
  series, checking effective options and reuse. Cover Anitopy
  winning a disagreement, GuessIt-only episodes, lists, movie bypass and
  raw error names. With `movie=False`, `Show - OVA.mkv` should accept all
  files and `Show.S01.mkv` should still raise a missing-number error.
  Test title order, deduplication and a second title lookup after the
  first result list has been consumed. Move library mocks out of
  `tests/test_search.py` where possible.
- [x] In `tests/test_search.py`, replace the genre-specific first-query
  expectation with the same order for `--anime`, `--no-anime` and `--drama`.
  Verify the API still receives the correct anime flag. Update the
  alternate-title, manual search and API error cases. For
  `Wedding.Impossible.2024.S01E07.1080p.WEB-DL.mkv`, expect
  `Wedding Impossible` then `Wedding Impossible 2024`. Check that an empty
  result triggers the fallback and that a nonempty result opens the picker
  without a second query. Update the title search contract in `CLAUDE.md`.
- [x] Clear both private caches before and after tests that mock a library
  or count its calls. Verify that NFKC-equivalent names share results,
  that changing `movie` separates GuessIt results and that returning to
  the original entry reuses them. A successful Anitopy episode must not
  trigger GuessIt until a caller needs another field.
- [x] In `tests/test_search.py`, move `Show.S01E01v2` to the generalizing
  cases. Require a match for `S01E02v2` in another format and reject
  `S02E01v2` and `S01E01v3`. Cover `＃001`, `第０１話`, `／`, `…`, and
  `Ｓ０１Ｅ０１`. Keep `①`, repeated numbers, ambiguous dates, `264v2` with
  `h.264`, ranges and numbered movies exact. Replay the emitted command.
  The stubbed 12-episode `ごちそうさん` run went from 12 prompts to one.
- [x] Update direct calls and mocks in the parser, search, format preference
  and download options tests for the required `movie` keyword. Exercise
  named filtering, picker selection, unmatched releases and renaming for
  both values. Check that unfiltered and regex-only downloads with
  `--no-rename` skip release parsing.
- [x] Count library calls for two patterns, renaming, a numberless video,
  repeated entry selection and immediate download. Run parser, search,
  download and format tests, then the full suite, Ruff and basedpyright.
  Update the parsing contract in `CLAUDE.md` and close
  [issue 10](../../known-issues.md#10-release_pattern-keeps-exact-stems-for-most-unparseable-release-episodes)
  only after the checks pass.
- [x] Repeat the comparison on `~/Documents/jimaku_subtitles/manifest.json`
  and `~/Documents/kitsunekko-mirror/episode-manifest.jsonl`. In Kitsunekko,
  restrict to non-uncertain TV episodes with one integer label. With the
  proposed options, local single-number agreement rose from 204,372 to
  204,393 of 206,005. Eleven gains came from `青い花` and ten from
  `極工夫道`. One wrong answer became missing. These are model labels and
  the two corpora overlap.

**Separate dependency finding.** All 25 exceptions in that comparison came
from Anitopy 2.1.1's `is_token_isolated` reading a missing next token, as in
`Rozen_Maiden_(2013)_004.srt`. [Upstream checks that case](https://github.com/igorcmoura/anitopy/blob/master/anitopy/parser_helper.py#L95-L104).
The [keyword failure](https://github.com/igorcmoura/anitopy/blob/master/anitopy/parser_number.py#L60-L65)
in issue 9 is distinct. Count exceptions as misses in the comparison. Do
not introduce exception handling or a dependency switch in this refactor.

**Checked design references.** All five inspected paths return structured
results. [Subliminal](https://github.com/Diaoul/subliminal/blob/main/src/subliminal/video.py#L188-L212),
[Bazarr](https://github.com/morpheus65535/bazarr/blob/master/custom_libs/subliminal_patch/core.py#L850-L885)
and [FlexGet](https://github.com/Flexget/Flexget/blob/develop/flexget/components/parsing/parsers/parser_guessit.py#L181-L226)
use GuessIt. [Sonarr](https://github.com/Sonarr/Sonarr/blob/develop/src/NzbDrone.Core/Parser/Parser.cs#L785-L828)
and [Jellyfin](https://github.com/jellyfin/jellyfin/blob/master/Emby.Naming/TV/EpisodePathParser.cs#L51-L110)
try ordered expressions. None of those five entry points uses a process-wide
filename-result cache. Here, callers usually need one field at a time.
The CLI's repeated calls and short lifetime motivate caching the two
library results behind separate functions.
