"""The unit suite hashes cheaply; every server hashes as Django ships (#492).

The cheap hasher is set by the root ``conftest.py`` for pytest alone. These
tests hold both halves: the suite gets it, and ``settings.py`` names no
hasher, so production and the browser suite's dev server keep Django's
default.
"""

from django.conf import global_settings
from django.contrib.auth.hashers import get_hasher

import tarmar_studio.settings as project_settings
from conftest import TEST_PASSWORD_HASHERS


def test_the_suite_hashes_with_the_cheap_hasher() -> None:
    hasher = type(get_hasher())
    assert f"{hasher.__module__}.{hasher.__qualname__}" == TEST_PASSWORD_HASHERS[0]


def test_the_project_settings_leave_the_hashers_to_django() -> None:
    assert not hasattr(project_settings, "PASSWORD_HASHERS")
    assert global_settings.PASSWORD_HASHERS[0] != TEST_PASSWORD_HASHERS[0]
