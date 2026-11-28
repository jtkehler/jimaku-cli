"""Helpers shared by the test modules."""

from typing import cast

from jimaku_cli.api import JimakuClient
from jimaku_cli.state import State


def state(client: object) -> State:
    """Wrap a duck-typed fake the way the root callback wraps the real client."""
    return State(client=cast(JimakuClient, client))
