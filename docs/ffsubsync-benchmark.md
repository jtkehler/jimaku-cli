# ffsubsync defaults: benchmark on the local library

* **Author:** Jack Kehler
* **Date:** 2026-12-03
* **Status:** evidence for the brainstorm on reworking the ffsubsync integration. Not a design.
* **Outcome (2026-12-04):** `--sync` now turns on ffsubsync's quality gate with ffsubsync's
  own limits. jimaku-cli chooses no other ffsubsync option. Choosing the reference track was
  looked at and not adopted. Both are recorded in the last two sections before "Where the
  data was".

## What was measured

ffsubsync 0.5.1 (the version in `uv.lock`) was run about 11,800 times: 73 option sets over
48 episodes from 15 series in `/mnt/media/library` (12 anime series, 3 live-action dramas).
Nothing in the library was changed. Audio and subtitle tracks were copied out once and
every run used the copies.

**Inputs.** 49 real Japanese sidecar files (some episodes have two, from different
sources). For episodes that carry an embedded Japanese track, that track was also fed back
in unchanged as a control ("already in sync, must stay in sync"). For the six drama
episodes, which have no sidecar, the embedded track was also fed back with a known shift
and with a known split.

**References.** Three were compared:

| Name here | What it is |
|---|---|
| Today's reference | What ffsubsync picks with no options: the embedded subtitle track whose last cue ends latest, or the audio when the video has no text subtitles. Emulated over the Japanese and English tracks only. |
| Japanese audio | The first audio stream tagged `jpn`. |
| Japanese subs | An embedded track tagged `jpn` that really holds Japanese text. |

**Scoring.** 41 of the 49 real files can be scored:

| How | Files | Meaning |
|---|---|---|
| Exact | 13 | Cue text matches an embedded Japanese track that is timed to the video. Score is the share of cues that start within 0.5 s of that track. Dragon Ball ×10, As the Moon ×3. |
| Sibling proxy | 14 | A second Japanese sidecar exists for the same episode. Score is the share of cue starts within 0.5 s of a cue start in the sibling. |
| English proxy | 14 | Same, against the embedded English dialogue track. |

The proxies move in the right direction when checked on files with exact truth, but they
are coarse: a difference under 3 points is treated as no change. Eight files cannot be
scored this way (Super Cub ×3, Tsuredure Children ×3, Lovely Complex ×2). Their correct
offset was worked out separately (finding 7), and each result for them is counted as
synced correctly, damaged, or left as downloaded.

"Better" and "worse" below always compare an option set with the plain single-offset run
on the same reference. "Much worse" means a drop of 15 points or more.

## Findings

### 1. What jimaku-cli does today

With no options, on the 49 real files:

- **3 files are damaged and reported as `synced`.** Super Cub E01 was scaled by 1.042 and
  shifted +12.3 s, against a "Signs & Songs" track; it was already in sync. Lovely Complex
  E01 and E12 were scaled by 0.96 and shifted −51 s and +54 s, against the audio; the
  correct change is +74.5 s with no scaling (finding 7).
- **5 files are rejected by ffsubsync itself** (negative score): Super Cub E05 and E09 and
  the three Tsuredure Children episodes. jimaku-cli reports these as failed and keeps the
  download, which was already in sync.
- **18 files have a better result available** by 5 points or more. None is reached. Ten
  are Dragon Ball episodes and five are Daily Lives of High School Boys files; both series
  need two offsets per episode (about −1.4 s then +10 s, and −0.5 s then +9.5 s).

### 2. `--split-penalty` alone is not safe

ffsubsync's own default value is 5. With the audio as reference, 5 made 19 of 41 files
worse and 9 much worse. On the control inputs it made 15 of 27 worse.

| Penalty (audio reference, max offset 60) | Better | Worse | Much worse | Splits found |
|---|---|---|---|---|
| 5 | 13 | 19 | 9 | 2 of 21 |
| 7 | 15 | 14 | 5 | 8 of 21 |
| 10 | 16 | 6 | 4 | 11 of 21 |
| 15 | 12 | 4 | 2 | 8 of 21 |
| 20 | 11 | 4 | 2 | 7 of 21 |
| 30 | 8 | 2 | 0 | 3 of 21 |

The failure is always the same: a run of cues is moved to an unrelated place, often close
to ±60 s, which is the edge of the search range. It happens most at the start and end of a
file and with the AT-X captions (`nanakoraws`), which have long cues. ffsubsync reports
success in every such case.

Too high a penalty fails the other way: the short first segment in Daily Lives E04
(37 cues) is lost at 15 and above.

### 3. Capping `--max-offset-seconds` removes the large failures

Lowering the search range from 60 s to 20 s or 30 s removed every "much worse" result at
penalty 15 and 20.

| Options (audio reference) | Better | Worse | Much worse | Splits found |
|---|---|---|---|---|
| penalty 15 | 12 | 4 | 2 | 8 of 21 |
| penalty 15, max offset 30 | 13 | 2 | 0 | 8 of 21 |
| penalty 15, max offset 20 | 13 | 2 | 0 | 8 of 21 |
| penalty 10, max offset 20 | 17 | 2 | 0 | 11 of 21 |
| penalty 10, max offset 30 | 16 | 4 | 3 | 11 of 21 |

The two remaining "worse" files (−12 and −7 points) are AT-X captions where no split is
made but the split search settles on a slightly different single offset than the normal
search does. That cost comes with turning the split search on at all.

The cap also limits the ordinary offset. The largest real offset in this sample is about
10.5 s, so the sample cannot show what a 20 s or 30 s cap costs on a file that needs more.

### 4. The reference matters as much as the penalty

| Reference, with penalty 15 and max offset 20 | Files | Better | Worse | Much worse | Splits found |
|---|---|---|---|---|---|
| Japanese subs | 15 | 10 | 0 | 0 | 10 of 10 |
| Today's reference | 41 | 16 | 1 | 0 | 12 of 18 |
| Japanese audio | 41 | 13 | 2 | 0 | 8 of 21 |

- A Japanese subtitle track was correct at every penalty from 7 to 60, with or without the
  cap. On Dragon Ball it scored 96–99% where the English tracks scored 85–99%.
- An English dialogue track is a steadier reference than the audio.
- A language tag can be wrong. Tsuredure Children's track tagged `jpn` holds English.
- Today's pick can be a track with no dialogue. "Signs & Songs" was picked for Super Cub
  and Tsuredure Children, and every result against it is unusable.

### 5. Framerate correction: needed for one series, harmful for three

ffsubsync changed the framerate scale in 19 single-offset runs.

- **Dennou Coil needs it.** All three episodes are corrected by 1.001. Turning the search
  off (`--no-fix-framerate`) costs them 12–29 points in single-offset mode.
- **Every large scale was wrong.** All 8 results with a scale of 0.96 or 1.03–1.06 were
  unusable (Super Cub ×3, Tsuredure ×3, Lovely Complex ×2).
- **A tight quality gate separates the two.** `--skip-sync-on-low-quality
  --max-framerate-deviation 0.01` rejected exactly those 8 runs and no other. A rejected
  run leaves the subtitle as downloaded, and jimaku-cli would report it as failed.
- **With the split search on, the scale can change again after the gate.** On one control
  (Dragon Ball E100, already in sync) the split search chose a different scale and lost 35
  points. `--no-fix-framerate` prevents that. At penalty 15 with max offset 20 it did not hurt
  Dennou Coil in this sample, because the drift was absorbed as two or three segments.

### 6. Options that made results worse

- `--vad auditok`: 27 of 41 worse with the audio reference.
- `--split-length-penalty` at 0.5 or 1.0: more "much worse" results than the default 0.25
  with the audio and with today's reference. At 0 it was worse with the audio.
- Any split penalty of 7 or lower.

### 7. Super Cub, Tsuredure Children and Lovely Complex

These eight files fail for two different reasons, and neither is fixed by the options in
findings 2 to 6.

**Super Cub and Tsuredure Children: the reference is a track with no dialogue.** Both
carry a "Signs & Songs" track ahead of the full English track. The two tracks end at the
same moment (the ending song), so ffsubsync's rule, "the track whose last cue ends
latest, the first one on a tie", takes the signs track.

| Reference | Super Cub E01, E05, E09 | Tsuredure Children E01, E05, E09 |
|---|---|---|
| Signs & Songs (today's pick) | scale 1.042, 1.063, 1.032; +12.3 s, −0.1 s, +59.0 s | scale 1.043, 1.043, 0.960; +5.5 s, +3.6 s, −46.0 s |
| Full Subtitles | 0.00 s, 0.00 s, −0.01 s; scale 1.000 | +0.09 s, +0.25 s, +0.08 s; scale 1.000 |
| Japanese audio | −0.12 s, −0.24 s, −0.36 s; scale 1.000 | −0.06 s, +0.05 s, 0.00 s; scale 1.000 |

The downloads were in sync already. The right result is to leave them almost untouched.

No ffsubsync option picks a track by what it contains:

- `--reference-stream s:N` names a track, but N differs per release, so something must
  look at the file first.
- `--vad webrtc` forces the audio. ffmpeg then takes the first audio stream, which in
  Super Cub is the English 5.1 dub (−0.02 s, the same result as naming `a:0`). That works
  here, but the audio is the weaker reference overall (finding 4).

Looking at the file first and skipping any track whose title contains "sign" or "song"
gave the right result for all six files and changed no other file in the sample. Across
the whole library (589 videos, 35 series), 6 series have a text track with such a title
and in 3 it is the first text track. Another 26 tracks are titled "Forced", which usually
means signs only; none is in the sample.

The container's "forced" flag is a wider and simpler signal than the title. In this
library all 252 tracks with a signs title carry the flag, all 26 tracks titled "Forced"
carry it, and no other track does (278 flagged tracks, 3,294 unflagged). Skipping
flagged tracks picks the same reference as the title rule for every file in the sample,
and it also covers the "Forced" tracks, which are the first text track in three more
series. ffsubsync does not look at the flag.

Both ffprobe and the `enzyme` library (0.5.2, Matroska only) report the track name and
the forced flag, each in under half a second per file over the network share. ffprobe
also reports a language for tracks that rely on Matroska's default (`enzyme` gives
`None` for every English track here) and the newer "original" and "hearing impaired"
flags, which Dragon Ball sets on its Japanese audio and Japanese subtitle track.
ffsubsync already requires ffprobe.

A signal that does not depend on the title also separates the tracks in this sample:
cues in the signs tracks cover 7–11% of the running time, and cues in the dialogue tracks
cover 26–84%. Super Cub's full track is the 26%.

**Lovely Complex: the offset is outside the search range.** The download needs +74.5 s
with no scaling. Two independent references agree: the Japanese audio gives +74.54 s for
both episodes, and the timings of the English image-based track give +74.62 s. ffsubsync
searches ±60 s by default, cannot reach the answer, and settles on a wrong scale.

| Options (Japanese audio, the reference ffsubsync uses for these files) | E01 | E12 |
|---|---|---|
| none | scale 0.960, −50.9 s | scale 0.960, +54.3 s |
| `--max-offset-seconds 90` or `120` | +74.54 s | +74.54 s |
| `--max-offset-seconds 120 --split-penalty 15` | 428 cues +74.5 s, 74 cues −110 s | +74.54 s |
| `--max-offset-seconds 120 --split-penalty 30` | +74.54 s | +74.54 s |

`--pgs-ref-stream` does not work on these files. It reads cue lengths from the packet
durations, and these packets have none ("Failed to get PGS timings via ffprobe").

**A wide range and the split search do not fit in one run.** Finding 3 needs a 20 s cap
for the split search; Lovely Complex needs more than 74 s.

| One run, today's reference | Better | Worse | Much worse |
|---|---|---|---|
| penalty 15, max offset 20 | 16 | 1 | 0 |
| penalty 15, max offset 120 | 15 | 4 | 3 |
| penalty 30, max offset 120 | 13 | 3 | 2 |

**Two runs do.** The first run finds one offset for the whole file, over a wide range if
needed. The second run starts from that result and looks for splits within 20 s of it.

1. `--skip-sync-on-low-quality --max-framerate-deviation 0.01`
2. Only if run 1 is rejected: the same, plus `--max-offset-seconds 120
   --quality-max-offset-seconds 120`. The gate's own offset limit is 30 s by default and
   would reject the correct 74.5 s.
3. On the output of run 1 or 2: `--split-penalty 15 --max-offset-seconds 20`.

With the signs tracks skipped, run 2 was needed for the two Lovely Complex files and for
no other. Using the wide range for every file gave the same numbers when the reference
was a subtitle track, but with the audio forced as reference it cost one file 40 points,
so the wide range stays a second attempt.

If runs 1 and 2 are both rejected, run 3 must not happen. That is the case for Super Cub
E01 against the signs track: run 3 then applies scale 1.042 and +12.4 s.

## The option set that did best on this sample

Two things together: skip signs-only tracks when choosing the reference, and run
ffsubsync in the two or three runs listed in finding 7.

Against today's behaviour, on the 49 real files:

| | Today | One run: penalty 15, max offset 20, gate | Three runs, signs tracks skipped |
|---|---|---|---|
| Scoreable files that got better (of 41) | — | 16 | 16 |
| Got worse | — | 1 (−4 points, proxy) | 1 (the same file) |
| Got much worse | — | 0 | 0 |
| Split files fixed | 0 of 18 | 12 of 18 | 12 of 18 |
| The eight files of finding 7: synced correctly | 0 | 0 | 8 |
| Damaged and reported `synced` | 3 | 2 | 0 |
| Left as downloaded and reported failed | 5 | 6 | 0 |

Preferring a Japanese subtitle track when the video has one raises "split files fixed" to
15 of 18 and changes nothing else.

Penalty 10 in the last run fixes one more split file (13 of 18, or 16 of 18 with the
Japanese track preferred) and makes one more file worse (−9 points, proxy). Penalty 20
fixes one fewer.

One known loss remains on the controls: Dragon Ball E100, already in sync, loses 35
points against the Japanese audio because the split run picks a different scale. It does
not occur with a subtitle reference, which is what that file gets.

## What this does not establish

- **One library.** The split cases come from two series. Dennou Coil is the only series
  with a framerate difference.
- **The wide second attempt rests on one series.** Lovely Complex is the only case with
  an offset above about 10.5 s. The attempt is only made when the first run is rejected.
  A file that needs more than 60 s and for which ffsubsync finds a believable wrong
  answer under 30 s would pass the first run and stay wrong.
- **The signs rule was tested on two series.** A signs track with another title, or a
  "Forced" track, is not covered.
- **28 of 41 scores are proxies.** They cannot detect an error under roughly half a
  second and they understate how well a correct result scores.
- **Today's reference was emulated** over Japanese and English tracks only. ffsubsync also
  considers tracks in other languages.
- **Not tested:** alass, the silero detector (needs torch), and a whisper reference.
- **Not researched:** whether other tools retry with a wider range.

## What other tools set (checked on 2026-12-03)

| Project | Stars | Split penalty | Framerate search | Other |
|---|---|---|---|---|
| ffsubsync | 7,983 | off by default; docs call 4–20 typical | on | max offset 60 |
| Bazarr | 4,469 | never passed | off by default | quality gate when the search is on; optional original-language audio stream |
| AutoSubSync | 1,278 | off by default; help says 4–20 | on | mirrors ffsubsync's defaults |
| autosubsync-mpv | 194 | never passed | on | `--reference-stream` for mpv's active audio track only |

None of the three wrappers enables the split penalty by default. One of three turns the
framerate search off by default.

## The quality gate that was adopted (2026-12-04)

jimaku-cli passes `--skip-sync-on-low-quality` and no limit. ffsubsync's defaults apply: a result
is rejected when its score is below 0, its offset is over 30 s, or its scale is more than 0.1
from 1. A user's `--ffsubsync-args` come after the flag and win. A rejected sync keeps the
download and is reported as `failed`, the same as a negative score was before.

**The gate on the benchmark's plain runs.** `bench/results.jsonl` has 150 single-offset runs
with no options (all inputs, all references). 8 are the wrong results of finding 5. The other
142 pass every limit.

| The 8 wrong results | Runs | With ffsubsync's limits |
|---|---|---|
| Negative score | 5: Super Cub E05 and E09, Tsuredure Children ×3 | Rejected. jimaku-cli discarded these before the gate too. |
| Positive score, offset over 30 s | 2: Lovely Complex E01 and E12 | Rejected. This is the change. |
| Positive score, offset under 30 s | 1: Super Cub E01 (score 54,697, scale 1.042, +12.33 s) | Accepted. |

On the eight files of finding 7:

| | Before | With the gate |
|---|---|---|
| Damaged and reported `synced` | 3 | 1 (Super Cub E01) |
| Kept as downloaded and reported `failed` | 5 | 7 |

- **A scale limit of 0.01 catches all 8** and none of the 142. The 11 runs among the 142 that
  change the scale use 0.999 or 1.001. jimaku-cli does not set this limit: it is a value jimaku-cli
  would have to choose, and it rejects a real 4% correction. A user sets it per series with
  `--ffsubsync-args '--max-framerate-deviation 0.01'`.
- **A score threshold cannot separate them.** The three wrong results with a positive score
  scored 13,017 to 54,697. The other 142 scored 5,140 to 145,818.
- **ffsubsync returns no score.** `run()` returns `sync_was_successful`, `offset_seconds` and
  `framerate_scale_factor`. The score is only a log line, so jimaku-cli has nothing to check after
  the run.

**What other wrappers do** (read on 2026-12-04):

| Project | Stars | Gate |
|---|---|---|
| Bazarr | 4,470 | On when its framerate correction is on, which is off by default. Passes the three limits from settings; their defaults equal ffsubsync's. |
| SoulSync | 2,434 | Always on. No limit passed. |
| AutoSubSync | 1,278 | Offered, off by default. |
| anki_miner | 128 | Always on. Raises `--quality-max-offset-seconds` to 120. |

3 of 4 turn the gate on. None ships a scale limit other than 0.1, and none runs its own check
after ffsubsync. ffsubsync's documentation recommends the gate for bulk syncing.

**Checked on real files through jimaku-cli's `sync_subtitle`** (copies of the sidecars, library
videos read only):

| File | `--ffsubsync-args` | Result |
|---|---|---|
| Lovely Complex E01 | none | Rejected: `\|offset\| 50.9s > 30.0s`. File unchanged. |
| Lovely Complex E01 | `--max-offset-seconds 90 --quality-max-offset-seconds 90` | +74.540 s, scale 1.000 |
| Dennou Coil E01 | none | −1.370 s, scale 1.001. Accepted. |
| Super Cub E01 | none | +12.330 s, scale 1.042. Accepted: the one that is left. |
| Super Cub E01 | `--reference-stream s:1` | 0.000 s, scale 1.000 |
| Super Cub E01 | `--max-framerate-deviation 0.01` | Rejected: `framerate deviation 0.042 > 0.010`. File unchanged. |

## Reference track selection (looked at on 2026-12-04, not adopted)

jimaku-cli could look at each video with ffprobe and name the reference stream for ffsubsync. It
would fix six of the eight files of finding 7. It was planned and then left out, because none
of six other tools does it (below). `--sync` keeps ffsubsync's own choice, and a user names a
stream per series with `--ffsubsync-args '--reference-stream s:N'`. This section keeps what
was found, for a later attempt.

### The rule that was considered

1. Take the text subtitle tracks that do not have the container's "forced" flag.
2. Use the first Japanese one. With none, the first English one. With none, the first one in
   any language.
3. With no such track, use the first audio stream tagged `jpn`.
4. With neither, name no stream. ffsubsync then chooses as it does today.

A `--reference-stream` from the user wins, and no probe runs. A forced track is never the
reference, so a video with only a signs track uses the Japanese audio. Every benchmark run
against a signs track was wrong, and the Japanese audio was right for all six files
(finding 7).

### The rule on the library inventory

The rule was replayed over the stream inventory of all 589 videos (35 titles).

| The rule picks | Videos |
|---|---|
| A Japanese text track | 259 |
| An English text track | 285 |
| The Japanese audio, because the video has only image subtitles | 29 |
| The Japanese audio, because the video has no subtitles | 16 |

- **39 videos in 6 titles have a forced track as their first text track.** The rule skips it.
- **In 1 video the audio fallback differs from ffmpeg's default.** When Marnie Was There has
  only image subtitles, and ffmpeg's default audio is its English track. The rule names the
  Japanese one.
- No video has only forced text tracks. No video that falls to the audio lacks a `jpn` audio
  stream. No pick is in a language other than Japanese or English.
- **A pick can be right for the wrong reason.** Tsuredure Children's "Full Subtitles" track
  is tagged `jpn` and holds English (finding 4). The rule picks it as Japanese. It is still
  the dialogue track.
- In Badly in Love the picked Japanese track is titled `DUB | STRIPPED_SDH`. What it holds was
  not checked.

Per title:

| Title | Videos | Japanese text | English text | Japanese audio | Note |
|---|---|---|---|---|---|
| 100 Meters (2025) | 1 | 1 | | | First text track is forced |
| As the Moon, So Beautiful | 12 | 12 | | | |
| Badly in Love S01 | 10 | 10 | | | Picked track titled `DUB \| STRIPPED_SDH` |
| Call Me Chihiro (2023) | 1 | 1 | | | First text track is forced |
| Chainsmoker Cat (2026) | 12 | 12 | | | |
| Crying Out Love, in the Center of the World (2004) | 1 | | 1 | | |
| Daily Lives of High School Boys | 12 | | 12 | | |
| DAN DA DAN (2024) | 24 | 12 | 12 | | |
| Dennou Coil | 26 | | 26 | | |
| Dragon Ball | 155 | 153 | 2 | | |
| Even the Student Council Has Its Holes! (2026) | 8 | 3 | 5 | | |
| Exit 8 (2025) | 1 | | | 1 | Image subtitles only |
| Ginga Tokkyuu Milky Subway (movie) | 1 | 1 | | | |
| Good Morning Call (2016) S01 | 17 | 17 | | | |
| K-ON! (2009) | 41 | | 41 | | |
| Look Back (2024) | 1 | 1 | | | First text track is forced |
| Lovely Complex S01 | 29 | | | 29 | 24 with image subtitles only, 5 with none |
| Medalist S01 | 13 | | 13 | | |
| Moteki (2010) | 12 | 12 | | | |
| Moteki (2011) | 1 | | | 1 | Image subtitles only |
| My Little Monster (2012) | 13 | | 13 | | |
| Perfect Days (2023) | 1 | | 1 | | |
| Ponkotsu Fuuki Iin to Skirt-take ga Futekisetsu na JK no Hanashi | 12 | | 12 | | |
| Super Cub (2021) | 12 | | 12 | | First text track is forced, in all 12 |
| Swing Girls (2004) | 1 | | | 1 | Image subtitles only |
| The Girl Who Leapt Through Time (2006) | 1 | | 1 | | |
| Tsuredure Children (2017) | 12 | 12 | | | First text track is forced, in all 12. The pick is tagged `jpn` and holds English |
| Umamusume Pretty Derby (2018) | 39 | | 39 | | |
| Urusei Yatsura (2022) | 46 | | 46 | | |
| Water Boys (2003) | 11 | | | 11 | No subtitles |
| Waterboys (2001) | 1 | | | 1 | Image subtitles only |
| Welcome to the N.H.K. (2006) | 24 | | 24 | | |
| When Marnie Was There (2014) | 1 | | | 1 | Image subtitles only. ffmpeg's default audio is English |
| You and I Are Polar Opposites | 25 | 12 | 13 | | First text track is forced, in 12 |
| Young Ladies Don't Play Fighting Games (2026) | 12 | | 12 | | |
| **Total** | **589** | **259** | **285** | **45** | |

The library's subtitle tracks are `ass` (1,907), `subrip` (1,556) and `hdmv_pgs_subtitle`
(109), so no other text or image codec was exercised.

### Checked on the real Super Cub E01 file

The video has English 5.1 audio (`a:0`), Japanese 2.0 audio (`a:1`), a forced "Signs & Songs"
track (`s:0`) and a "Full Subtitles" track (`s:1`). The download was already in sync. The
rule picks `s:1`.

| `--reference-stream` | Reference | Scale | Offset | Score |
|---|---|---|---|---|
| not given | Signs & Songs, which is ffsubsync's pick | 1.042 | +12.33 s | 54,697 |
| `s:1` | Full Subtitles | 1.000 | 0.000 s | 75,809 |
| `a:1` | Japanese audio | 1.000 | −0.120 s | 60,139 |

One ffprobe call returned the codec, language, title and forced flag of every stream:

```sh
ffprobe -v error -of json -show_entries \
  stream=index,codec_type,codec_name:stream_tags=language,title:stream_disposition=forced VIDEO
```

### How ffsubsync 0.5.1 treats `--reference-stream`

Read in the installed source (`ffsubsync.py`, `speech_transformers.py`).

- `0:` is put in front when the value lacks it. `s:1` and `0:s:1` are the same.
- **`s:N` counts image tracks too.** The value goes to ffmpeg's `-map`, and ffmpeg counts
  every subtitle stream. ffsubsync's own search skips image tracks, but it does not check a
  stream that the user names.
- **A stream that cannot be read as text falls back to the audio, without an error.** This
  covers an image track and a number that does not exist. ffsubsync logs
  `Stream 0:s:N not found` at INFO level and then extracts audio with no `-map`, so ffmpeg
  takes its default audio stream. In Super Cub that is the English dub.
- `a:N` skips the embedded subtitles and maps that audio stream.
- The option holds one value. When it is repeated, the last one wins.
- **`s:N` is ignored with an audio-only detector.** With `--vad webrtc`, or any `--vad` value
  that does not contain `subs`, embedded subtitles are never tried and only an `a:N` value
  is mapped.

### What other tools do (checked on 2026-12-04)

| Project | Stars | How the reference is chosen |
|---|---|---|
| ffsubsync | 7,983 | The text subtitle track whose last cue ends latest, the first on a tie. With none, ffmpeg's default audio. It reads no language tag and no forced flag. |
| Bazarr | 4,470 | It never names a subtitle track itself. A user can name an audio or subtitle track for a manual sync. Two settings name an audio track, both off by default: `force_audio` (`a:0`) and `use_original_language` (the audio track in the title's original language, taken from Sonarr or Radarr). |
| SoulSync | 2,434 | Passes no reference stream. |
| alass | 1,478 | Audio only: the audio stream with the fewest channels, or an index from the user. |
| AutoSubSync | 1,278 | An optional audio track number from the user, passed as `--reference-stream a:N`. Its subtitle extractor records the forced flag; the code that builds the ffsubsync command does not read it. |
| autosubsync-mpv | 194 | The audio track that is active in mpv, or a subtitle track that the user picks from a menu. |

None of the 6 picks a subtitle track by language, and none skips forced tracks. The rule
above rests on this library, not on common practice.

### Notes for a later attempt

- **Set the parsed value, not the argument list.** After `parse_args`, set
  `args.reference_stream` only when it is `None`. A user's option then wins and no probe
  runs for it. The aliases `--refstream`, `--reference-track` and `--reftrack` fill the same
  field.
- **Take the ffprobe path from ffsubsync:**
  `ffsubsync.ffmpeg_utils.ffmpeg_bin_path("ffprobe", False, ffmpeg_resources_path=args.ffmpeg_path)`.
  A `--ffmpeg-path` in `--ffsubsync-args` then applies to the probe too.
- **Count `N` over every subtitle stream**, image tracks included, as ffmpeg does. A wrong
  `N` does not fail. It syncs against the default audio (above).
- **The test stubs return a `Path`.** `StubParser` and `RecordingParser` in
  `tests/test_postprocess.py`, and the parsers in `tests/test_logging.py` and
  `tests/test_sync_progress.py`, return the output path from `parse_args`. They would have to
  return a namespace with `srtout`, `reference_stream` and `ffmpeg_path`.
- **The probe needs a stub in the tests.** Test videos are empty files and CI installs no
  ffmpeg. Every test that reaches `sync_subtitle` would otherwise run ffprobe on an empty
  file.
- **Language tags are not reliable** (Tsuredure Children), and a stream can have no tags.
- The planned size was two functions, about 40 lines, in `postprocess.py`: one that runs
  ffprobe and one pure function from the stream list to `s:N`, `a:N` or `None`.

## Where the data was

Harness, raw results, the stream inventory and the copied tracks were in
`/tmp/claude-1000/s/879257665407/scratchpad` (`tools/`, `bench/results.jsonl`,
`inventory.json`, `bench/`), about 5 GB.
That folder was temporary and no longer exists (checked on 2026-12-18).
