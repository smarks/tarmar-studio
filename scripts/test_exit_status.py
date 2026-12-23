"""A child's return code becomes the status a shell would report (issue #287)."""

import signal

import pytest
from exit_status import CTRL_C_STATUS, shell_status


@pytest.mark.parametrize("returncode", [0, 1, 3, 255])
def test_a_child_that_exited_keeps_its_status(returncode: int) -> None:
    assert shell_status(returncode) == returncode


@pytest.mark.parametrize(
    ("ending_signal", "expected"),
    [(signal.SIGINT, 130), (signal.SIGKILL, 137), (signal.SIGTERM, 143)],
)
def test_a_child_a_signal_ended_reports_128_plus_the_signal(
    ending_signal: signal.Signals, expected: int
) -> None:
    # subprocess gives -N; sys.exit(-N) would have reported 256 - N.
    assert shell_status(-ending_signal) == expected


def test_ctrl_c_is_reported_as_130() -> None:
    assert CTRL_C_STATUS == 130
