import os
from typing import Annotated

import typer

from . import __version__
from .api import JimakuClient
from .download import app as download_app
from .output import diagnostics, log_error, show_diagnostics
from .search import app as search_app
from .state import Quiet, State, Verbose

app = typer.Typer(
    no_args_is_help=True,
    context_settings={"help_option_names": ["--help", "-h"]},
)


def _print_version(ctx: typer.Context, value: bool) -> None:
    """Print the version and stop; eager, so like --help it needs no API key."""
    if not value or ctx.resilient_parsing:
        return
    print(f"jimaku-cli {__version__}")
    raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    quiet: Quiet = False,
    verbose: Verbose = False,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Print version and exit.",
        ),
    ] = False,
) -> None:
    """Download Japanese subtitles from jimaku.cc."""
    api_key = os.environ.get("JIMAKU_API_KEY")
    if not api_key:
        log_error(
            "No API key found. Please set the JIMAKU_API_KEY environment variable."
        )
        raise typer.Exit(1)
    # The option callbacks ran before this state existed, so the root records its
    # own flags; a -q/-v after the subcommand is folded in by its callback.
    state = State(client=JimakuClient(api_key=api_key))
    state.record(quiet=quiet, verbose=verbose)
    ctx.obj = state
    ctx.with_resource(diagnostics())
    if state.verbose:
        show_diagnostics()


app.add_typer(search_app)
app.add_typer(download_app)


def run() -> None:
    # On Windows, Typer would expand a directory like "Show [1]" to "Show 1".
    app(windows_expand_args=False)
