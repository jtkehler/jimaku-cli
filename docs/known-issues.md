# Deferred review findings

These findings were reproduced during review of `b00da25`. Unless marked resolved they
remain deferred; this document is not a claim that the proposed fixes are implemented.

The subsequent fixes cover unique atomic-download temporaries, lowercase downloaded
subtitle extensions, `--no-all`, and classifying videos by filename alone, so parent
directories such as `Season 1` no longer turn movies into unreadable episodes. The
temporary-file concurrency bug required **overlapping invocations**, not parallel
downloads within one invocation. Unique temporaries do not serialize the complete
download → align pipeline.

## 1. Fractional episodes and numbered specials select ordinary episodes

Location: `parser.py`, `parse_episode`.

Observed matches:

| Local video | Matched episode | Intended behavior |
|---|---:|---|
| `Show - 03.5.mkv` | 3 | Numberless listing |
| `Show - SP01.mkv` | 1 | Numberless listing |
| `Show - NCOP01.mkv` | 1 | Numberless listing |

Anitopy preserves the fractional value or a special type, but that information is
lost when accepting an integer or falling through to GuessIt.

Classify recognized special/movie/opening/ending types and fractional/partial
values **before** integer fallback. Do not reject every `anime_type`: TV and
numbered ONA series also use that field. Keep GuessIt for cases Anitopy cannot
parse, rather than replacing both with a large regex.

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

### The converse: a numberless video typed as an episode

Found on 2026-12-05, not while reviewing `b00da25`. GuessIt types a name that has a
bracketed group and a CRC as an episode, with or without a number. These two movies
have no parsed episode and `type="episode"`, so each got
`failed … could not determine an episode number` and the run exited 1:

```text
[Okay-Subs] The Girl Who Leapt Through Time (2006) (BD 1080p) [97C1E39D].mkv
[Erai-raws] Ginga Tokkyuu Milky Subway - Movie [1080p NF WEBRip HEVC EAC3][MultiSub][8FD0FB43].mkv
```

**Resolved for movie entries.** The entry's type decides: an entry flagged as a movie
has no episodes, so `video_episode` reads none of its videos' filenames and
`Listing.fetch` reads none of its remote files. Both names above download from a movie
entry.

**Still open for other entries.** A numberless `[Group] … [CRC]` video in an entry not
flagged as a movie, such as a fansub-named OVA, still gets the false `failed` row.

Entry data cannot settle that case. The candidate rule is "no remote file of this entry
has a readable episode number, so the entry has no episodes". The corpus (346 entries
fetched on 2026-08-21, 192 of them not flagged as a movie and holding subtitles) has 39
such entries. 21 of the 39 are live-action series whose files are named `＃01`, as in
`水曜日の情事 ＃01.srt`: real episodes that neither parser reads. The rule would hand
every video of those series the whole listing.

#### Measured on the corpus, 2026-12-07

Each subtitle name stood in for a video of the same name, with its extension changed to
`.mkv`. Local video names can differ, so the per-name counts are estimates. The
per-entry counts read remote names only and are exact for the corpus.

**The trigger is a full date as well as a CRC.** Of eight names tested, GuessIt typed a
name as an episode only when it held a full date such as `(2013.08.24)` or a CRC. The
same name with the date cut to a year, or with the CRC removed, typed as a movie.

**What fails in the 192 entries.** 138 of 6,506 names, in 20 entries:

| Names | Kind | Examples |
|---:|---|---|
| 98 | An episode whose number neither parser reads as one integer | `SUPER SHIRO #01-02_2022-02-28`, `GARO - E01-02 [TV]`, `極工夫道.S01.エピソード1` |
| 21 | An episode named by its air date | `Downtown no Gaki no Tsukai ya Arahende!! - 05-24-15 (NTV)`, `警視庁考察一課[終][字]-2022-12-26-JPTVclub` |
| 7 | A film or special that is its entry's only work, in 6 entries | `One Piece Episode Of Merry … (2013.08.24)`, `[Erai-raws] Bright Samurai Soul - ONA […][A147B2FF]` |
| 12 | A film or special inside a series entry | the six Go-Busters films in entry 50, `(2014.06.30)_HERO（映画）` |

The first two rows are the intended error. The last two are the false `failed` row.

**Letting every unreadable video through is not the fix.** With the whole listing, 6 of
the 138 names would have one candidate, 2 would have two to five, and 130 would have six
or more. The video then takes the top-ranked file of another episode or film, and the run
reports `downloaded`.

**The numberless path already does that.** 513 names in the same entries have no parsed
episode and `type="movie"`, so they receive the whole listing today. 493 of them would
have six or more candidates. 479 of the 513 are fullwidth `＃01` names.

**Most of those names are one reader gap.** After Unicode NFKC normalization, which
turns `＃` into `#`, `parse_episode` reads a number from 475 of the 513. Names with no
parsed episode fall from 651 to 176. Entries with no readable remote episode fall from
39 to 18: 14 hold one work, two hold two, and two hold more. Those two are Gokukufudou,
with ten `エピソード1` episodes, and entry 50, with seven film files. The candidate rule
would still hand every video of those two the whole listing.

### Research direction, not decided

- The CLI now NFKC-normalizes all parser inputs. `Listing` reads fullwidth names
  such as `＃01`. Adding `エピソード` to GuessIt's episode words recovered all ten
  Gokukufudou ranges. Release label changes are covered in issue 4.
- **Still open:** let the listing decide in place of GuessIt's `type`: an unreadable video receives
  the whole listing only when no remote file of the entry reads an episode, and fails
  otherwise. This also fails `魔法使いの嫁.S01OVA01` in a series entry, which takes the
  whole listing today: the fault that issue 2 opens with.
- A remote film whose name reads as numbered, such as `Kikaider 01`, would make its
  entry count as having episodes. The result is a `failed` row, not a wrong download.
- Reporting an unreadable video as `missing` would stop one extras file from failing
  every cron run. It would also hide a misnamed new episode under `--quiet`.
- subliminal refuses the same case: `Episode.fromguess` raises `GuessingError` when a
  guess typed as an episode has no `episode`.[4] It has no whole-listing path, so this
  is weak evidence for jimaku. One project was checked.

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

Both target `Show - 01.ja.srt`. Without overwrite, the second is skipped; with
`--overwrite`, the second replaces the first while two downloads are reported.
Overlapping release patterns can also add the same remote file repeatedly.

### Research direction and decisions

- Rank by pattern priority, recency, then filename. The no-pattern path currently
  preserves server order rather than explicitly sorting by recency.
- Deduplicate repeated remote matches and competing output paths **before I/O**;
  highest-ranked wins even with overwrite. Keep distinct formats distinct.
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

## 5. Final output filenames lack defensive containment

Location: `download.py`, output path construction.

Mocked API names `../escaped.srt` and absolute paths caused the real writer to
create files outside the selected directory. `--overwrite` replaced an existing
outside subtitle.

**Severity correction:** this is defensive hardening, not a demonstrated ordinary
Jimaku upload exploit. Public upstream commit
`02f081992540923064bf09c1543bab5ea388da03` sanitizes uploads and derives listing
names from filesystem basenames.[1] The public API schema is less restrictive,
and the CLI still trusts response strings.

Validate final generated or remote names before skip/write: reject separators,
NUL, dot/dotdot, Windows drive/UNC forms, and resolved paths outside the selected
directory. Preserve legitimate Japanese/Unicode names. Reject rather than silently
sanitizing to a basename and creating collisions. Report invalid candidates per
file and continue.

Resolved-path validation alone is not a defense against a local attacker racing
replacement of directory components or symlinks. That threat model is separate
from malformed API data.

## 6. The API key is forwarded to initial off-origin downloads

Location: `api.py`, `JimakuClient.__init__` and `download_file`.

A mocked requests adapter confirmed that an initial off-origin file URL receives
the session's Jimaku `Authorization` header. Cross-host redirects already strip
it; the issue is the initial request.

**Severity correction:** upstream constructs download URLs from its own canonical
domain configuration, not uploader-supplied arbitrary URLs.[2] Canonical aliases
can still differ from the API request origin. This is conditional credential
hardening, not demonstrated upload-based theft. Public source does not establish
the exact deployed server revision.

Upstream's file-download handler does not require the API token.[1] The smallest
compatible fix is to suppress that header on downloads. If authenticated alternate
deployments are supported, scope it to exact scheme/hostname/effective-port
identity. Do not reject legitimate off-origin/CDN downloads or globally disable
`trust_env` and change proxy/CA behavior. Suppressing the Jimaku key does not imply
that requests cannot use `.netrc` or URL credentials.

## 7. Network exception messages can expose sensitive URLs

**Resolved** by the [download output redesign](superpowers/specs/2026-11-28-output-redesign-design.md)
(§4.4). The entry stays so the numbering other documents cite does not move.

A `requests` exception's message can hold the request path and query string, and
`InvalidHeader` quotes a malformed API key. Download and search printed that text at
every verbosity, and verbose tracebacks repeated it. The diagnostic formatter replaced
only the configured API key, and only on log lines.

Neither a `requests` exception's message nor text sent by the server is printed or
logged now. A network failure reads `timed out`, `connection failed` or its exception
class, an HTTP error reads `HTTP <status>`, and verbose logs the class names of the
cause chain in place of a traceback. No sanitizer is involved: exact full-URL
replacement failed a probe where requests printed only `/path?query`, and a broad URL
regex is not a universal sanitizer either.

## 8. Episode renumbering is one-way, and overlapping ranges alias

Location: `parser.py`, `Listing.for_episode` and `_readings`.

Found while reviewing client-side episode matching, not `b00da25`. Counts and live
responses below were taken on 2026-11-11.

Matching follows jimaku's `?episode=` filter.[3] A remote file answers for the range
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

Release priority, format, recency, and filename then rank the two episodes' files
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

## 9. Anitopy raises on a name that ends in an episode or volume keyword

Location: `parser.py`, `parse_episode` and `parse_episode_range`; `search.py`, the
directory sort and the title lookup.

Found on 2026-12-07 with made-up names, not in real data: none of the corpus's 6,735
subtitle names raises.

Anitopy 2.1.1 raises `AttributeError` when the last token before the extension is a
keyword that expects a number after it:

```text
Show Ep.mkv
Show - Episode.mkv
Show Vol.mkv
[Group] Show Ep.mkv
```

The cause is in the dependency. `parser_number.check_extent_keyword` reads
`next_token.category` before it tests whether a next token exists. `Show Ep 01.mkv` and
`Show Episode 1.mkv` parse normally.

Nothing catches it, so the run ends with a traceback:

- `download` and `search` catch only `ValueError` around `video_episode`. One such video
  ends the batch, against "one bad file must not abort the batch".
- `search` sorts the directory with `parse_episode` and reads the first video's titles
  with `parse_titles`, outside any handler.
- `parse_episode_range` raises on the same names with a subtitle extension.
  `Listing.fetch` reads every remote file of an entry not flagged as a movie, and
  `download` catches only transfer errors around it. One such remote file would therefore
  fail every run against its entry. This follows from the code; it was not run end to end.

The Kitsunekko comparison also found a separate Anitopy 2.1.1 failure in
`is_token_isolated` on 25 of 206,005 filenames, including `Rozen_Maiden_(2013)_004.srt`.
It reads the category of a missing next token. Both failures remain open in the CLI.

## 10. `release_pattern` keeps exact stems for most unparseable-release episodes

**Resolved on 2026-12-15.** `search.release_pattern` now uses the selected file's own
`parse_episode_range` and finds the corresponding digits in the original stem. It
keeps movies, ranges and ambiguous numbers literal. This removes the requirement
that two parsers agree on the exact character positions.

Of 2,000 unnamed series files with a parsed episode, 1,930 yielded a wildcard and
1,537 matched a different parsed episode in the same entry, up from 270. All 6,735
patterns matched their source files. A title number can still fool the episode
parser. For example, it reads `Akumaizer 3 001` as episode 3, so the adjacent-number
check leaves this stem exact.

### Original finding

Measured on the corpus (6,735 subtitle files across 346 entries) on 2026-12-07.

When `parse_release` returns `None`, `release_pattern` synthesizes a `re:` pattern from the
raw stem and generalizes its episode digits to `\d+` only when Anitopy finds a single
decimal `episode_number`, that token appears once in the stem under
`(?<!\w)(?:S\d+E)?({episode})(?:v\d+)?(?!\w)`, and GuessIt's `advanced=True` episode span
matches that exact slice. Otherwise it emits an exact-stem regex, which makes `search`
re-prompt on every episode and forces an emitted download command to miss future episodes.

Of 2,175 corpus subtitles with `parse_release == None`, 558 generalize, 166 have no
`parse_episode`, and **1,451** stay exact-stem even though `parse_episode` reads an integer:

| Files | Entries | Reason | Examples |
|---:|---:|---|---|
| 628 | 13 | Three-digit `001`–`099`: GuessIt splits the leading `0` as season `0` and reports the last two digits, disagreeing with Anitopy's 3-digit span | `Ultraman Retsuden 001.srt`, `Battle Fever J 001.srt` |
| 446 | 32 | Fullwidth punctuation/digits: `release_pattern` does not NFKC-normalize (normalizing alone generalizes 297 across 31 entries; the remaining 149 are `ごちそうさん ＃001.srt`, which then hit the 3-digit split) | `水曜日の情事 ＃01.srt`, `HERO１st ＃01.srt`, `ごちそうさん ＃001.srt` |
| 146 | 13 | Anitopy returns `None`; only GuessIt parses the episode (and already has its exact span) | `突然ですが、明日結婚します＃01.srt`, `マリッジトキシン 第01話 毒使いの婚活.TVer.ja.ass`, `スティッチ!#27-2022-02-18-JPTVclub.srt` |
| 108 | 4 | Anitopy finds an episode; GuessIt finds none | `2025-0316-1030_東映チャンネル_科学戦隊ダイナマン #2.ass`, `【連続テレビ小説】あんぱん 第１週（１）…` |
| 73 | 5 | Other Anitopy/GuessIt span disagreements (`(51)` includes parens in GuessIt; Anitopy and GuessIt pick different numbers) | `Akumaizer 3 001.srt`, `…(51)_JPTVclub.srt`, `Bloody Heart_S01E10_Episode 10.ja.srt` |
| 47 | 5 | `E01` / `EP01` prefix rejected by `(?:S\d+E)?` | `Assassination Classroom - E01[JPN, ENG].ass`, `Tokusatsu GaGaGa - EP01.srt` |
| 3 | 2 | Episode digits also appear in the air date (`multiple_candidates`) | `必殺仕事人Ⅴ 激闘編 #02 ◆藤田まこと-2022-02-04-JPTVclub.srt` |

### Constraints on the fix

- **Do not replace span matching with blind `re.sub` over `parse_episode`.** Even with
  lookarounds (`(?<!\d)0*{ep}(?!\d)` → `\d+`), the episode number matches multiple places
  in 41 of the 2,175 corpus files across 22 entries: `S01E01` (season = episode),
  `MPEG2-TS` (codec), `HERO１st ＃01` / `７人の秘書 ＃07` / `HIGH CARD Season2 - 02` (title
  numbers), and air dates (`2022-02-04`), plus `x264` and `1920x1080` in `tests/test_search.py`.
- **Locate digits directly in the raw stem.** Normalized offsets can shift when `…`
  becomes `...`, and taking the stem after normalizing `／` can truncate the prefix.
  Only raw decimal digits can become `\d+`, so `①` stays literal and matches itself.

## Verification context

- Review baseline: 223 passing tests and the malformed-episode failure above.
- HTTP/security/selection reproductions used mocks and temporary directories.
  ffsubsync checks used real code with subtitle references, not video/audio.
- Production fixes have their own committed regression tests; none of the deferred
  research prototypes should be applied wholesale as a finished solution.

## Sources

[1] https://github.com/Rapptz/jimaku/blob/02f081992540923064bf09c1543bab5ea388da03/src/routes/entry.rs
[2] https://github.com/Rapptz/jimaku/blob/02f081992540923064bf09c1543bab5ea388da03/src/routes/api/entries.rs
[3] https://github.com/Rapptz/jimaku/blob/59f60ed10c441259cdabe9577819ad2df85c6164/src/routes/api/entries.rs
[4] https://github.com/Diaoul/subliminal/blob/main/src/subliminal/video.py (read on 2026-12-07)
