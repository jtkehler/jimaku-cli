import contextlib
import io
import os
import shlex
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AlignmentResult:
    offset_seconds: float | None
    framerate_scale_factor: float | None


class AlignError(Exception):
    """ffsubsync ran to completion but did not produce a synced subtitle."""


def _load_ffsubsync():
    # Imported on first use: ffsubsync is slow to load and only --sync needs it.
    import ffsubsync
    from ffsubsync.ffsubsync import make_parser

    return ffsubsync, make_parser


def temporary_path(subtitle: Path, marker: str) -> Path:
    """Reserve a unique sibling temporary with the subtitle's format suffix."""
    with tempfile.NamedTemporaryFile(
        dir=subtitle.parent,
        prefix=f".{marker}-",
        suffix=subtitle.suffix.casefold(),
        delete=False,
    ) as file:
        return Path(file.name)


def sync_subtitle(
    subtitle: Path,
    video: Path,
    *,
    ffsubsync_args: str = "",
) -> AlignmentResult:
    """Align subtitle timing to video with ffsubsync.

    Replaces original subtitle on successful align. A result that ffsubsync's
    quality gate rejects raises `AlignError` and leaves the subtitle as it was.
    `ffsubsync_args` is a quoted string of extra ffsubsync options, split like a
    shell but never run by one.
    """
    synced = temporary_path(subtitle, "ffsubsync")
    try:
        backend, make_parser = _load_ffsubsync()
        # The gate is ffsubsync's own, at ffsubsync's limits: jimaku passes none,
        # so the user's options set them. The flag itself has no off form.
        args = make_parser().parse_args(
            [
                str(video),
                "-i",
                str(subtitle),
                "-o",
                str(synced),
                "--skip-sync-on-low-quality",
                *shlex.split(ffsubsync_args),
            ]
        )
        # ffsubsync draws its own tqdm bar on stderr; the caller shows a spinner.
        with contextlib.redirect_stderr(io.StringIO()):
            result = backend.run(args)
        # ffsubsync can report success and write nothing, as
        # --suppress-output-if-offset-less-than does.
        if not result.get("sync_was_successful") or synced.stat().st_size == 0:
            raise AlignError(
                f"ffsubsync could not sync {subtitle.name} to {video.name}"
            )
        shutil.copymode(subtitle, synced)
        os.replace(synced, subtitle)
    finally:
        synced.unlink(missing_ok=True)
    return AlignmentResult(
        offset_seconds=result.get("offset_seconds"),
        framerate_scale_factor=result.get("framerate_scale_factor"),
    )
