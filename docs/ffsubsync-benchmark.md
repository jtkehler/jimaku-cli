# ffsubsync benchmark

Evidence for the options that `--sync` passes to ffsubsync, measured on 2026-12-03 and 2026-12-04
with ffsubsync 0.5.1. [download.md](download.md#sync) has the resulting contract.

**Outcome.** jimaku-cli turns on ffsubsync's quality gate at ffsubsync's own limits and sets nothing
else. A better combination of options exists for this library, and choosing the reference track
would fix more files. Neither was adopted; both are described below for a later attempt.

## Method

About 11,800 runs: 73 option sets over 48 episodes from 15 series (12 anime, 3 live action). The
inputs were 49 real Japanese sidecar files, plus embedded Japanese tracks fed back as controls that
must stay in sync.

- **References.** "Default" is what ffsubsync picks: the embedded text track whose last cue ends
  latest, or the audio if there is none. It was emulated over the Japanese and English tracks only,
  while ffsubsync considers every language. It was compared with the Japanese audio and with
  embedded Japanese subtitles.
- **Scores.** A score is the share of cues that start within 0.5 s of a trusted track. 13 files have
  an exact truth and 28 a proxy (a sibling sidecar or the English dialogue track). The other 8 were
  checked by hand.
- **Better, worse and much worse** compare with a plain run on the same reference. A change under 3
  points counts as none. Much worse is a drop of 15 points or more.

## Findings

**ffsubsync's defaults damage some files.** Without the quality gate, which jimaku-cli did not use
yet, 3 of the 49 files were made worse and reported as `synced`, and 5 that were already in sync got
a negative score and were rejected. 18 more have a better result available, mostly because the
episode needs two offsets.

**`--split-penalty` finds the two offsets, but it is unsafe without a cap.** Cues jump to the edge
of the ±60 s search range, and ffsubsync reports success. `--max-offset-seconds 20` removes the
large failures. A cap of 30 does so at penalty 15 but not at penalty 10.

| Japanese audio as reference | Better | Worse | Much worse | Splits found |
|---|---|---|---|---|
| penalty 5 (ffsubsync's value) | 13 | 19 | 9 | 2 of 21 |
| penalty 10 | 16 | 6 | 4 | 11 of 21 |
| penalty 15 | 12 | 4 | 2 | 8 of 21 |
| penalty 30 | 8 | 2 | 0 | 3 of 21 |
| penalty 10, max offset 20 | 17 | 2 | 0 | 11 of 21 |
| penalty 10, max offset 30 | 16 | 4 | 3 | 11 of 21 |
| penalty 15, max offset 20 or 30 | 13 | 2 | 0 | 8 of 21 |

**The reference matters as much as the penalty.**

| Reference, with penalty 15 and max offset 20 | Files | Better | Worse | Splits found |
|---|---|---|---|---|
| Embedded Japanese subtitles | 15 | 10 | 0 | 10 of 10 |
| Default | 41 | 16 | 1 | 12 of 18 |
| Japanese audio | 41 | 13 | 2 | 8 of 21 |

**Framerate correction is needed for one series and wrong for three.** Dennou Coil needs a scale of
1.001, and `--no-fix-framerate` costs it 12 to 29 points. All 8 results with a scale of 0.96 or 1.03
to 1.06 were wrong.

**A signs-only track is a bad reference.** Super Cub and Tsuredure Children have a "Signs & Songs"
track that ends with the full track and comes first, so ffsubsync picks it. All six files were wrong
against it, and right against the full track or the Japanese audio.

**Lovely Complex is outside the search range.** It needs +74.5 s, and ffsubsync searches ±60 s. It
settles on a wrong scale instead. `--max-offset-seconds 90` finds the right offset.

**These made results worse:** `--vad auditok`, `--split-length-penalty` at 0.5 or more, and a split
penalty of 7 or less. `--pgs-ref-stream` failed on files whose image subtitles have no packet
durations.

## The quality gate

jimaku-cli passes `--skip-sync-on-low-quality` and no limit. ffsubsync then rejects a score below 0,
an offset over 30 s, or a scale more than 0.1 from 1. The user's `--ffsubsync-args` come later and
win.

Of 150 plain runs, 142 were usable and all of them pass. The 8 wrong results:

| Wrong result | Runs | With the gate |
|---|---|---|
| Negative score | 5 | Rejected, as before the gate |
| Offset over 30 s (Lovely Complex E01, E12) | 2 | Rejected: this is what the gate adds |
| +12.33 s with scale 1.042 (Super Cub E01) | 1 | **Accepted, still wrong** |

- **`--max-framerate-deviation 0.01` would catch all 8** and none of the 142. It is not set, because
  it also rejects a real 4% correction. Users can set it per series.
- **A score threshold cannot work.** Wrong results scored up to 54,697 and good ones as low as
  5,140. ffsubsync also only logs the score; `run()` does not return it.
- **Other wrappers:** 3 of 4 checked turn the gate on (Bazarr with its framerate setting, SoulSync,
  anki_miner), and AutoSubSync offers it. None ships another scale limit. Of ffsubsync and three
  wrappers, none turns on the split penalty by default.

## The best option set found (not adopted)

Skip signs tracks when choosing the reference, then run ffsubsync two or three times:

1. `--skip-sync-on-low-quality --max-framerate-deviation 0.01`
2. Only if run 1 is rejected: add `--max-offset-seconds 120 --quality-max-offset-seconds 120`.
3. On the output of run 1 or 2: `--split-penalty 15 --max-offset-seconds 20`. Skip this run if both
   were rejected.

A wide range and the split search cannot share one run. Of the 41 scored files, 16 got better, 1 got
slightly worse and none much worse. All 8 files checked by hand came out right. One control that was
already in sync lost 35 points against the audio, because the split run chose another scale.

## Choosing the reference track (not adopted)

jimaku-cli could read the streams with `ffprobe` and name one. That fixes six of the eight files
above. It was left out because none of six tools checked (ffsubsync, Bazarr, SoulSync, alass,
AutoSubSync, autosubsync-mpv) picks a subtitle track by language or skips forced tracks. Users can
name a stream with `--reference-stream s:N`.

**The rule:** ignore subtitle tracks with the container's "forced" flag. Take the first Japanese
text track, then the first English one, then any other. With none, take the first `jpn` audio
stream, and with none of those, name nothing.

Replayed over the 589 videos of the library, it picks Japanese text for 259, English text for 285
and the Japanese audio for 45. In 39 videos it skips a forced track that comes first. The forced
flag marked exactly the 278 tracks with a signs or "Forced" title, and no other.

**Notes for an attempt:**

- After `parse_args`, set `args.reference_stream` only if it is `None`. The user's option and its
  aliases then win, and no probe runs.
- Get the `ffprobe` path from `ffsubsync.ffmpeg_utils.ffmpeg_bin_path`, so that `--ffmpeg-path`
  applies to it.
- **Count `N` over all subtitle streams, image tracks included.** A wrong `N`, or an image track,
  falls back to FFmpeg's default audio without an error. In Super Cub that is the English dub.
- `s:N` is ignored when `--vad` names an audio-only detector.
- Language tags can be wrong: a Tsuredure Children track tagged `jpn` holds English.
- CI has no `ffmpeg` and the test videos are empty, so every test that reaches `sync_subtitle` needs
  a stub for the probe.

One call returns everything the rule needs:

```sh
ffprobe -v error -of json -show_entries \
  stream=index,codec_type,codec_name:stream_tags=language,title:stream_disposition=forced VIDEO
```

## Limits of this evidence

- It is one library. The split cases come from two series, the framerate case and the wide offset
  from one each, and the signs tracks from two.
- 28 of the 41 scores are proxies, which miss errors under about half a second.
- alass, the silero detector and a whisper reference were not tested.
- The raw data was temporary and is gone, so new questions need new runs.
