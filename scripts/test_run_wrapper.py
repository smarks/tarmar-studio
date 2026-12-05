"""``./run`` waits for its command through Ctrl-C.

Ctrl-C reaches the whole process group. The wrapper used to exit at once and
hand the prompt back while its child was still cleaning up; ``./run ship``
removes its worktrees on the way out, and the prompt must not return before
that is done.

The wrapper guards itself before it starts the child (issue #286). It used to
do so after, so a Ctrl-C in between, or on a loaded machine just after the
child said it was ready, ended the wrapper. The tests below send the signal
at the points that matter and wait on the child's own word, never on a delay.
Every read is bounded, so a child that never speaks fails its test, and every
wrapper's process group is killed when its test ends.
"""

import contextlib
import os
import select
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

RUN_SCRIPT = Path(__file__).resolve().parent.parent / "run"
READ_TIMEOUT_SECONDS = 10

LOAD_RUN = (
    "import importlib.machinery, importlib.util, os, signal, sys\n"
    f"loader = importlib.machinery.SourceFileLoader('run_wrapper', {str(RUN_SCRIPT)!r})\n"
    "spec = importlib.util.spec_from_loader('run_wrapper', loader)\n"
    "module = importlib.util.module_from_spec(spec)\n"
    "loader.exec_module(module)\n"
)

# Raised in the wrapper's own process just before it starts the child: the
# moment a person's Ctrl-C used to be able to land with no guard in place.
CTRL_C_BEFORE_THE_CHILD_EXISTS = (
    "real_popen = module.subprocess.Popen\n"
    "def popen_after_ctrl_c(*arguments, **keywords):\n"
    "    os.kill(os.getpid(), signal.SIGINT)\n"
    "    return real_popen(*arguments, **keywords)\n"
    "module.subprocess.Popen = popen_after_ctrl_c\n"
)

# A child that cleans up slowly after Ctrl-C, and says when it is ready for one.
SLOW_CLEANUP_CHILD = (
    "import signal, sys, time\n"
    "def stop(number, frame):\n"
    "    time.sleep(1)\n"
    "    open({done!r}, 'w').write('yes')\n"
    "    sys.exit(0)\n"
    "signal.signal(signal.SIGINT, stop)\n"
    "print('ready', flush=True)\n"
    "time.sleep(30)\n"
)


@pytest.fixture
def start_driver() -> Iterator[Callable[[str], subprocess.Popen[str]]]:
    """Start Python source that loads ``./run`` as ``module``; kill it at the end.

    The wrapper and everything it started are in a session of their own, and
    the whole group is killed when the test ends, so a failed assertion leaves
    no child sleeping behind.
    """
    started: list[subprocess.Popen[str]] = []

    def start(source: str) -> subprocess.Popen[str]:
        driver = subprocess.Popen(
            [sys.executable, "-c", LOAD_RUN + source],
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        started.append(driver)
        return driver

    yield start

    for driver in started:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(driver.pid, signal.SIGKILL)
        driver.wait()


def wrapping(child: str, *, before_the_child: str = "") -> str:
    """Driver source that runs ``child`` (Python source) through ``run_to_the_end``."""
    return (
        f"{before_the_child}"
        f"sys.exit(module.run_to_the_end([sys.executable, '-c', {child!r}], {{}}))\n"
    )


def read_line(driver: subprocess.Popen[str]) -> str:
    """The next line the driver prints, failing the test if none comes in time."""
    assert driver.stdout is not None
    descriptor = driver.stdout.fileno()
    deadline = time.monotonic() + READ_TIMEOUT_SECONDS
    line = b""
    while not line.endswith(b"\n"):
        ready, _, _ = select.select(
            [descriptor], [], [], max(deadline - time.monotonic(), 0)
        )
        assert ready, f"no line within {READ_TIMEOUT_SECONDS} s; read {line!r}"
        byte = os.read(descriptor, 1)
        if not byte:
            break
        line += byte
    return line.decode().strip()


def test_the_wrapper_outlasts_a_child_that_cleans_up_after_ctrl_c(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    done = tmp_path / "cleaned-up"
    wrapper = start_driver(wrapping(SLOW_CLEANUP_CHILD.format(done=str(done))))
    # The child exists, so the wrapper's guard was in place before it: Ctrl-C
    # the moment it says so, with no delay for the wrapper to get ready.
    assert read_line(wrapper) == "ready"

    # Ctrl-C goes to the whole foreground group. os.killpg rather than
    # `kill -INT -<pid>`, which Linux's kill reads as an option and ignores.
    os.killpg(wrapper.pid, signal.SIGINT)
    returncode = wrapper.wait(timeout=READ_TIMEOUT_SECONDS)

    # The wrapper returned only after the child had finished its cleanup.
    assert done.read_text() == "yes"
    assert returncode == 0


def test_a_ctrl_c_before_the_child_exists_does_not_end_the_wrapper(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    ran = tmp_path / "ran"
    child = f"open({str(ran)!r}, 'w').write('yes')\n"
    wrapper = start_driver(
        wrapping(child, before_the_child=CTRL_C_BEFORE_THE_CHILD_EXISTS)
    )

    returncode = wrapper.wait(timeout=READ_TIMEOUT_SECONDS)

    # The signal arrived with no child to take it, and the wrapper went on to
    # start the child and wait for it.
    assert ran.read_text() == "yes"
    assert returncode == 0


def test_the_child_keeps_the_default_ctrl_c_action(
    start_driver: Callable[[str], subprocess.Popen[str]],
) -> None:
    # An ignored signal is inherited across exec; a handled one is reset. The
    # wrapper's guard must be the second, or the child could not be stopped by
    # Ctrl-C at all.
    child = (
        "import signal\n"
        "print(signal.getsignal(signal.SIGINT) is signal.default_int_handler)\n"
    )
    wrapper = start_driver(wrapping(child))

    reported = read_line(wrapper)
    returncode = wrapper.wait(timeout=READ_TIMEOUT_SECONDS)

    assert reported == "True"
    assert returncode == 0


def source_for_test_all(children: list[str]) -> str:
    """Driver source for ``./run test:all`` with ``children`` as its three steps."""
    return (
        "sys.argv = ['run', 'test:all']\n"
        f"children = iter({children!r})\n"
        "real_popen = module.subprocess.Popen\n"
        "module.subprocess.Popen = lambda command, env: real_popen(\n"
        "    [sys.executable, '-c', next(children)], env=env\n"
        ")\n"
        "module.main()\n"
    )


def writes(marker: Path, status: int = 0) -> str:
    """Child source that records that it ran, then exits with ``status``."""
    return f"open({str(marker)!r}, 'w').write('yes')\nraise SystemExit({status})\n"


def test_test_all_runs_every_step_and_reports_the_highest_status(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    markers = [tmp_path / name for name in ("first", "second", "third")]
    steps = [writes(markers[0], 1), writes(markers[1], 0), writes(markers[2], 3)]
    wrapper = start_driver(source_for_test_all(steps))

    returncode = wrapper.wait(timeout=READ_TIMEOUT_SECONDS)

    # A failing step does not stop the ones after it, as before.
    assert [marker.exists() for marker in markers] == [True, True, True]
    assert returncode == 3


def test_a_ctrl_c_in_test_all_lets_the_step_finish_and_starts_no_more(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    done = tmp_path / "cleaned-up"
    later = [tmp_path / "second", tmp_path / "third"]
    steps = [
        SLOW_CLEANUP_CHILD.format(done=str(done)),
        writes(later[0]),
        writes(later[1]),
    ]
    wrapper = start_driver(source_for_test_all(steps))
    assert read_line(wrapper) == "ready"

    os.killpg(wrapper.pid, signal.SIGINT)
    returncode = wrapper.wait(timeout=READ_TIMEOUT_SECONDS)

    # The step's cleanup finished before the wrapper went; the Ctrl-C was not
    # taken as the end of one step and the start of the next.
    assert done.read_text() == "yes"
    assert [marker.exists() for marker in later] == [False, False]
    assert returncode == 0
