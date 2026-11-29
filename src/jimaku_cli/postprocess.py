import contextlib
import io
import math
import os
import shlex
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

__all__ = ["AlignmentResult", "sync_subtitle"]


@dataclass(frozen=True)
class AlignmentResult:
    offset_seconds: float | None = None
    framerate_scale_factor: float | None = None


class AlignError(Exception):
    """ffsubsync ran to completion but did not produce a synced subtitle."""


def _load_ffsubsync():
    # Imported on first use: ffsubsync is slow to load and only --sync needs it.
    import ffsubsync
    from ffsubsync.ffsubsync import make_parser

    return ffsubsync, make_parser


def _finite_number(value: object) -> float | None:
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        return float(value)
    return None


def temporary_path(subtitle: Path, marker: str) -> Path:
    """Reserve a unique sibling temporary with the subtitle's format suffix."""
    prefix = f".{marker.strip('.')}-"
    with tempfile.NamedTemporaryFile(
        dir=subtitle.parent,
        prefix=prefix,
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

    Replaces original subtitle on successful align. `ffsubsync_args` is a quoted
    string of extra ffsubsync options, split like a shell but never run by one.
    """
    synced = temporary_path(subtitle, ".ffsubsync")
    try:
        backend, make_parser = _load_ffsubsync()
        args = make_parser().parse_args(
            [str(video), "-i", str(subtitle), "-o", str(synced)]
            + shlex.split(ffsubsync_args)
        )
        # ffsubsync draws its own tqdm bar on stderr; the caller shows a spinner.
        with contextlib.redirect_stderr(io.StringIO()):
            result = backend.run(args)
        if (
            not result.get("sync_was_successful")
            or not synced.exists()
            or synced.stat().st_size == 0
        ):
            raise AlignError(
                f"ffsubsync could not sync {subtitle.name} to {video.name}"
            )
        shutil.copymode(subtitle, synced)
        os.replace(synced, subtitle)
    finally:
        synced.unlink(missing_ok=True)
    return AlignmentResult(
        offset_seconds=_finite_number(result.get("offset_seconds")),
        framerate_scale_factor=_finite_number(result.get("framerate_scale_factor")),
    )
