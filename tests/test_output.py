import socket

import pytest
import requests

from jimaku_cli import output
from jimaku_cli.api import JimakuError
from jimaku_cli.output import Report, cause_chain, describe

from .helpers import raised

HEADER = "Show (https://jimaku.cc/entry/1) -> Season 01/"
SIGNED = "/files/sub.srt?X-Signature=SECRETSIG"


def stderr_lines(capsys) -> list[str]:
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err.splitlines()


def test_rows_line_up_under_the_header_and_share_words_with_the_tally(capsys):
    report = Report(HEADER)
    report.start()
    report.row("downloaded", "E01", "新作 [01].srt")
    report.row("synced", "E01", "offset +1.204s, scale 1.000")
    report.row("skipped", "E02", "existing.srt")
    report.row("missing", "E13", "no subtitles")
    assert report.exit_code == 0
    report.row("failed", "Movie (2016).mkv", "timed out: Movie.srt")
    report.summary()

    assert stderr_lines(capsys) == [
        HEADER,
        "  downloaded  E01  新作 [01].srt",
        "  synced      E01  offset +1.204s, scale 1.000",
        "  skipped     E02  existing.srt",
        "  missing     E13  no subtitles",
        "  failed      Movie (2016).mkv  timed out: Movie.srt",
        "",
        "1 downloaded, 1 synced, 1 skipped, 1 missing, 1 failed",
    ]
    assert report.exit_code == 1


def test_quiet_hides_skipped_and_missing_rows_but_still_counts_them(capsys):
    report = Report(HEADER, quiet=True)
    report.row("skipped", "E01", "existing.srt")
    report.row("missing", "E02", "no subtitles")
    # The header waits for the first row that is shown.
    assert capsys.readouterr().err == ""
    report.row("downloaded", "E03", "new.srt")
    report.row("synced", "E03", "offset -0.250s")
    report.summary()

    assert stderr_lines(capsys) == [
        HEADER,
        "  downloaded  E03  new.srt",
        "  synced      E03  offset -0.250s",
        "",
        "1 downloaded, 1 synced, 1 skipped, 1 missing",
    ]
    assert report.exit_code == 0


def test_a_quiet_run_with_nothing_to_show_prints_nothing(capsys):
    report = Report(HEADER, quiet=True)
    report.row("skipped", "E01", "existing.srt")
    report.row("missing", "E02", "no subtitles")
    report.summary()

    assert capsys.readouterr().err == ""
    assert report.exit_code == 0


def test_quiet_still_shows_a_failure(capsys):
    report = Report(HEADER, quiet=True)
    report.row("failed", "E01", "HTTP 503: new.srt")
    report.summary()

    assert stderr_lines(capsys) == [
        HEADER,
        "  failed      E01  HTTP 503: new.srt",
        "",
        "1 failed",
    ]
    assert report.exit_code == 1


def test_the_header_is_printed_once_and_the_tally_only_after_it(capsys):
    report = Report(HEADER)
    report.summary()
    assert capsys.readouterr().err == ""

    report.start()
    report.start()
    report.row("failed", "E02", "HTTP 503: b.srt")
    report.row("downloaded", "E01", "a.srt")
    report.row("failed", "E03", "timed out: c.srt")
    report.summary()

    lines = stderr_lines(capsys)
    assert lines[0] == HEADER and lines.count(HEADER) == 1
    # Counts follow the outcome order, not the order rows arrived in.
    assert lines[-2:] == ["", "1 downloaded, 2 failed"]


def test_a_row_without_detail_has_no_trailing_spaces(capsys):
    Report(HEADER).row("synced", "E01", "")

    assert stderr_lines(capsys) == [HEADER, "  synced      E01"]


def test_a_second_report_has_no_counts(capsys):
    Report(HEADER).row("failed", "E01", "HTTP 503: bad.srt")
    capsys.readouterr()
    second = Report(HEADER)
    second.summary()

    assert second.exit_code == 0
    assert capsys.readouterr().err == ""


def test_control_characters_cannot_break_output_records(capsys):
    report = Report("Show\x1b[31m\n -> dir/")
    report.row("failed", "新作\n.mkv", "bad\r\t\x1b[31m\x7f")
    output.log_error("bad\npath")

    assert stderr_lines(capsys) == [
        r"Show\x1b[31m\n -> dir/",
        r"  failed      新作\n.mkv  bad\r\t\x1b[31m\x7f",
        r"error: bad\npath",
    ]


@pytest.mark.parametrize("live", [False, True])
def test_working_draws_nothing_when_stderr_is_not_a_terminal(capsys, monkeypatch, live):
    # FORCE_COLOR makes Rich treat a pipe as a terminal unless it is told otherwise.
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm-256color")
    with Report(HEADER, live=live).working("syncing", "E01"):
        pass

    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "error, expected",
    [
        (requests.ConnectTimeout(SIGNED), "timed out"),
        (requests.ReadTimeout(SIGNED), "timed out"),
        (requests.ConnectionError(SIGNED), "connection failed"),
        (requests.exceptions.SSLError(SIGNED), "connection failed"),
        (requests.exceptions.ProxyError(SIGNED), "connection failed"),
        (
            requests.exceptions.InvalidHeader("header value: ' SECRETSIG'"),
            "InvalidHeader",
        ),
        (requests.exceptions.ChunkedEncodingError(SIGNED), "ChunkedEncodingError"),
        (requests.TooManyRedirects(SIGNED), "TooManyRedirects"),
        (JimakuError(503, f"see https://jimaku.cc{SIGNED}"), "HTTP 503"),
        (
            PermissionError(13, "Permission denied", "Show.srt"),
            "[Errno 13] Permission denied: 'Show.srt'",
        ),
    ],
)
def test_describe_never_repeats_a_network_message(error, expected):
    assert describe(error) == expected


def test_cause_chain_names_every_class_behind_a_failure():
    # urllib3's errors reach requests as context, never as an explicit cause.
    lookup = raised(LookupError(SIGNED), socket.gaierror("Name or service not known"))
    error = raised(requests.ConnectionError(SIGNED), lookup)

    assert error.__cause__ is None
    assert cause_chain(error) == "ConnectionError <- LookupError <- gaierror"
    try:
        raise JimakuError(503, "offline") from ValueError(SIGNED)
    except JimakuError as explicit:
        assert cause_chain(explicit) == "JimakuError <- ValueError"
    assert cause_chain(None) == ""
