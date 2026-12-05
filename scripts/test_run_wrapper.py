"""``./run`` waits for its command through Ctrl-C.

Ctrl-C reaches the whole process group. The wrapper used to exit at once and
hand the prompt back while its child was still cleaning up; ``./run ship``
removes its worktrees on the way out, and the prompt must not return before
that is done.

The wrapper guards itself before it starts the child (issue #286). It used to
do so after, so a Ctrl-C in between, or on a loaded machine just after the
child said it was ready, ended the wrapper. The tests below send the signal
at the points that matter and wait on the child's own word, never on a delay.
"""

import os
import signal
import subprocess
import sys
from pathlib import Path

RUN_SCRIPT = Path(__file__).resolve().parent.parent / "run"

# Raised in the wrapper's own process just before it starts the child: the
# moment a person's Ctrl-C used to be able to land with no guard in place.
CTRL_C_BEFORE_THE_CHILD_EXISTS = (
    "real_popen = module.subprocess.Popen\n"
    "def popen_after_ctrl_c(*arguments, **keywords):\n"
    "    os.kill(os.getpid(), signal.SIGINT)\n"
    "    return real_popen(*arguments, **keywords)\n"
    "module.subprocess.Popen = popen_after_ctrl_c\n"
)


def start_wrapper(child: str, *, before_the_child: str = "") -> subprocess.Popen[str]:
    """Start ``./run``'s wait-through-Ctrl-C around a Python ``child``.

    Args:
        child: Source of the command the wrapper runs.
        before_the_child: Source run in the wrapper's process, with the loaded
            ``run`` module as ``module``, before it calls ``run_to_the_end``.

    Returns:
        The wrapper, in a session of its own, its output piped.
    """
    driver = (
        "import importlib.machinery, importlib.util, os, signal, sys\n"
        f"loader = importlib.machinery.SourceFileLoader('run_wrapper', {str(RUN_SCRIPT)!r})\n"
        "spec = importlib.util.spec_from_loader('run_wrapper', loader)\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "loader.exec_module(module)\n"
        f"{before_the_child}"
        f"sys.exit(module.run_to_the_end([sys.executable, '-c', {child!r}], {{}}))\n"
    )
    return subprocess.Popen(
        [sys.executable, "-c", driver],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def test_the_wrapper_outlasts_a_child_that_cleans_up_after_ctrl_c(
    tmp_path: Path,
) -> None:
    done = tmp_path / "cleaned-up"
    child = (
        "import signal, sys, time\n"
        "def stop(number, frame):\n"
        "    time.sleep(1)\n"
        f"    open({str(done)!r}, 'w').write('yes')\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGINT, stop)\n"
        "print('ready', flush=True)\n"
        "time.sleep(30)\n"
    )
    wrapper = start_wrapper(child)
    assert wrapper.stdout is not None
    # The child exists, so the wrapper's guard was in place before it: Ctrl-C
    # the moment it says so, with no delay for the wrapper to get ready.
    assert wrapper.stdout.readline().strip() == "ready"

    # Ctrl-C goes to the whole foreground group. os.killpg rather than
    # `kill -INT -<pid>`, which Linux's kill reads as an option and ignores.
    os.killpg(wrapper.pid, signal.SIGINT)
    returncode = wrapper.wait(timeout=10)

    # The wrapper returned only after the child had finished its cleanup.
    assert done.read_text() == "yes"
    assert returncode == 0


def test_a_ctrl_c_before_the_child_exists_does_not_end_the_wrapper(
    tmp_path: Path,
) -> None:
    ran = tmp_path / "ran"
    child = f"open({str(ran)!r}, 'w').write('yes')\n"
    wrapper = start_wrapper(child, before_the_child=CTRL_C_BEFORE_THE_CHILD_EXISTS)

    returncode = wrapper.wait(timeout=10)

    # The signal arrived with no child to take it, and the wrapper went on to
    # start the child and wait for it.
    assert ran.read_text() == "yes"
    assert returncode == 0


def test_the_child_keeps_the_default_ctrl_c_action(tmp_path: Path) -> None:
    # An ignored signal is inherited across exec; a handled one is reset. The
    # wrapper's guard must be the second, or the child could not be stopped by
    # Ctrl-C at all.
    child = (
        "import signal\n"
        "print(signal.getsignal(signal.SIGINT) is signal.default_int_handler)\n"
    )
    wrapper = start_wrapper(child)
    assert wrapper.stdout is not None

    reported = wrapper.stdout.readline().strip()
    returncode = wrapper.wait(timeout=10)

    assert reported == "True"
    assert returncode == 0
