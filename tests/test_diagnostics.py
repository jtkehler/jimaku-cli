import logging
import os
import subprocess
import sys

import pytest

from jimaku_cli.output import LOGGED, show_diagnostics

from .helpers import logging_session

SIGNED_URL = "https://jimaku.cc/files/sub.srt?X-Signature=SECRETSIG"


@pytest.mark.parametrize("verbose", [False, True])
def test_only_verbose_shows_logs_and_only_from_the_three_namespaces(capsys, verbose):
    with logging_session(verbose=verbose):
        logging.getLogger("jimaku_cli.api").debug("request %s", "detail")
        logging.getLogger("ffsubsync").info("alignment details")
        logging.getLogger("srt").warning("parse details")
        # urllib3 logs this at WARNING on a response that still succeeds.
        logging.getLogger("urllib3.connectionpool").warning(
            "Failed to parse headers (url=%s)", SIGNED_URL
        )
        logging.getLogger("urllib3").debug("unrelated request")

    assert capsys.readouterr().err.splitlines() == (
        []
        if not verbose
        else [
            "DEBUG jimaku_cli.api: request detail",
            "INFO ffsubsync: alignment details",
            "WARNING srt: parse details",
        ]
    )


def test_verbose_lowers_the_three_namespaces_and_never_root():
    root = logging.getLogger()
    level, handlers = root.level, root.handlers[:]

    with logging_session():
        assert root.level == level
        assert len(root.handlers) == len(handlers) + 1
        assert [logging.getLogger(name).level for name in LOGGED] == [logging.DEBUG] * 3
        # urllib3 at DEBUG logs request paths and queries.
        assert not logging.getLogger("urllib3").isEnabledFor(logging.INFO)


@pytest.mark.parametrize("fails", [False, True])
def test_logging_is_released_after_each_command(capsys, fails):
    root = logging.getLogger()
    before = (root.level, root.handlers[:])
    try:
        with logging_session():
            logging.getLogger("ffsubsync.child").debug("one record")
            if fails:
                raise RuntimeError("fixture failure")
    except RuntimeError:
        assert fails

    assert capsys.readouterr().err.count("one record") == 1
    assert (root.level, root.handlers) == before
    assert [logging.getLogger(name).level for name in LOGGED] == [logging.NOTSET] * 3
    # With no command running there is nothing to unmute.
    show_diagnostics()
    logging.getLogger("jimaku_cli").warning("after the command")
    assert capsys.readouterr().err == ""
    assert [logging.getLogger(name).level for name in LOGGED] == [logging.NOTSET] * 3


def test_log_lines_and_tracebacks_are_escaped(capsys):
    with logging_session():
        # ffsubsync logs paths with %s; a remote filename is untrusted.
        logging.getLogger("ffsubsync").info("extracting %s", "evil\x1b[31m\x07.mkv")
        try:
            raise ValueError("rejected\x1b[2J\nsecond line")
        except ValueError:
            logging.getLogger("jimaku_cli.download").debug("failed", exc_info=True)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "\x1b" not in captured.err and "\x07" not in captured.err
    assert r"INFO ffsubsync: extracting evil\x1b[31m\x07.mkv" in captured.err
    assert "DEBUG jimaku_cli.download: failed\nTraceback" in captured.err
    assert "ValueError: rejected\\x1b[2J\nsecond line" in captured.err


@pytest.mark.parametrize(
    "operation",
    [
        "import jimaku_cli.cli",
        # ffsubsync calls logging.basicConfig at import, which does nothing once root
        # has a handler; the command's own handler is the only one there.
        (
            "from jimaku_cli.output import diagnostics\n"
            "with diagnostics():\n"
            "    import ffsubsync\n"
            "    assert len(root.handlers) == 1\n"
            "    assert not logging.getLogger('ffsubsync').handlers\n"
        ),
    ],
)
def test_fresh_import_leaves_root_logging_alone(tmp_path, operation):
    code = (
        "import logging\n"
        "root = logging.getLogger()\n"
        "root.setLevel(logging.ERROR)\n"
        "assert not root.handlers\n"
        f"{operation}\n"
        "assert not root.handlers\n"
        "assert root.level == logging.ERROR\n"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        capture_output=True,
        check=False,
        text=True,
        timeout=15,
        env=dict(os.environ, XDG_CONFIG_HOME=str(tmp_path)),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""
