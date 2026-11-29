"""Helpers shared by the test modules."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from jimaku_cli.api import JimakuClient
from jimaku_cli.output import diagnostics, show_diagnostics
from jimaku_cli.state import State


def state(client: object) -> State:
    """Wrap a duck-typed fake the way the root callback wraps the real client."""
    return State(client=cast(JimakuClient, client))


@contextmanager
def logging_session(*, verbose: bool = True) -> Generator[None]:
    """Diagnostics as the root command sets them up, with or without -v."""
    with diagnostics():
        if verbose:
            show_diagnostics()
        yield


def raised(error: Exception, context: Exception) -> Exception:
    """`error` chained as requests chains it: raised in an except block, without `from`."""
    try:
        try:
            raise context
        except type(context):
            raise error
    except type(error) as caught:
        return caught
