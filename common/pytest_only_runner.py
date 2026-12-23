"""The ``TEST_RUNNER`` that refuses ``manage.py test`` (tarmar-studio #438).

pytest is the suite's runner: the pre-commit hook, the gate and CI all run
it, and the guards every test runs inside live in the root ``conftest.py``,
which only pytest loads. Under ``manage.py test`` none of them would run: a
test could reach the real Ollama production shares (:mod:`common.ollama_guard`),
and a subprocess a test starts would inherit the caller's ``GIT_*`` variables
and act on the wrong repository (#725). One copy of each guard, in conftest,
and a runner that says where they are.
"""

from django.core.management.base import CommandError
from django.test.runner import DiscoverRunner

PYTEST_ONLY = (
    "The test suite runs under pytest only (./run test, or uv run pytest). "
    "manage.py test does not load conftest.py, so the guards that keep tests "
    "away from a real Ollama and from the caller's git variables would not "
    "run (#438)."
)


class PytestOnlyRunner(DiscoverRunner):
    """Accept ``manage.py test``'s options, then refuse before any test runs.

    It subclasses :class:`DiscoverRunner` so the command still parses the
    options it always took, and a caller sees this refusal rather than an
    unrecognised-argument error.
    """

    def run_tests(self, test_labels: list[str], **kwargs: object) -> int:
        """Refuse, before a test database is made or a test is imported.

        Raises:
            CommandError: Always; ``manage.py`` prints it and exits 1.
        """
        raise CommandError(PYTEST_ONLY)
