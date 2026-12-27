# Known issues

Issue numbers stay stable so older links and references still identify the same findings.

## 1. Local videos can receive the wrong subtitle even when the correct one is available

Location: `parser.py`, `parse_episode` and `parse_episode_range`.

**Local fractional episodes.** With both `Show - E03.srt` and `Show - E03.5.srt`
available, `download --rename` reports two successful downloads and exits 0.

| Local video | Subtitle selected | Correct subtitle |
|---|---|---|
| `Show - E03.mkv` | `Show - E03.srt` | `Show - E03.srt` |
| `Show - E03.5.mkv` | `Show - E03.srt` | `Show - E03.5.srt` |

For the local video, Anitopy reads `03.5`, but `parse_episode` falls back to
GuessIt and returns 3. The same happens with `Show - 03.5.mkv`. On the remote
side, `parse_episode_range` excludes the fractional subtitle from numbered
matches. So the ordinary episode is safe from this mix-up even when the
fractional subtitle is newer.

**Numbered specials can also affect ordinary episodes.** The CLI reads
`Show - SP01` and `Show - NCOP01` as episode 1 in both local videos and
remote subtitles. With no release preference, a newer `Show - SP01.srt`
wins over `Show - 01.srt` for `Show - 01.mkv`. If the ordinary subtitle is
newer, the special gets the ordinary subtitle instead.

Anitopy distinguishes these specials by `anime_type`, but the CLI accepts
the integer episode without checking the type. TV and numbered ONA series
also use that field, so its presence alone does not identify a special.

## 2. Malformed episode identifiers silently take the movie path

Location: `parser.py`, `parse_episode` and `video_episode`.

`Show.S01E-broken.1080p.WEB-DL.mkv` has no parsed episode, while GuessIt returns
`type="movie"`. The video receives the entry's whole listing and can install episode
1's subtitle under the malformed video's name, reporting success.

The regression test for this failed from the review baseline onward. It was removed
from `tests/test_logging.py` when CI was added, so that a red suite would not block
every merge. Restore it together with the fix:

```python
def test_an_unreadable_episode_number_exits_nonzero(library, tmp_path):
    (tmp_path / "Show.S01E-broken.1080p.WEB-DL.mkv").write_bytes(b"")

    result = run(tmp_path, StubClient())

    assert result.exit_code != 0
```

Use one classification result: numbered, intentional numberless, or
malformed/unsupported. `int | None` plus a per-video caught `ValueError` is enough;
a new classification framework is not required. A bounded explicit `SxxE` syntax
guard is a candidate because neither parser exposes general malformed status.
Report multi-episode lists as unsupported rather than selecting one member.

Unresolved policy: bare `86.mkv` could be a title or an episode. Broad English
`Episode broken`, unusual fractions, and further malformed forms need an explicit
support boundary. The research candidate passed 24 filename cases, not every
possible naming convention.

### Numberless videos can also fail in non-movie entries

GuessIt can classify a numberless OVA or special as an episode when its filename
contains a CRC or a full date. In an entry without the movie flag, the CLI then
reports `could not determine an episode number` and exits 1. Examples include
`[Erai-raws] Bright Samurai Soul - ONA […][A147B2FF]` and
`One Piece Episode Of Merry … (2013.08.24)`.

In the 2026-08-21 corpus, 192 non-movie entries held 6,506 subtitles. Using
their names with the extension changed to `.mkv` as stand-ins for local videos,
the current parser rejected 132 names and gave 34 the whole listing. These
counts describe how the CLI handled the names. Some rejections are appropriate,
for example when the filename covers multiple episodes.

### Open questions

- Should a numberless video receive the whole listing only if no remote file
  has a readable episode number? That holds for 17 of the 192 entries. An
  entry can still contain several different films, as entry 50 does.
- A remote film whose name reads as numbered, such as `Kikaider 01`, would make its
  entry count as having episodes. The result is a `failed` row, not a wrong download.
- Reporting an unreadable video as `missing` would stop one extras file from failing
  every cron run. It would also hide a misnamed new episode under `--quiet`.
- subliminal refuses the same case: `Episode.fromguess` raises `GuessingError` when a
  guess typed as an episode has no `episode`.[1] It has no whole-listing path, so this
  is weak evidence for jimaku-cli. One project was checked.

## 3. Download walks videos in lexical order

Location: `download.py`, video discovery.

`search` sorts videos by episode number, numberless files last with filenames breaking
ties, as documented. `download` still walks them in lexical order (`1`, `10`, `2`).

## 4. Different releases can collapse into one output

Location: `parser.py`, `parse_release`; `download.py`, `filter_release`,
`output_name`, and the write loop.

With `--all --rename`, these both have no parsed provider:

```text
Show - 01 (CR 1920x1080 x264 AAC).srt
Show - 01 (Netflix 1920x1080 x264 AAC).srt
```

Both target `Show - 01.ja.srt`. Only the first successful download survives
in a single run, even with `--overwrite`. The CLI reports one download and one
skip, so `--all` leaves the user with only one of the two releases.

Overlapping release patterns can also select the same remote file repeatedly.
After a successful transfer, each duplicate adds a skipped row. If the first
transfer fails, the CLI can attempt the same file again.

### Research direction and decisions

- Deduplicate repeated remote matches while preserving release priority,
  format order, recency and filename order. Keep distinct formats distinct.
- GuessIt now treats `sdh`, `cc` and `forced` as subtitle flags. Of 6,735 local
  filenames, 316 changed labels with this setting. Most gained `Amazon` or
  `NanakoRaws`. One `SDH +1s` became the questionable `1s`. Saved `--release sdh`
  commands can miss, and `--rename` can download again to a new path. `Amazon` and
  `Amazon Prime` remain distinct release names.
- Six more labels changed incorrectly. NFKC made GuessIt read `のれん` twice and
  `映画` once from Japanese parentheticals. The movie hint changed `Conan06` to
  `Chap` on three Doraemon files. The CLI uses the same parser options for choosing,
  matching and naming a release.
- Keep labels safe and language last. A dot-free `rel-` prefix is one option.
- An unknown-provider candidate uses a deterministic digest of the remote stem,
  excluding only parser-recognized `vN` revision spans. This distinguished CR from
  Netflix while keeping tested `01v2` and trailing `v2` revisions on one target.
  It is not perfect semantic same-provider identification: technical tags, CRCs,
  or title changes can produce different identities.
- Reject distinct identities colliding on a generated target; do not assume a
  truncated digest is mathematically collision-free.
- Do not assign suffixes based on list position or only when a collision appears;
  changing listings would change existing output names.

**Migration remains undecided.** Prefixing every provider would invalidate old
skip paths and trigger fresh downloads. Prefer retaining safe existing labels
where possible, or explicitly document a migration. An old bare `.ja.srt` cannot
reliably be assigned to an unknown provider without additional state.

The contract also needs clarification: strict output-path skipping cannot make
*every actual provider change* invisible when provider identity is part of the
output path. Keep this decision explicit rather than silently introducing a
per-directory database or broad subtitle glob.

## 8. Episode renumbering is one-way, and overlapping ranges alias

Location: `parser.py`, `Listing.for_episode` and `_readings`.

Counts and live responses below were taken on 2026-11-11.

Matching follows Jimaku's `?episode=` filter.[2] A remote file answers for the range
in its name and for the range the entry's anime-relations rules move that range to.
The video's number is taken as given and never renumbered. Two consequences follow.

**An absolute-numbered video misses per-season files.** With a rule moving 13–24 to
1–12, a video numbered 1 receives files labelled `01` and `13`. A video numbered 13
receives only files labelled `13`, never `S02E01`.

**A number inside both the source and destination range is ambiguous.** With a rule
moving 13–25 to 1–13, "13" is either the per-season finale or the absolute opener,
and a file labelled `13` answers for both. The server behaves the same way:

| Request | Returned |
|---|---|
| `/api/entries/282/files?episode=13` (SPY×FAMILY Part 2) | 6 files labelled 13, 7 labelled 25 |
| `/api/entries/2997/files?episode=1` (Fate/stay night UBW 2nd Season) | 1 file labelled 1, 4 labelled 13, including `S02E13.エピローグ` |

Release priority, format order, recency, and filename then rank the two episodes' files
together, so the wrong episode can be written and reported as a download.

Scope: 207 anime entries have rules within their own AniList ID. On 188 the ranges
do not overlap and no number is ambiguous. On 19 they do: ten have one ambiguous
number, three have two, two have 9 and 14, and four have open-ended rules
("13 onward → 1 onward") where every number from the source start up is ambiguous.
Those four are airing series.

### Research direction and decisions

Renumbering the video too, so that either of its numbers may fall in either of a
file's ranges, was implemented and withdrawn. It is exact on the 188 entries and
fixes the first consequence there. On the 19 it doubles the aliasing:

- Entry 2997, video 13: `S02E01.決別の刻` ranked ahead of `S02E13.エピローグ`, with
  and without `--release Netflix`.
- Entry 5935 ([Oshi no Ko] 2nd Season), video 12, no release: `S02E01.第12話` ranked
  ahead of `S02E12.第23話`.
- With the finale not yet uploaded, a per-season video 13 received episode 1's
  file instead of nothing.

Two facts decide every ambiguous match: whether the local directory is numbered
absolutely, and whether the remote release is. A per-season directory wants the
current rule. An absolute directory wants the mirror: renumber the video and match
file labels only. Applying both at once is never right.

- A neighbouring video whose number lies only in the source range proves the
  directory absolute. `Listing` would need the directory's numbers.
- The same test within a remote release, grouped by `parse_release`, resolved 102
  of the 173 ambiguous files on the 19 entries, conflicted on 3, and had no evidence
  for 68. Eight of the 19 listings mix absolute and per-season labels.
- Open-ended rules can never prove a directory absolute. "No video numbered below
  the rule's start" is an untested tie-breaker; a per-season directory whose early
  episodes were deleted would be misread.
- An explicit flag emitted by `search` is certain but is a knob.

Unresolved policy: what to assume when neither the directory nor the release gives
evidence. Falling back to the current rule keeps today's behavior.

## 11. Separate release and format lists can override a pick

Location: `search.py`, `choose_releases`; `download.py`, `filter_release`.

`search` records the release and the format of each picked file in two independent
lists. The command therefore accepts every listed release in every listed format, and
can rank another file above the one that was picked. For example:

| Episode | Files | Picked | Downloaded |
|---|---|---|---|
| E01 | `[B].srt` | `[B].srt` | `[B].srt` |
| E02 | `[A].ass`, `[A].srt` | `[A].ass` | `[A].srt` |

The command is `--release B --release A --format srt --format ass`. On E02 only
release `A` matches, and `srt` comes first in the format list.

A later pick can also change an earlier episode, because it makes more files eligible
there:

| Episode | Files | Picked | Downloaded |
|---|---|---|---|
| E01 | `[A].srt` | `[A].srt` | `[A].srt` |
| E02 | `[A].ass`, `[B].srt` | `[B].srt` | `[A].ass` |
| E03 | `[A].ass` | `[A].ass` | `[A].ass` |

Without E03, E02 gets `[B].srt`. The `ass` picked for E03 makes `[A].ass` eligible on
E02 too, where release `A` outranks `B`.

Scope: in the 2026-08-21 local corpus, 193 entries have numbered subtitles and 53 of
those have more than one format. A script replayed the wizard's rules 200 times on
each of the 53, with one pick per prompt. An entry counts if a picked episode
downloaded another format in at least one replay:

| Pick at each prompt | Entries affected |
|---|---|
| `srt` when there is one | 0 of 53 |
| `ass` when there is one | 3 of 53 |
| Any file at random | 20 of 53 |

This is accepted: the flags stay two simple lists. Reordering them by hand fixes both
examples: `--format ass` first in the first, `--release B` first in the second.

## Sources

[1] https://github.com/Diaoul/subliminal/blob/main/src/subliminal/video.py (read on 2026-12-07)
[2] https://github.com/Rapptz/jimaku/blob/59f60ed10c441259cdabe9577819ad2df85c6164/src/routes/api/entries.rs
