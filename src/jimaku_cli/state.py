"""The state every command shares through ``ctx.obj``, and the global options."""

import logging
from dataclasses import dataclass
from typing import Annotated

import typer

from .api import JimakuClient
from .output import set_log_level

GLOBAL_PANEL = "Global options"


@dataclass
class State:
    """What every command shares through ``ctx.obj``."""

    client: JimakuClient
    quiet: bool = False
    verbose: bool = False

    def record(self, *, quiet: bool = False, verbose: bool = False) -> None:
        """Fold one occurrence of -q/-v into the state; the two cannot be combined."""
        self.quiet = self.quiet or quiet
        self.verbose = self.verbose or verbose
        if self.quiet and self.verbose:
            raise typer.BadParameter("--quiet/-q cannot be combined with --verbose/-v.")


def _set_quiet(ctx: typer.Context, value: bool) -> bool:
    """Record -q given after the subcommand; the root callback records its own."""
    state = ctx.find_object(State)
    if value and state is not None:
        state.record(quiet=True)
    return value


def _set_verbose(ctx: typer.Context, value: bool) -> bool:
    """Record -v given after the subcommand, and show logs from here on."""
    state = ctx.find_object(State)
    if value and state is not None:
        state.record(verbose=True)
        set_log_level(logging.DEBUG)
    return value


Quiet = Annotated[
    bool,
    typer.Option(
        "--quiet",
        "-q",
        callback=_set_quiet,
        help="Show only downloads and errors; suppress skipped and missing files.",
        rich_help_panel=GLOBAL_PANEL,
    ),
]
Verbose = Annotated[
    bool,
    typer.Option(
        "--verbose",
        "-v",
        callback=_set_verbose,
        help="Show diagnostic logs.",
        rich_help_panel=GLOBAL_PANEL,
    ),
]
