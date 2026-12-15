"""What the classic engine says beside its lines, for a test to choose.

An engine from before outcomes sends plain text, and a later one some lines
with their roll's outcome (tarmar-studio #371). A test that means one or the
other says so here, and holds whichever engine is installed.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from tarmar_engine.profile import get_profile

from battle.persistence import CLASSIC_PROFILE


@contextmanager
def classic_engine_telling(tell: Callable[[str], str]) -> Iterator[None]:
    """The classic engine, each line it writes passed through ``tell``.

    ``str`` makes it an engine that sends no outcomes, whichever is installed.
    """
    engine = type(get_profile(CLASSIC_PROFILE))
    run_turn = engine.run_turn

    def telling(profile: Any, state: Any, roller: Any, log: Any, choose: Any) -> None:
        written = len(state.log)
        try:
            run_turn(profile, state, roller, lambda line: log(tell(line)), choose)
        finally:
            # What a pause hands over is read from the state's own log.
            state.log[written:] = [tell(line) for line in state.log[written:]]

    with patch.object(engine, "run_turn", telling):
        yield
