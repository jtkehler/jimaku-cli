# Refactoring `jimaku search`

Implemented on 2026-12-21. The 2026-12-20 proposal used `bf8c544` as its
baseline. Four changes simplify `jimaku search`.

1. Step back one release prompt with Esc or finish with Ctrl-X, even
   without choosing a release.
2. Search anime and live action together. Interleave title matches, sort
   the full catalog alphabetically and mark movies in the entry picker.
   Drop `--anime`, `--no-anime`, `--drama`, and `JIMAKU_SEARCH_ANIME`
   (breaking after `v0.1.0`).
3. Try the GuessIt title once. Open the full Jimaku catalog in fzf when
   the title is missing, the search finds nothing, or the user presses
   Ctrl-R in the title results. Restore the entry filter on the way back.
4. Show the episode, title and short key hints in fzf. Leave only the
   download command on screen after a successful default search.

## 1. Go back or finish in the release picker

Before this change, Esc returned to entry selection from every release prompt,
so correcting one choice meant starting the entry over.

**Esc reopens the previous release picker.** If the user chose releases at
E01 and E04 and is now looking at E07, pressing Esc repeatedly goes through
E07 → E04 → E01 → entry selection → cancel. Episodes that matched automatically
or had no usable subtitles never appear on the way back.

| Current picker | Esc hint | Result |
| --- | --- | --- |
| Later release | `Esc: back` | Undo the previous prompt's entire selection and reopen it with no marks. |
| First release | `Esc: back` | Return to the same entry results and filter without a new search. |
| Entry | `Esc: cancel` | Cancel without printing a command or starting a download. |

The first release picker may be for E02 if E01 has no subtitles. Esc there
still goes straight to entries. Choosing an entry starts a fresh walk from
the first video with that entry's listing.

### Finish without a release preference

**Ctrl-X finishes with the releases accepted so far.** Both Esc and Ctrl-X
ignore current marks and work even when the local filter has no matches.
Ctrl-C still cancels the whole search.

- **First prompt** (`Ctrl-X: finish (any release)`) finishes immediately with no
  `--release` arguments. This applies to the whole directory, including
  when Esc has taken the user back to the first prompt.
- **Later prompts** (`Ctrl-X: finish (Netflix -> NanakoRaws)`) list the
  accepted releases in priority order and keep only those earlier choices.
  To clear them all, go back to the first prompt with Esc and press Ctrl-X.

For example, choose *Ao Haru Ride* and press Ctrl-X at E01 to get
`jimaku download '/preview/Ao Haru Ride' --id 1337`. Each episode can come
from a different provider. [Download](../src/jimaku_cli/download.py) already
ranks all supported subtitles by preferred format (SRT by default), then
newest modification time, then filename. An older SRT can therefore beat
a newer ASS. Keep `--prefer-format` and `--all` unchanged.

### Changing a choice can change the next prompt

Suppose E01 offers Alpha, Beta and Gamma, E02 offers only Beta, and E07
offers only Delta. The directory contains those three videos.

1. Mark Gamma then Beta at E01. Beta covers E02, so the next prompt is E07.
2. Press Esc at E07. The picker reopens at E01 with Gamma and Beta cleared.
3. Choose Alpha at E01. E02 now needs a prompt. Accept Beta there and Delta
   at E07. The command contains `--release Alpha --release Beta --release Delta`.

### Keep history in `choose_releases()`

In [search.py](../src/jimaku_cli/search.py), replace the forward-only loop
with an indexed `while` loop over the same sorted videos. Keep a local stack
of `(video_index, releases.copy(), errors.copy())` tuples. Each tuple is the
state immediately before applying one accepted prompt. The `errors` list
replaces the `failed` flag; [section 4](#show-errors-only-when-search-fails)
covers its messages.

- **Enter** saves one tuple, then appends unique patterns in mark order as
  today. Skipping a video adds nothing to history.
- **Esc** with history restores
  `next_video, releases, errors = history.pop()` and resumes at that video.
  Check later videos against the revised choices as usual.
- **Esc** with empty history returns `None`. The outer `search()` loop
  calls `choose_entry()` again with the saved results and filter.
- **Ctrl-X** breaks out of the loop. Move the empty-list error into the
  `while` loop's `else` clause so it only fires when the walk ends without
  a usable subtitle. Check `errors` before returning `releases`.
  An explicit `[]` at the first prompt is a successful choice. The command
  builder already omits `--release` for it and `--download` passes `release=[]`.

Save copies, because the walk appends to both lists and would change a saved
reference too. One prompt can add several patterns, and two marked files can
produce the same pattern. Restoring the copy undoes the whole prompt and
preserves all earlier priorities. The `errors` copy keeps episode errors from
before the prompt and drops later ones, so walking forward again does not
report a video twice.

Include both `esc` and `ctrl-x` in `keys` at every release prompt. Format the
`Ctrl-X` hint from `releases` (`any release` when empty, or the escaped
patterns joined by ` -> `), letting fzf truncate long lists. Keep `choose()`'s existing
[fzf `--expect`][fzf] handling. Each picker runs in a fresh process,
and [fzf's `--history`][queries] stores filter queries. The release choices
and the current listing stay in Python. Going back within an entry makes no
API requests and requires no new dependency, option or wrapper.

### Evidence

**Checked in the source of five wizards.** Two keep a stack of visited steps,
the [VS Code multi-step input sample][vscode] and [Qt's QWizard][qt].
[Huh][huh], [`django-formtools`][formtools] and [debconf][debconf] step back
through a fixed order. That fails in `search`, where an accepted release can
make its own episode match automatically. Stepping back with the current
releases could therefore skip the very prompt we want to edit.

**Checked in the source of eight undo implementations.** Five save whole
states: `prompt_toolkit`, `python-chess`, `zundo`, the now archived
`redux-undo` and pip's [`resolvelib`][resolvelib]. Two save lengths,
[MiniSat][minisat] and Rust's `ena`. Textual saves edits. Copying is the
common choice, and both lists here are short.

**Checked in a temporary prototype.** Running bundled fzf 0.67.0 in a
pseudo-terminal with fixture API responses reproduced the three-video example
above, including Esc with an empty filter result. Repeated Esc went from E07
to E02 to E01 to entries, then cancelled with empty stdout. Ctrl-X after
going back to E02 kept only Alpha. A missing first subtitle also led back to
entries from the first prompt. Each run used one entry search and one listing
request. The prototype made no live Jimaku requests.

**Checked in the offline preview.** At 48 columns the first prompt showed
both hints in full. Ctrl-X omitted `--release` for a series and a movie,
with a marked row, with zero local matches and after Esc back to E01.
At E02 it kept the release accepted at E01 and ignored the marked row.

**Checked with fixture downloads in a temporary prototype.** With no release
filter, both `--download` and replaying the command picked Beta's newer SRT
at E01 and Alpha's SRT at E02. A still newer ASS at E01 won with
`--prefer-format ass`. With `--all`, both paths selected all four files.

## 2. Search anime and live action together

Since `503f4ca`, filename title parsing no longer branches on genre. The
old `anime` option in [search.py](../src/jimaku_cli/search.py) mirrored
Jimaku's `GET /api/entries/search` partition and added a live-action hint
only when a search returned nothing. An anime adaptation could hide the
live-action entry and suppress the hint. Ctrl-R kept the same partition
until the user cancelled and restarted with `--drama`.

### Remove the CLI filter and query both partitions

- Remove `--anime`, `--no-anime`, `--drama`, `JIMAKU_SEARCH_ANIME`, and the
  empty-results live-action hint from [search.py](../src/jimaku_cli/search.py).
  This is a breaking CLI change after `v0.1.0`: passing `--anime`,
  `--no-anime`, or `--drama` becomes a usage error (exit 2), and
  `JIMAKU_SEARCH_ANIME` is ignored.
- Keep `JimakuClient.search_entries(..., anime=...)` unchanged in
  [api.py](../src/jimaku_cli/api.py). It stays a direct mirror of Jimaku's
  REST endpoint.
- For both title searches and full catalog loads, call
  `client.search_entries(query=query, anime=True)` followed by
  `client.search_entries(query=query, anime=False)` sequentially. Sequential
  requests reuse `JimakuClient.session`'s keep-alive connection and keep `-v`
  diagnostics deterministic without threading `requests.Session`.
- Keep the existing error contract: a transfer error on either request logs
  via `describe()` and exits 1 immediately. If the first request fails, the
  second is not sent; if the second fails, `search` exits rather than showing
  half the catalog.

A title hit or a missing title costs two searches and one listing. A title
that returns no matches costs two more searches to load the full catalog.
Ctrl-R in the title results makes two search requests to load the catalog.
Once there, filtering and returning from releases make no search requests.
Jimaku allows 25 `/api` requests per 60 seconds.

### Fetch and merge both partitions in `fetch_entries()`

In [search.py](../src/jimaku_cli/search.py), `fetch_entries()` requests both
partitions for one Jimaku query and returns a single list in the order fzf
shows before the user types. It also ends the search on a transfer error or
an empty catalog. `search()` handles the
[fallback after a title miss](#drop-the-anitopy-title-fallback).

- **For an empty query** (`query=""`), sort the combined catalog alphabetically
  by `entry.name`, ignoring case. Python's stable sort keeps anime first
  for equal names and preserves each partition's order among ties.
- **For a title query**, interleave matches, anime first. Jimaku ranks
  matches within each partition without a shared score. Interleaving
  puts the best match from each partition in the first two rows and
  preserves each partition's order even when the lists differ in length.
  The list is empty when neither partition matches.

```python
from itertools import zip_longest


def fetch_entries(client: JimakuClient, query: str) -> list[Entry]:
    """Return title matches, anime first, or the sorted catalog for an empty query."""
    try:
        anime = client.search_entries(query=query, anime=True)
        live_action = client.search_entries(query=query, anime=False)
    except TRANSFER_ERRORS as exc:
        log_error(f"could not search entries: {describe(exc)}")
        raise typer.Exit(1) from exc
    if query:
        return [
            entry
            for pair in zip_longest(anime, live_action)
            for entry in pair
            if entry is not None
        ]
    if not anime and not live_action:
        log_error("no entries found")
        raise typer.Exit(1)
    return sorted(anime + live_action, key=lambda entry: entry.name.casefold())
```

Jimaku tests `anime` for equality, so the responses are disjoint. Keep
same-name entries together in the catalog with their distinct IDs.
Leave fzf's `--sort` enabled for local fuzzy matching. Clearing the local
filter restores the original order without another request.

### Select one entry in `choose_entry()`

Extract `choose_entry()` in [search.py](../src/jimaku_cli/search.py).
It takes the entries, the query that produced them and the saved local
filter. The filter is keyword-only so the two strings cannot be swapped. It
builds the labels, header and footer, sets the entry-specific fzf options
and calls `choose()` once. It needs no client, directory or video files.

- **Enter** maps the single selected index back to the original `Entry`
  and returns `(entry, entry_filter)` with the filter from fzf.
- **Ctrl-R** in title results returns `(None, "")`. The caller loads the
  full catalog.
- **Esc or Ctrl-C** aborts through `choose()`.

Keep `Listing.fetch()` and `choose_releases()` in the `search()` loop after
an entry is selected. A future `jimaku browse` can open the same catalog
with an empty query, then call `client.get_files(entry.id)` and download
the exact files the user marks. Leave that command and any move to a
shared picker module for later.

### Dim the category and ID inline

Show the title at normal intensity. Follow it with the category and numeric
ID in separate parentheses, both dimmed. Mark movies in either category.

**Checked against the local Kitsunekko mirror.** 49 distinct titles appear
under the same `name` in both `drama_tv` and `drama_movie`. For example, the
entry picker would show three versions of *Ao Haru Ride*.

```text
Ao Haru Ride (anime) (1337)
Ao Haru Ride (live action) (4450)
Ao Haru Ride (live action movie) (5728)
```

Use `entry.flags.anime` for the category and append the word `movie` when
`entry.flags.movie` is true, including for anime movies. The search response
already supplies both flags. [`Listing.fetch()`](../src/jimaku_cli/parser.py)
uses the same movie flag to skip episode matching. Leave other entries
unmarked because they can include specials and OVAs.

In `choose_entry()`, escape the entry name with
[`inline()`](../src/jimaku_cli/output.py) before adding the tab and ANSI
codes. Passing the assembled label through `inline()` would turn those
controls into visible text.

```python
category = "anime" if entry.flags.anime else "live action"
movie = " movie" if entry.flags.movie else ""
details = f"({category}{movie}) ({entry.id})"
label = f"{inline(entry.name)}\t\x1b[2m{details}\x1b[0m"
```

Have `choose_releases()` pass plain `inline(file.name)` labels. Both
callers now supply single-line labels. In `choose()`, write one label per
row and pass [`--accept-nth={n}`][accept-nth]. fzf then prints the zero-based
row number of each selection in mark order, so rows need no hidden index and
identical labels stay distinct. This needs fzf 0.60.2 or newer. The entry
picker already needs 0.67.0 for `--freeze-right`.

Only `choose_entry()` requests `--ansi`, `--delimiter=\t`, `--tabstop=1` and
[`--freeze-right=1`][freeze], because only its rows contain a tab.
The one-column tab separates the title from the suffix. When a title
overflows, fzf cuts the tab with it and keeps the suffix visible as space
permits; the trailing space in `--ellipsis='… '` keeps the gap. Let fzf handle
resizing in the same process so the filter and highlighted entry survive.
No terminal-width calculations, padding or resize bindings are needed.

**Checked with bundled fzf 0.67.0.** Filtering the example by `live action`
matched both live-action rows. Typing `movie` matched only ID 5728. The
title, category and ID are all searchable, so a title can also match `movie`.
The inline prototype preserved the selected entry in 11 cases with and
without a filter and in five rapid-resize runs.

**Searchable names.** [Jimaku's title search][jimaku-search] checks `name`,
`english_name` and `japanese_name`. Local filtering covers the displayed
title, category and ID. [fzf applies `--nth` after `--with-nth`][fields],
so adding hidden columns for the alternate names would leave them
unsearchable. Checked with *Sousou no Frieren* in bundled fzf 0.67.0.
Both `Beyond` and `葬送` matched with the alternate names visible and
neither matched with those fields hidden.

## 3. Try the GuessIt title once, then search the full catalog in fzf

### Open the entry picker directly

Remove the `Search title:` prompt and its `redirect_stdout` import from
[search.py](../src/jimaku_cli/search.py). Start with an empty local filter
when opening a new set of results.

| Event | What the entry picker shows |
| --- | --- |
| GuessIt finds a title and either partition returns matches | The interleaved matches for that title. |
| GuessIt returns no usable title | The alphabetical catalog immediately. |
| Both partitions return zero matches for the title | The alphabetical catalog after one empty query per partition. |
| Ctrl-R in the title results, even with zero local matches | The alphabetical catalog with the previous filter cleared. |
| Esc from the first release picker | The same entry list and local filter, with no new request. |

In `choose_entry()`, set the header, key and hint together from the query
that produced the entries. An empty query always means the full catalog, so
no separate flag is needed.

| Results | Header | Extra key |
| --- | --- | --- |
| Title matches | `Results for {query}` | `Ctrl-R: all entries` |
| Full catalog, including after a title miss | `All entries` | None |

The full catalog has no Ctrl-R binding or hint, regardless of how the user
reached it. Leave `keys` empty there and omit `--expect`, because fzf rejects
an empty value. Ctrl-R neither clears the filter nor reloads the catalog.
Leave Ctrl-R unbound in release pickers too.

**Checked in the server source.** Jimaku [treats an empty string as an
omitted query][jimaku-empty]. With `query=""`, [the search endpoint][jimaku-search]
returns every entry in the requested partition. Fetch both partitions as
in section 2. If the full catalog is empty, report `no entries found` and
exit 1. A transfer error still ends the search immediately.

**Checked in a temporary prototype.** With 12,642 local Kitsunekko rows
and bundled fzf, a missing title, a title miss and Ctrl-R with and without
local matches all led to the same alphabetical catalog. Clearing the
filter restored that order. Filtering for the *Ao Haru Ride* movie
selected ID 5728 in each case. Esc from releases reused the list.
Cancellation, an empty catalog and an error loading the second partition
left stdout empty. These checks used fixture responses throughout.

### Restore the entry filter on Esc

Keep the local `entry_filter` in `search()`, separate from the Jimaku title
query. Initialize it to `""` and save the filter returned by `choose_entry()`.
Esc from the first release prompt reopens the same filtered list. Ctrl-R
returns an empty filter for the new catalog. Release prompts always start
with an empty filter.

Give `choose()` a `filter_text` argument that defaults to `""`. For every
picker, pass [`--query=<filter_text>` and `--print-query`][filter] and read
the first output line as the filter, preserving spaces. Only consume a key
line when `--expect` was passed. In the full catalog the row number follows
the filter directly. Return `(key, indices, filter_text)`. `choose_entry()`
passes the saved filter and returns the new one. `choose_releases()` does
neither.

**Checked in the offline preview with bundled fzf 0.67.0.** Filtering the
12,642-entry catalog to the three *Ao Haru Ride* entries, choosing the
anime and pressing Esc brought back the same three matches. Adding
`movie` to the filter narrowed the list to ID 5728. Esc also restored
the filter in title results.
Ctrl-R left the catalog filter intact with and without matches.

### Drop the Anitopy title fallback

In [parser.py](../src/jimaku_cli/parser.py), replace
`parse_titles(filename: str) -> list[str]` with
`parse_title(filename: str) -> str | None`, reading GuessIt alone:

```python
def parse_title(filename: str) -> str | None:
    """Search query parsed by GuessIt, or None when unusable."""
    title = _guessit(normalize(filename), False).get("title")
    return title if isinstance(title, str) and title.strip() else None
```

Keep `_anitopy` for `parse_episode` and `parse_episode_range`. Only title
lookup drops it.

In `search()`, `query` always names the request that produced `entries`.
After a title miss both change together, which also removes Ctrl-R.

```python
query = parse_title(videos[0].name) or ""
entries = fetch_entries(client, query)
if not entries:
    query, entries = "", fetch_entries(client, "")
```

Call `choose_entry()` inside the loop in `search()`. When it returns
`(None, "")` for Ctrl-R, load the catalog with the same assignment and reopen
the picker. When `choose_releases()` returns `None` for Esc, reuse the
entries, query and filter without another request.

**Checked against the local replay.** In the 11,697-directory Kitsunekko
replay recorded in [2026-12-14-filename-parsing.md](2026-12-14-filename-parsing.md#why-use-a-fixed-title-order),
GuessIt matched 8,928 directories on the first query. The Anitopy fallback
recovered 156 more (1.3%, including 45 with no usable GuessIt title) at the
cost of 1,401 extra queries. With the new flow, a miss goes straight to the
full catalog. Ctrl-R also reaches it when an unrelated fuzzy hit keeps the
desired entry out of the initial results.

## 4. Keep search context in fzf

Show the parsed episode number first so it stays visible when fzf truncates
a long Jimaku title. Movies and numberless videos show just the title.

```text
  E01 - Ao Haru Ride
Subtitle release:
  3/3 (0) ──────────────────────────────────
▌ [Amazon] Ao Haru Ride - 01.srt
  [Netflix] Ao Haru Ride - 01.srt
  [AT-X] Ao Haru Ride - 01.ass
────────────────────────────────────────────
  Enter: select / Tab: select multiple
  Esc: back / Ctrl-X: finish (any release)
```

Keep the first footer line on later release prompts and list the accepted
releases inside `Ctrl-X: finish (...)`, e.g.
`Esc: back / Ctrl-X: finish (Netflix -> NanakoRaws)`, escaping each pattern
with `inline()` and letting fzf truncate long lists. In the entry picker,
use `Enter: select / Esc: cancel` above `Ctrl-R: all entries` for title
results, and just `Enter: select / Esc: cancel` in the full catalog.

Pass `entry.name` into `choose_releases()` as `title`. Use the existing
`video_episode()` result for the current video, including after Esc.

```python
header = title if episode is None else f"E{episode:02d} - {title}"
```

In `choose()`, put `inline(header)` above the prompt with
[`--header` and `--header-first`][header]. Move the key hints to
[`--footer`][footer]. Use [`--height=~40%`][height] to keep the footer
close to short lists and `--ellipsis='… '` for overflow. Keep full subtitle
filenames in the selectable rows.

**Enter needs a match.** Pass [`--bind=enter:accept-non-empty`][accept] in
every picker. With plain `accept`, pressing Enter on a filter that matches
nothing makes fzf exit 1, which `choose()` treats as a cancellation. That
would end the search over a typo in the catalog filter, where the removed
`Search title:` prompt asked again. With this binding, fzf ignores Enter
until something matches. Esc, Ctrl-R and Ctrl-X still work with no matches,
and Enter still accepts marked rows that the filter hides.

**No search spinner or progress lines.** Wait silently for search and
listing requests. The entry header shows whether title matches or the full
catalog are on screen. Remove both `typer.echo()` calls that print
`Searching for …` and `Subtitles for …`.

### Show errors only when search fails

On a successful default run, fzf clears the pickers and the generated
command is the only output left on screen. A failed search prints at least
one `error:` line and no command. Cancelling prints only Typer's native
abort message (`Aborted.` with Rich, `Aborted!` in plain text). Write the
command with `print(shlex.join(command), flush=run_download)` so redirected
stdout preserves literal argument data and holds the command before a
`--download` run starts. That run begins with a blank line on stderr, to
separate its output from the command. Leave the rest of `--download` reporting
and the sync spinner unchanged.

A video can fail before the user goes back with Esc and finishes
successfully, so `choose_releases()` cannot print its errors as it finds
them. Collect them in `errors` and print them only when the walk fails.

| Event | Default output | Exit |
| --- | --- | --- |
| No title in the filename, or no matches for it | Nothing. The full catalog opens. | Continues |
| A video has no usable subtitles, but another does | Nothing. `-v` logs `No subtitles for <video>`. | Continues |
| No video has usable subtitles | `error: <entry>: no subtitles available for any video` | 1 |
| A video's episode number is unreadable | `error: <video>: could not determine an episode number`, once per video, when the walk ends | 1 |
| Directory, search, listing or fzf launch failure, or an empty catalog | The existing `error:` line, immediately | 1 |

`download` still reports an episode without subtitles as `missing`, so the
silent case is not lost. Unreadable videos sort after the numbered ones, so
holding their errors until the end rarely delays them past another prompt.

End `choose_releases()` with:

```python
    else:
        if not releases and not errors:
            errors.append(f"{title}: no subtitles available for any video")
    if errors:
        for message in errors:
            log_error(message)
        raise typer.Exit(1)
    return releases
```

Use `logger = logging.getLogger(__name__)` in
[search.py](../src/jimaku_cli/search.py). The existing `-v` handler
already accepts it. Log `Choosing a release for %s` before each release prompt
and `No subtitles for %s` for each skipped video, with the full filename.
Pass the raw name, because the handler's formatter escapes every log line.
Use `log_error()` for every `error:` line.

**Checked in a temporary prototype.** A scratch copy of `search.py` ran in a
pseudo-terminal with bundled fzf 0.67.0 and fixture API responses, and its
final screen was read back through a terminal emulator.

- With no subtitles for E02, only the command remained. `-v` added the
  diagnostic lines above it.
- Pressing Enter on an unmatched filter in both pickers kept them open, and
  the search finished normally after clearing the filter.
- An entry with no usable subtitles, one unreadable video and two unreadable
  videos each exited 1 with one line per problem and no command.
- Ctrl-X before reaching an unreadable video succeeded with no error.

With scripted picker results, Esc past an unreadable video followed by Ctrl-X
also succeeded silently. Walking forward again reported that video once.

**Checked in the offline preview with bundled fzf 0.67.0.** Resizing kept the
filter and selected release. At 48 columns, `E01` stayed visible even when the
title was truncated.

## Implementation checks

- All 474 tests passed on each of Python 3.12, 3.13, 3.14 and 3.15, including
  36 integration tests with bundled fzf 0.67.0. Ruff, formatting
  and `uv lock --check` passed. On Python 3.14, Basedpyright reported zero
  errors and 1,214 warnings, down from 1,255.
- The implemented picker also ran against 12,642 entries from the local
  Kitsunekko mirror. Filtering for *Ao Haru Ride* found all three versions.
  Esc from E01 restored the anime filter. Changing it to `movie` and resizing
  to 40 columns kept ID 5728 visible. Ctrl-X printed a command for that ID
  without `--release`. The API and subtitle listings were fixtures.
- Simplifying `fetch_entries()`, the history stack and `choose()` on
  2026-12-21 left 20,000 random sessions with scripted picker results
  unchanged, apart from the header after a title miss and `-v` lines for
  filenames that contain a newline.

- [x] In [parser.py](../src/jimaku_cli/parser.py) and
  [test_parser.py](../tests/test_parser.py), replace `parse_titles` with
  `parse_title`. Cover usable titles, unusable/blank values, fullwidth
  normalization, `hi` in titles, names Anitopy raises on, and verify
  `parse_title` does not call `_anitopy`.
- [x] In [search.py](../src/jimaku_cli/search.py), use `fetch_entries()`
  to interleave title matches and alphabetize the full catalog. Remove
  `--anime`, `--no-anime`, `--drama` and `JIMAKU_SEARCH_ANIME`. Use
  `parse_title()` for the initial query. Replace manual title input with
  the full catalog flow in `search()`.
- [x] Extract `choose_entry()` in [search.py](../src/jimaku_cli/search.py).
  Give it the dimmed labels, header, footer and saved filter. Bind Ctrl-R
  only in title results. Keep the row numbers, fzf invocation and output
  parsing in `choose()`. Bind Enter to `accept-non-empty` in every picker.
- [x] In `choose_releases()`, escape filenames, use the episode header and
  short footers, implement the history stack and allow Ctrl-X at the first
  prompt. Restore the entry filter on Esc in `search()`. Remove both
  `typer.echo()` status lines, add a module logger and replace `failed` with
  the `errors` list.
- [x] In [test_search.py](../tests/test_search.py), replace the test that
  expects one Esc at a later prompt to switch entries. Cover the three-video
  example, duplicate patterns, earlier priority order, a missing first
  subtitle, restoring `errors`, and switching entries after repeated Esc.
  Check that Ctrl-X at the first prompt skips all remaining prompts.
  Replay the command without `--release` and compare with `--download`
  across providers, formats and timestamps. A listing with no usable
  subtitles must still exit 1 with empty stdout.
- [x] In [test_search.py](../tests/test_search.py), update `SearchClient` to
  return separate anime and live-action entries. Replace the `--anime`,
  `--no-anime`, `--drama`, `JIMAKU_SEARCH_ANIME`, and Anitopy-fallback tests:
  - Reject `--anime`, `--no-anime`, and `--drama` with exit 2; ignore
    `JIMAKU_SEARCH_ANIME`.
  - Test `fetch_entries()` with the same mixed-case, out-of-order titles
    in both modes. Verify `anime=True` then `anime=False`, interleaving
    for a title query and one alphabetical list for an empty query.
    Cover uneven and one-sided results and equal names with distinct IDs.
    A hit in either partition skips the catalog load.
  - For `[HYSUB][Hidan no Aria][01][JP].mkv`, expect only the two empty
    queries. For a title miss, expect two title queries followed by two
    empty queries. Neither path asks for a title or tries an Anitopy title.
    An empty catalog exits 1 without opening fzf or retrying.
  - Test `choose_entry()` directly with fixture entries and no video files.
    Check that Enter returns the original `Entry` and preserves spaces in
    the filter, Ctrl-R returns `(None, "")` and Esc aborts.
  - Check all four labels (`anime`, `anime movie`, `live action`, and
    `live action movie`). Verify that only the `(category) (id)` suffix
    is dimmed and that tabs, newlines and escape characters in titles and
    filenames stay escaped. Choosing either of two same-name live-action
    entries must use the correct ID for the listing and download command.
  - For title and catalog requests, verify a transfer error in either
    partition exits 1 immediately, without another request or picker.
  - Update the direct `choose()` assertion to include the empty filter.
    Have the fzf stub emit the `--print-query` line, any `--expect` line
    and then row numbers. Check the header for a title hit, a missing title,
    a miss and Ctrl-R. Only title results should include `--expect=ctrl-r`.
    Cover `E01 - Ao Haru Ride`, a movie, a numberless video and a title
    containing terminal controls.
  - Check that a successful run writes nothing to stderr, including when some
    videos have no subtitles and after Esc past an unreadable video. With
    `-v`, expect `Choosing a release for` and `No subtitles for` with full
    filenames. Without it, each failure in the section 4 table exits 1 with
    its `error:` line and empty stdout. Expect one line per unreadable video.
- [x] In [test_search_fzf.py](../tests/test_search_fzf.py), update direct
  `choose()` calls to unpack the filter and pass escaped labels. Keep the
  test that two identical escaped labels return distinct indices. Select
  13,000 rows at once so their row numbers overflow a 64 KiB pipe. Drop
  `JIMAKU_SEARCH_ANIME` from fixture cases, update `FixtureAPI.search_entries`
  to partition by `anime`, check filtering by `anime` and `live action`, and
  type `movie` in real fzf to select the film over a same-name drama.
  From title results, test Ctrl-R with and without local matches. Check
  the catalog opens with an empty filter. Read its output from where fzf
  starts, because the old picker can still redraw after the key is sent.
  For every route to the catalog, check alphabetical order initially and
  after clearing a local filter. Verify Ctrl-R has no hint, leaves the
  filter intact and makes no request.
  In both entry views, filter, select an entry and press Esc from releases.
  Check the filter and matches return without a search, then choose a
  different entry. Cover catalog cancellation and Ctrl-R in a release picker.
  With a filter active and the second match highlighted, shrink and widen
  the terminal. Check that a long title leaves the suffix visible, the
  same fzf process keeps the filter, and Enter selects the same entry ID.
  Exercise Ctrl-X at the first and later prompts, including after repeated
  Esc, with marks and with a filter that matches nothing. Press Enter on an
  unmatched filter in the title results, the catalog and a release picker.
  Check the same picker stays open and works after the filter is cleared.
  Verify the header follows the current video, the footers reflect each picker
  state and prior releases, and no search status lines remain after success. Check API
  calls, the final command, empty stdout on cancellation and no download
  on cancellation even with `--download`.
- [x] In [test_sync_progress.py](../tests/test_sync_progress.py), partition
  `FixtureAPI.search_entries` by `anime` so the entry picker still receives
  one row (`1/1`).
- [x] Update [CLAUDE.md](../CLAUDE.md) and [README.md](../README.md):
  document going back with Esc, Ctrl-X to accept any release at the first
  prompt or finish with earlier choices, unified anime/live-action search, dimmed
  inline labels such as `(anime movie) (2132)`, GuessIt-only title lookup,
  interleaved title matches, the alphabetical catalog on a miss or Ctrl-R
  from title results, restoring the entry filter on Esc, and the episode
  and title header. Document full video filenames under `--verbose`, errors
  printed only when search fails, and Enter being ignored without a match.
  In CLAUDE.md, replace the rules that search reports missing subtitles and
  uses `log_error` for recoverable misses. Remove
  manual title prompts, `--anime`/`--no-anime`/`--drama` and
  `JIMAKU_SEARCH_ANIME`.

## Cycle title languages with Ctrl-T (deferred)

Revisit this when the minimum supported `iterfzf` bundles fzf 0.70.0 or
newer. The [locked version](../uv.lock), `iterfzf` 1.9.0.67.0, bundles
fzf 0.67.0, which rejects the [`change-with-nth` action added in 0.70.0][cycle].
Leave Ctrl-T out of this refactor.

In the entry picker, Ctrl-T would cycle the displayed and searchable title
through romaji → Japanese → English → romaji. Use `entry.name` for missing
translations. Keep the current filter and apply it to the new title and
the same dimmed category and ID, without another Jimaku request.

**Checked with system fzf 0.76.0.** The following binding cycled titles in
place using four tab-separated fields in order of `name`, `japanese_name`,
`english_name` and the dimmed suffix.

```sh
--with-nth=1,4
--bind='ctrl-t:change-with-nth(2,4|3,4|1,4)'
```

[cycle]: https://github.com/junegunn/fzf/releases/tag/v0.70.0
[header]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L1022-L1035
[footer]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L1059-L1063
[accept]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L1847
[height]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L374-L395
[jimaku-empty]: https://github.com/Rapptz/jimaku/blob/76cebf216e5f939398584881866a8f0099ae4f97/src/utils.rs#L38-L50
[jimaku-search]: https://github.com/Rapptz/jimaku/blob/76cebf216e5f939398584881866a8f0099ae4f97/src/routes/api/entries.rs#L156-L264
[fields]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L114-L120
[filter]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L1080-L1096
[fzf]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L1098-L1115
[freeze]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L635-L636
[accept-nth]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L138-L153
[queries]: https://github.com/junegunn/fzf/blob/v0.67.0/man/man1/fzf.1#L1242-L1245
[vscode]: https://github.com/microsoft/vscode-extension-samples/blob/main/quickinput-sample/src/multiStepInput.ts#L179-L205
[qt]: https://github.com/qt/qtbase/blob/dev/src/widgets/dialogs/qwizard.cpp#L804-L825
[huh]: https://github.com/charmbracelet/huh/blob/main/form.go#L643-L648
[formtools]: https://github.com/django-commons/django-formtools/blob/master/formtools/wizard/views.py#L561
[debconf]: https://salsa.debian.org/pkg-debconf/debconf/-/blob/master/doc/man/debconf-devel.7#L739-L778
[resolvelib]: https://github.com/sarugaku/resolvelib/blob/main/src/resolvelib/resolvers/resolution.py#L96-L108
[minisat]: https://github.com/niklasso/minisat/blob/master/minisat/core/Solver.cc#L231-L242
