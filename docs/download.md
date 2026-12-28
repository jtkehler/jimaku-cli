# `jimaku download`

The contract for matching, naming, writing and syncing subtitles (`parser.py`, `download.py`,
`api.py`, `postprocess.py`), and the reasons that the code does not show.

## Episode matching

- **Never use the server's `?episode=` filter.** It reads raw filenames and misses fullwidth names
  such as `＃01`. `parser.Listing` reads them after NFKC normalization.
- **The entry's type decides whether anything is read for an episode.** In an entry flagged as a
  movie, neither videos nor remote files are read for one. Every video gets the whole listing and is
  reported by filename. A filename cannot settle this: GuessIt types a name with a bracketed group
  and a CRC as an episode, with or without a number.
- **In other entries, a video is classified by its filename alone.** GuessIt also reads directories,
  and a parent such as `Season 1` would turn a movie into an unreadable episode.
- **A numberless video gets the whole listing**, unless GuessIt types it as an episode. Then
  `video_episode` raises `ValueError`, and the video is reported as failed ([known issue
  2](known-issues.md#2-malformed-episode-identifiers-silently-take-the-movie-path)).
- **Remote files without a readable episode reach only numberless videos** and movie entries.

Fractional episodes and numbered specials can still match an ordinary episode ([known issue
1](known-issues.md#1-local-videos-can-receive-the-wrong-subtitle-even-when-the-correct-one-is-available)).

### Parsers

- Anitopy reads episodes first and GuessIt is the fallback. Titles, releases and types come from
  GuessIt.
- Both receive NFKC-normalized text. Display, file operations, errors and regex matching use the
  original names. Cached results are read-only.
- Use `GUESSIT_OPTIONS` everywhere, with `type="movie"` added only for movie entries. Never force
  `type="episode"`: on 183 one-episode OVA entries it rejected 132 more names, and it gave no new
  episode on 6,506 series files.
- What the less obvious options are for: `episode_prefer_number` reads `Show.213` as episode 213,
  `date_year_first` reads `24.01.03` as 3 January 2024, and excluding `country` keeps `US` in the
  title `Show US`. The subtitle flags leave out `hi`, which would break titles such as
  `Ano Hi Mita Hana no Namae`.
- No Anitopy release fixes the `AttributeError` that `_anitopy` catches.

### Renumbering

Jimaku's anime-relations rules connect absolute and per-season numbers. They move a remote file's
range and never the video's number, as the server does. A local `- 01` can match a remote `13`, but
a local `- 13` does not match a remote `S02E01` ([known issue
8](known-issues.md#8-episode-renumbering-is-one-way-and-overlapping-ranges-alias)). Unlike the
server, only rules that stay within the entry's own AniList ID apply.

If Jimaku is unreachable, the cached rules are used. Without a cached copy the listing fails, rather
than matching without the rules.

## Releases and formats

- `--release` and `--format` are strict lists in priority order. A file must match both. A listed
  release that exists only in an unlisted format is missing, and is never downloaded.
- Rank by release priority, then format order, then newest, then filename. Format never outranks
  release. An omitted list accepts anything and adds no priority of its own.
- Both options repeat instead of taking commas, because regexes contain commas.
- `parse_release` uses the release group, then the streaming service. Names match exactly, ignoring
  case, so `Amazon` and `Amazon Prime` are different releases.
- Look up a release only when a plain pattern or the release tag needs it.

## Output names

- With `--rename`, the name is the video's stem, the release, then the language. **The language goes
  last**: media servers read suffixes from right to left and take the first that is a language.
- **A release label must not be a language code or a track flag** (`cr`, `eng`, `hi`, `cc`, `sdh`),
  or players mislabel the track. So never abbreviate a label. `GUESSIT_OPTIONS` keeps `sdh`, `cc`
  and `forced` out of labels, but nothing checks the rest: a `[CR]` group still gives `.cr.ja.srt`.
- Two releases without a parsed label share one name. Read [known issue
  4](known-issues.md#4-different-releases-can-collapse-into-one-output) before you change naming: a
  changed name makes cron download every episode again.
- Without `--rename`, the remote filename is kept, with its extension in lowercase. jimaku-cli
  trusts these names and has no filename checks of its own. **So a name that contains `../` is
  written outside the video directory**, on every platform. This is accepted: Jimaku's source
  sanitizes uploads and imports, though not renames by an editor, and no sampled name had a
  separator. The deployed server was not checked. With `--rename`, only the release label and the
  extension come from the remote name, and `output_name` replaces separators in the label, so the
  file stays in the directory. [Windows](windows.md#accepted-limits) lists more names that fail
  there.

## Writing files

- **An episode is done when its output path exists.** Without `--overwrite`, whether a later file is
  downloaded depends only on the name it would be saved under. These results are accepted:
  - With `--rename`, a changed release label downloads again under a new name, and a `v2` re-release
    with the same label and format is skipped. Without `--rename`, the `v2` has its own name and is
    downloaded too.
  - With `--no-release-tag`, a better release that appears later is skipped if it has the same
    format, and downloaded beside the old file if it has another.
- Temporaries are unique to the call, not to the target, so two runs over one directory cannot mix
  their outputs. Do not build the name from the target's: a long one is truncated to fit the
  filesystem and loses the part that made it unique.
- A failed sync keeps the downloaded subtitle.

## Sync

`--sync` runs ffsubsync on the new subtitle and replaces it in place.

- **jimaku-cli adds one option, `--skip-sync-on-low-quality`, and sets no limit or reference
  track.** [README](../README.md#syncing) lists ffsubsync's limits and the options that move them. A
  rejected sync is an `AlignError`.
- `--ffsubsync-args` is not validated. An option that ffsubsync's argument parser rejects, such as
  an unknown name, ends the batch at the first sync with exit 2. A value that ffsubsync checks
  later, such as `--vad nonsense`, fails each sync on its own, and the run exits 1.
- `--min-score` can only raise the score limit: a negative score fails with or without the gate.
- **A wrong result inside the limits is reported as `synced`.** This happens when a signs-only track
  is the reference. Fix it per series with `--reference-stream s:1` or
  `--max-framerate-deviation 0.01`, not with a new default. The [benchmark](ffsubsync-benchmark.md)
  has the evidence.
- Keep the ffsubsync import inside `_load_ffsubsync`. Importing it configures root logging, which
  must happen only after [the root callback](output.md#logging) has added its handler.

## Requests

`JimakuClient` sets every header on its session, so call sites set none. The `User-Agent`
deliberately names no library, Python version or operating system.
