"""Download reporting and diagnostic logging, all on stderr."""

import logging
import sys
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import override

import requests
from rich.console import Console
from rich.progress import Progress, RenderableColumn, SpinnerColumn
from rich.text import Text

# Row and summary words, in summary order.
OUTCOMES = ("downloaded", "synced", "skipped", "missing", "failed")
SHOWN_WHEN_QUIET = ("downloaded", "synced", "failed")

LOGGED = ("jimaku_cli", "ffsubsync", "srt")
_handler: logging.Handler | None = None


def inline(value: str) -> str:
    """Keep filenames and messages on one terminal line."""
    escapes = {"\n": r"\n", "\r": r"\r", "\t": r"\t"}
    return "".join(
        escapes.get(char, f"\\x{ord(char):02x}")
        if ord(char) < 32 or ord(char) == 127
        else char
        for char in value
    )


@dataclass
class Report:
    """One download run: a header, a row per operation, and a closing tally."""

    header: str
    quiet: bool = False
    live: bool = False  # neither -q nor -v: a transient line is allowed
    counts: Counter[str] = field(default_factory=Counter)
    started: bool = False

    def start(self) -> None:
        if not self.started:
            self.started = True
            print(inline(self.header), file=sys.stderr)

    def row(self, outcome: str, subject: str, detail: str) -> None:
        self.counts[outcome] += 1
        if self.quiet and outcome not in SHOWN_WHEN_QUIET:
            return
        self.start()
        line = f"  {outcome:<10}  {inline(subject)}  {inline(detail)}"
        print(line.rstrip(), file=sys.stderr)

    def summary(self) -> None:
        if self.started:
            tally = (f"{self.counts[o]} {o}" for o in OUTCOMES if self.counts[o])
            print(file=sys.stderr)
            print(", ".join(tally), file=sys.stderr)

    @contextmanager
    def working(self, verb: str, subject: str) -> Generator[None]:
        """Show a row with a spinner for its detail, on an interactive stderr only."""
        # Bound to the real stream now: sync_subtitle redirects sys.stderr while this
        # is live. FORCE_COLOR must not make a pipe count as a terminal.
        console = Console(file=sys.stderr, force_terminal=sys.stderr.isatty())
        # A Text is never read as markup, and this one is cropped instead of wrapped:
        # a filename wider than the terminal would otherwise squeeze out the spinner.
        label = Text(
            f"  {verb:<10}  {inline(subject)} ", no_wrap=True, overflow="ellipsis"
        )
        with Progress(
            RenderableColumn(label),
            SpinnerColumn(),
            console=console,
            transient=True,
            disable=not (self.live and console.is_interactive),
            # stdout is search's payload channel; leave both streams alone.
            redirect_stdout=False,
            redirect_stderr=False,
        ) as progress:
            _ = progress.add_task("")
            yield

    @property
    def exit_code(self) -> int:
        return int(self.counts["failed"] > 0)


def describe(exc: Exception) -> str:
    """A failure summary that cannot contain a URL or a header value."""
    if isinstance(exc, requests.Timeout):
        return "timed out"
    if isinstance(exc, requests.ConnectionError):
        return "connection failed"
    if isinstance(exc, requests.RequestException):
        return type(exc).__name__
    return str(exc)


def cause_chain(exc: BaseException | None) -> str:
    """The class names behind a failure; requests chains through __context__."""
    names: list[str] = []
    while exc is not None:
        names.append(type(exc).__name__)
        exc = exc.__cause__ or exc.__context__
    return " <- ".join(names)


class _Escaped(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        return "\n".join(inline(line) for line in super().format(record).splitlines())


@contextmanager
def diagnostics() -> Generator[None]:
    """Own the root handler for one command; muted until show_diagnostics()."""
    global _handler
    _handler = logging.StreamHandler()
    _handler.setFormatter(_Escaped("%(levelname)s %(name)s: %(message)s"))
    # A level is not enough: urllib3 logs request URLs at WARNING.
    _handler.addFilter(lambda record: record.name.startswith(LOGGED))
    _handler.setLevel(logging.CRITICAL + 1)
    logging.getLogger().addHandler(_handler)
    try:
        yield
    finally:
        logging.getLogger().removeHandler(_handler)
        for name in LOGGED:
            logging.getLogger(name).setLevel(logging.NOTSET)
        _handler = None


def show_diagnostics() -> None:
    """Unmute the running command's handler; without one there is nothing to show."""
    if _handler is not None:
        _handler.setLevel(logging.NOTSET)
        for name in LOGGED:
            logging.getLogger(name).setLevel(logging.DEBUG)


def log_error(message: str) -> None:
    print(f"error: {inline(message)}", file=sys.stderr)
