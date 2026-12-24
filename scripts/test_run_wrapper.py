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

import importlib.machinery
import importlib.util
import json
import os
import select
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
import ship

RUN_SCRIPT = Path(__file__).resolve().parent.parent / "run"
WAIT_TIMEOUT_SECONDS = 10
# What a child says when it is ready for Ctrl-C, and what it writes when it ran.
READY_LINE = "ready"
WRITTEN_MARKER = "yes"
# A shell reports a command that a signal ended as this plus the signal's number.
SHELL_SIGNAL_STATUS_OFFSET = 128


def load_run() -> ModuleType:
    """``./run`` loaded as a module; its ``__main__`` guard keeps that inert."""
    loader = importlib.machinery.SourceFileLoader("run_wrapper", str(RUN_SCRIPT))
    spec = importlib.util.spec_from_loader("run_wrapper", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


# What a shell reports for a command that Ctrl-C ended: read from ``./run``,
# which names it once.
CTRL_C_STATUS = load_run().CTRL_C_STATUS


def test_dev_serves_with_the_project_s_queued_development_server() -> None:
    """``./run dev`` is what Playwright's web server runs (issue #479)."""
    manage, command = load_run().COMMANDS["dev"][1:3]
    assert manage == "manage.py"
    commands = RUN_SCRIPT.parent / "common" / "management" / "commands"
    assert (commands / f"{command}.py").is_file()


LOAD_RUN = (
    "import importlib.machinery, importlib.util, json, os, signal, sys\n"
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


def slow_cleanup_child(done: Path) -> str:
    """Child source: says it is ready, and on Ctrl-C takes a second to clean up."""
    return (
        "import signal, sys, time\n"
        "def stop(number, frame):\n"
        "    time.sleep(1)\n"
        f"    open({str(done)!r}, 'w').write({WRITTEN_MARKER!r})\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGINT, stop)\n"
        f"print({READY_LINE!r}, flush=True)\n"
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
        # Reaps an exited driver whose group macOS would otherwise refuse to
        # signal, and passes over a group already gone.
        ship.signal_group(driver, signal.SIGKILL)
        driver.wait()
        if driver.stdout is not None:
            driver.stdout.close()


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
    deadline = time.monotonic() + WAIT_TIMEOUT_SECONDS
    line = b""
    while not line.endswith(b"\n"):
        ready, _, _ = select.select(
            [descriptor], [], [], max(deadline - time.monotonic(), 0)
        )
        assert ready, f"no line within {WAIT_TIMEOUT_SECONDS} s; read {line!r}"
        byte = os.read(descriptor, 1)
        if not byte:
            break
        line += byte
    return line.decode().strip()


def test_an_interrupted_run_reports_the_status_a_shell_gives_for_ctrl_c() -> None:
    # Not success, and the shell's convention for a command ended by SIGINT.
    assert CTRL_C_STATUS == SHELL_SIGNAL_STATUS_OFFSET + signal.SIGINT


def test_the_wrapper_outlasts_a_child_that_cleans_up_after_ctrl_c(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    done = tmp_path / "cleaned-up"
    wrapper = start_driver(wrapping(slow_cleanup_child(done)))
    # The child exists, so the wrapper's guard was in place before it: Ctrl-C
    # the moment it says so, with no delay for the wrapper to get ready.
    assert read_line(wrapper) == READY_LINE

    # Ctrl-C goes to the whole foreground group. os.killpg rather than
    # `kill -INT -<pid>`, which Linux's kill reads as an option and ignores.
    os.killpg(wrapper.pid, signal.SIGINT)
    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    # The wrapper returned only after the child had finished its cleanup.
    assert done.read_text() == WRITTEN_MARKER
    assert returncode == 0


def test_a_ctrl_c_before_the_child_exists_does_not_end_the_wrapper(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    ran = tmp_path / "ran"
    child = writes(ran)
    wrapper = start_driver(
        wrapping(child, before_the_child=CTRL_C_BEFORE_THE_CHILD_EXISTS)
    )

    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    # The signal arrived with no child to take it, and the wrapper went on to
    # start the child and wait for it.
    assert ran.read_text() == WRITTEN_MARKER
    assert returncode == 0


# A Python child that Ctrl-C ends: its default handler raises KeyboardInterrupt,
# and Python, left with it uncaught, ends itself by SIGINT as a shell expects.
CHILD_ENDED_BY_CTRL_C = (
    "import os, signal, time\nos.kill(os.getpid(), signal.SIGINT)\ntime.sleep(30)\n"
)


def ended_by(ending_signal: signal.Signals) -> str:
    """Child source that ``ending_signal`` ends; Python sets no handler for it."""
    return (
        f"import os, time\nos.kill(os.getpid(), {int(ending_signal)})\ntime.sleep(30)\n"
    )


def test_a_child_ended_by_ctrl_c_is_reported_as_a_shell_reports_it(
    start_driver: Callable[[str], subprocess.Popen[str]],
) -> None:
    wrapper = start_driver(wrapping(CHILD_ENDED_BY_CTRL_C))

    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    # Not 254, which is what sys.exit(-2) reports (issue #287).
    assert returncode == CTRL_C_STATUS


@pytest.mark.parametrize("ending_signal", [signal.SIGTERM, signal.SIGKILL])
def test_a_child_a_signal_ended_is_reported_as_128_plus_the_signal(
    ending_signal: signal.Signals,
    start_driver: Callable[[str], subprocess.Popen[str]],
) -> None:
    wrapper = start_driver(wrapping(ended_by(ending_signal)))

    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    assert returncode == SHELL_SIGNAL_STATUS_OFFSET + ending_signal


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
    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    assert reported == "True"
    assert returncode == 0


def source_for_test_all(
    children: list[str], *arguments: str, after_each_step: str = ""
) -> str:
    """Driver source for ``./run test:all`` with ``children`` as its three steps.

    The driver prints, as JSON on its last line, the commands ``./run`` asked
    to start, which stand in for nothing: each is swapped for the next child.

    Args:
        children: Python source for each step in turn.
        arguments: Extra arguments given after ``test:all``.
        after_each_step: Source for a function body that runs in the wrapper
            after each step returns, with ``status`` as the step's status.
    """
    return (
        f"sys.argv = ['run', 'test:all', *{list(arguments)!r}]\n"
        f"children = iter({children!r})\n"
        "asked = []\n"
        "real_popen = module.subprocess.Popen\n"
        "def popen_of_the_next_child(command, env):\n"
        "    asked.append(command)\n"
        "    return real_popen([sys.executable, '-c', next(children)], env=env)\n"
        "module.subprocess.Popen = popen_of_the_next_child\n"
        "real_run_to_the_end = module.run_to_the_end\n"
        "def run_then_react(command, env):\n"
        "    status = real_run_to_the_end(command, env)\n"
        f"{after_each_step}"
        "    return status\n"
        "module.run_to_the_end = run_then_react\n"
        "try:\n"
        "    module.main()\n"
        "finally:\n"
        "    print(json.dumps(asked), flush=True)\n"
    )


def writes(marker: Path, status: int = 0) -> str:
    """Child source that records that it ran, then exits with ``status``."""
    return (
        f"open({str(marker)!r}, 'w').write({WRITTEN_MARKER!r})\n"
        f"raise SystemExit({status})\n"
    )


def test_test_all_runs_every_step_and_reports_the_highest_status(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    markers = [tmp_path / name for name in ("first", "second", "third")]
    steps = [writes(markers[0], 1), writes(markers[1], 0), writes(markers[2], 3)]
    wrapper = start_driver(source_for_test_all(steps, "-k", "named"))

    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    # A failing step does not stop the ones after it, as before.
    assert [marker.exists() for marker in markers] == [True, True, True]
    assert returncode == 3
    # The steps are the three ./run names, the arguments going to the first.
    assert json.loads(read_line(wrapper)) == [
        ["uv", "run", "pytest", "-k", "named"],
        ["npm", "test"],
        ["npm", "run", "test:e2e"],
    ]


def test_a_test_all_step_a_signal_ended_is_not_a_success(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    later = [tmp_path / "second", tmp_path / "third"]
    steps = [ended_by(signal.SIGKILL), writes(later[0]), writes(later[1])]
    wrapper = start_driver(source_for_test_all(steps))

    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    # The later steps still run, and the killed one is the highest status: as
    # -9 it was lower than their 0, and the whole run reported success.
    assert [marker.exists() for marker in later] == [True, True]
    assert returncode == SHELL_SIGNAL_STATUS_OFFSET + signal.SIGKILL


def test_a_ctrl_c_in_test_all_lets_the_step_finish_and_starts_no_more(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    done = tmp_path / "cleaned-up"
    later = [tmp_path / "second", tmp_path / "third"]
    steps = [slow_cleanup_child(done), writes(later[0]), writes(later[1])]
    wrapper = start_driver(source_for_test_all(steps))
    assert read_line(wrapper) == READY_LINE

    os.killpg(wrapper.pid, signal.SIGINT)
    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    # The step's cleanup finished before the wrapper went; the Ctrl-C was not
    # taken as the end of one step and the start of the next, and the status is
    # not a success, since two steps never ran.
    assert done.read_text() == WRITTEN_MARKER
    assert [marker.exists() for marker in later] == [False, False]
    assert returncode == CTRL_C_STATUS


def test_a_ctrl_c_between_steps_starts_no_more(
    tmp_path: Path, start_driver: Callable[[str], subprocess.Popen[str]]
) -> None:
    markers = [tmp_path / name for name in ("first", "second", "third")]
    steps = [writes(marker) for marker in markers]
    # The press lands in the wrapper after the first step has returned and
    # before the second is started.
    press_after_the_first = (
        "    if len(asked) == 1:\n        os.kill(os.getpid(), signal.SIGINT)\n"
    )
    wrapper = start_driver(
        source_for_test_all(steps, after_each_step=press_after_the_first)
    )

    returncode = wrapper.wait(timeout=WAIT_TIMEOUT_SECONDS)

    assert [marker.exists() for marker in markers] == [True, False, False]
    assert returncode == CTRL_C_STATUS
