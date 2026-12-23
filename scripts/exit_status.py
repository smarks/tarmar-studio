"""Exit statuses as a shell reports them.

``subprocess`` gives a child that a signal ended the return code ``-N``. Handed
to ``sys.exit`` as it stands, that becomes ``256 - N`` (254 for Ctrl-C), which
no shell or script reads as "ended by a signal" (issue #287). A shell reports
such a command as ``128 + N``; :func:`shell_status` gives that number.
"""

import signal

# A shell reports a command that a signal ended as this plus the signal's number.
SIGNAL_STATUS_OFFSET = 128


def shell_status(returncode: int) -> int:
    """The status a shell would report for a child that ended with ``returncode``.

    Args:
        returncode: A ``subprocess`` return code: the child's own exit status,
            or ``-N`` when signal ``N`` ended it.

    Returns:
        ``returncode`` unchanged when the child exited, or ``128 + N`` when
        signal ``N`` ended it.
    """
    if returncode < 0:
        return SIGNAL_STATUS_OFFSET - returncode
    return returncode


# What a shell reports for a command that Ctrl-C ended.
CTRL_C_STATUS = shell_status(-signal.SIGINT)
