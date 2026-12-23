"""The pyright gate has to cover every app (issue #198).

``battle`` and ``bestiary`` were missing from ``pyrightconfig.json``'s
include list, so the pre-commit and CI type check silently skipped both for
as long as they had existed. Nothing failed — the gate simply never looked.
This test is the drift guard: add a Django app and the type checker gains it
too, or this fails and says which one was forgotten.

``scripts`` went unchecked the same way, being no app (issue #432): ship.py
carried five type errors on the release path. So the guard covers every
directory of the repository's own Python, app or not.
"""

import json
from pathlib import Path

from django.apps import apps
from django.test import SimpleTestCase

from common.test_helpers import REPO_ROOT, tracked_text_files

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Apps that live outside this repo (installed packages) or carry no Python of
# ours to check.
EXTERNAL_APP_LABELS = frozenset(
    {"admin", "auth", "contenttypes", "sessions", "staticfiles"}
)

# Generated migrations, which pyrightconfig.json excludes.
MIGRATIONS_DIRECTORY = "migrations"


def our_python() -> list[tuple[str, ...]]:
    """The parts of every Python file the repository tracks, from its root.

    Listed by git, so an untracked scratch folder or ``node_modules`` is no
    part of it (#432 review).
    """
    return [
        path.relative_to(REPO_ROOT).parts for path, _text in tracked_text_files("*.py")
    ]


class PyrightIncludesEveryAppTest(SimpleTestCase):
    def setUp(self):
        self.config = json.loads((BASE_DIR / "pyrightconfig.json").read_text())

    def test_every_first_party_app_is_type_checked(self):
        included = set(self.config["include"])
        missing = sorted(
            app.label
            for app in apps.get_app_configs()
            if app.label not in EXTERNAL_APP_LABELS
            and Path(app.path).parent == BASE_DIR
            and app.label not in included
        )
        self.assertEqual(
            missing,
            [],
            "pyrightconfig.json's include list is missing these apps, so the "
            "type check silently skips them: " + ", ".join(missing),
        )

    def test_every_included_path_exists(self):
        absent = [
            name for name in self.config["include"] if not (BASE_DIR / name).exists()
        ]
        self.assertEqual(
            absent, [], f"pyrightconfig.json includes missing paths: {absent}"
        )

    def test_every_top_level_file_of_our_python_is_type_checked(self):
        """``conftest.py`` and ``manage.py`` sat outside the list (#432)."""
        included = set(self.config["include"])
        unchecked = sorted(
            {parts[0] for parts in our_python() if len(parts) == 1} - included
        )
        self.assertEqual(
            unchecked,
            [],
            "pyrightconfig.json's include list is missing these files of "
            "Python, so the type check silently skips them: " + ", ".join(unchecked),
        )

    def test_every_directory_of_our_python_is_type_checked(self):
        included = set(self.config["include"])
        unchecked = sorted(
            {
                parts[0]
                for parts in our_python()
                if len(parts) > 1 and MIGRATIONS_DIRECTORY not in parts
            }
            - included
        )
        self.assertEqual(
            unchecked,
            [],
            "pyrightconfig.json's include list is missing these directories of "
            "Python, so the type check silently skips them: " + ", ".join(unchecked),
        )
