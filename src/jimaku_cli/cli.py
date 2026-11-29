import os

import typer

from .api import JimakuClient
from .colorscheme import configure_typer
from .download import app as download_app
from .output import diagnostics, log_error, show_diagnostics
from .search import app as search_app
from .state import Quiet, State, Verbose

configure_typer()
app = typer.Typer(
    no_args_is_help=True,
    context_settings={"help_option_names": ["--help", "-h"]},
)


@app.callback()
def main(ctx: typer.Context, quiet: Quiet = False, verbose: Verbose = False) -> None:
    """A CLI for downloading subtitles from jimaku.cc."""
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


app.add_typer(download_app)
app.add_typer(search_app)
