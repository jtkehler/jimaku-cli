# Known issues

Numbers stay stable, so that older links still point to the same issue. Closed numbers are not
reused. Corpus counts come from 6,735 Jimaku filenames saved on 2026-08-21.

## 1. Local videos can receive the wrong subtitle even when the correct one is available

Location: `parser.py`, `parse_episode` and `parse_episode_range`.

**Fractional episodes.** `Show - E03.5.mkv` receives `Show - E03.srt`, also when `Show - E03.5.srt`
exists. Anitopy reads `03.5`, then `parse_episode` falls back to GuessIt, which returns 3. Remote
files are safe: `parse_episode_range` keeps a fractional subtitle away from the ordinary episode.

**Numbered specials.** `Show - SP01` and `Show - NCOP01` read as episode 1, both as videos and as
remote files. Without a release preference, the newer of `Show - SP01.srt` and `Show - 01.srt` goes
to both videos.

Anitopy marks these specials with `anime_type`, which jimaku-cli ignores. TV and numbered ONA series
set the field too, so its presence alone does not identify a special.

## 2. Malformed episode identifiers silently take the movie path

Location: `parser.py`, `parse_episode` and `video_episode`.

`Show.S01E-broken.1080p.WEB-DL.mkv` has no episode number, and GuessIt types it as a movie. The
video gets the entry's whole listing, can receive episode 1's subtitle, and reports success. Add
this test to `tests/test_logging.py` together with the fix:

```python
def test_an_unreadable_episode_number_exits_nonzero(library, tmp_path):
    (tmp_path / "Show.S01E-broken.1080p.WEB-DL.mkv").write_bytes(b"")

    result = run(tmp_path, StubClient())

    assert result.exit_code != 0
```

A video needs one of three results: numbered, numberless on purpose, or unreadable. `int | None`
plus the `ValueError` that is caught for each video is enough. Neither parser reports malformed
names, so a narrow check for `SxxE` syntax is a candidate. A list of episodes should count as
unreadable, not as its first member.

### Numberless videos can also fail in non-movie entries

The opposite also happens. GuessIt can type a numberless OVA as an episode when the name has a CRC
or a full date, for example `One Piece Episode Of Merry … (2013.08.24)`. The video then fails with
`could not determine an episode number`. With the 6,506 series subtitles of the corpus as stand-ins
for videos, 132 names were rejected and 34 got the whole listing. Some rejections are right, such as
names that cover several episodes.

### Open questions

- Is a bare `86.mkv` a title or an episode?
- Should a numberless video get the whole listing only if no remote file has an episode number? That
  holds for 17 of 192 series entries. An entry can still hold several films, as entry 50 does.
- Should an unreadable video count as `missing`? One extras file would no longer fail every cron
  run, but `--quiet` would hide a misnamed new episode.

## 3. Download walks videos in lexical order

Location: `download.py`, video discovery.

`search` sorts videos by episode number, with numberless files last. `download` still walks them in
lexical order (`1`, `10`, `2`).

## 4. Different releases can collapse into one output

Location: `parser.py`, `parse_release`; `download.py`, `filter_release`, `output_name` and the write
loop.

With `--all --rename`, these files both have no release label, so both become `Show - 01.ja.srt`:

```text
Show - 01 (CR 1920x1080 x264 AAC).srt
Show - 01 (Netflix 1920x1080 x264 AAC).srt
```

The first download wins and the second is reported as `skipped`, even with `--overwrite`.

Overlapping `--release` patterns can also select one file several times. Each repeat adds a
`skipped` row, or tries again after a failed transfer.

### Directions

- Remove repeated matches, and keep the ranking as it is.
- Name an unlabeled release by a digest of its remote stem without the `vN` revision. In tests this
  separated CR from Netflix and kept `v2` on the same name. A changed tag, CRC or title still
  changes the digest, so report a collision instead of assuming there is none.
- Never number files by their position in the listing, or only when a collision appears. A changed
  listing would then rename existing outputs.
- Keep the label safe and the language last. A `rel-` prefix without a dot is one option.

### Undecided: migration

A changed name makes cron download every episode again. Keep existing safe labels where possible, or
document the migration. Nothing can tell which release an old `.ja.srt` came from. As long as the
label is part of the name, a changed label cannot go unnoticed. Do not solve this with a
per-directory database or a broad glob for existing subtitles.

## 8. Episode renumbering is one-way, and overlapping ranges alias

Location: `parser.py`, `Listing.for_episode` and `_readings`. The counts and the live server
response are from 2026-11-11.

Matching follows Jimaku's `?episode=` filter.[1] A remote file answers for the range in its name and
for the range that the entry's anime-relations rules move it to. The video's number is never moved.

**A video with an absolute number misses per-season files.** With a rule that moves 13–24 to 1–12,
video 1 gets files labeled `01` and `13`. Video 13 gets only files labeled `13`, never `S02E01`.

**A number inside both ranges is ambiguous.** With a rule that moves 13–25 to 1–13, a file labeled
`13` is either the season's last episode or its first, and it answers for both. The server does the
same: `/api/entries/282/files?episode=13` returns 6 files labeled 13 and 7 labeled 25. The ranking
then mixes both episodes, so the wrong one can be downloaded and reported as a success.

207 anime entries have rules within their own AniList ID. On 188 no number is ambiguous. On 19 some
are, and on four airing series with open-ended rules, every number from the start of the rule is.

### Tried and withdrawn: renumber the video too

It is exact on the 188 entries and fixes the missed files there. On the 19 it doubles the ambiguity:
in entry 2997, video 13 got `S02E01.決別の刻` ahead of `S02E13.エピローグ`, and before the finale was
uploaded, video 13 got episode 1's file instead of nothing.

### Directions

Two facts decide every ambiguous match: whether the local directory uses absolute numbers, and
whether the remote release does. A per-season directory needs today's rule. An absolute one needs
the reverse: move the video's number and match file labels only. Never apply both.

- A neighboring video numbered only in the source range proves that the directory is absolute.
  `Listing` would need the directory's numbers.
- The same test on remote releases settled 102 of the 173 ambiguous files, conflicted on 3 and had
  no evidence for 68. Eight of the 19 listings mix both kinds.
- An open-ended rule can never prove a directory absolute.
- A flag that `search` emits would be certain, but it is one more knob.

Undecided: what to assume without evidence. Today's rule is the fallback that changes nothing.

## 11. Separate release and format lists can override a pick

Location: `search.py`, `choose_releases`; `download.py`, `filter_release`.

`search` records the release and the format of each pick in two independent lists. The command
accepts every listed release in every listed format, so another file can outrank the pick:

| Episode | Files | Picked | Downloaded |
|---|---|---|---|
| E01 | `[B].srt` | `[B].srt` | `[B].srt` |
| E02 | `[A].ass`, `[A].srt` | `[A].ass` | `[A].srt` |

The command is `--release B --release A --format srt --format ass`. On E02 only release `A` matches,
and `srt` comes first in the format list.

A later pick can also change an earlier episode. In this example, the `ass` picked for E03 makes
`[A].ass` eligible on E02, where release `A` outranks `B`:

| Episode | Files | Picked | Downloaded |
|---|---|---|---|
| E01 | `[A].srt` | `[A].srt` | `[A].srt` |
| E02 | `[A].ass`, `[B].srt` | `[B].srt` | `[A].ass` |
| E03 | `[A].ass` | `[A].ass` | `[A].ass` |

**Accepted:** the flags stay two simple lists. Reordering them by hand fixes both examples. In 200
replays of each of the 53 corpus entries with several formats, a pick was downloaded in another
format in 0 entries when always picking `srt` if there is one, in 3 when always picking `ass`, and
in 20 when picking at random. The replays did not count a different release in the same format. That
can happen even when always picking `srt`: pick `[A].ass` where it is the only file, then `[B].srt`
where `[A].srt` also exists, and `[A].srt` is downloaded.

## Source

[1] https://github.com/Rapptz/jimaku/blob/59f60ed10c441259cdabe9577819ad2df85c6164/src/routes/api/entries.rs
