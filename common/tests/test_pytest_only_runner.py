"""``manage.py test`` refuses and points to pytest (#438).

Only pytest loads the root ``conftest.py`` and the guards in it, so the
other runner must not run the suite unguarded.
"""

import subprocess
import sys

from django.conf import settings
from django.core.management.base import CommandError
from django.test import SimpleTestCase
from django.test.utils import get_runner

from common.pytest_only_runner import PYTEST_ONLY, PytestOnlyRunner


class ManagePyTestRefusesTest(SimpleTestCase):
    """The settings name the refusing runner, and the command refuses."""

    def test_the_settings_name_the_refusing_runner(self):
        self.assertIs(get_runner(settings), PytestOnlyRunner)

    def test_the_runner_refuses_before_running_anything(self):
        with self.assertRaisesMessage(CommandError, PYTEST_ONLY):
            PytestOnlyRunner().run_tests(["common"])

    def test_manage_py_test_exits_with_the_pointer_to_pytest(self):
        # The label is one quick test that needs no database, so a runner
        # that did run it would neither start this test again nor build one.
        quick_test = self.test_the_settings_name_the_refusing_runner.__name__
        label = f"{__name__}.{type(self).__name__}.{quick_test}"
        completed = subprocess.run(
            [sys.executable, "manage.py", "test", label],
            cwd=settings.BASE_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn(PYTEST_ONLY, completed.stderr)
        self.assertEqual(completed.stdout, "")
