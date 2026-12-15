"""The words that say a reply's choices are open (issue #341)."""

from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from gm.open_choices import OpenChoices, load_open_choices, open_choices
from gm.turn_engine.narration import with_open_choices

MENU = "The hall is dark.\n\n1. Light a torch\n2. Wait"


class LoadOpenChoicesTest(SimpleTestCase):
    """A file that could hide the choice buttons stops the server."""

    def load(self, text: str) -> OpenChoices:
        """The words a file holding ``text`` gives."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "open-choices.toml"
            path.write_text(text, encoding="utf-8")
            return load_open_choices(path)

    def test_the_settings_hold_the_configured_file(self):
        self.assertEqual(
            load_open_choices(settings.GM_OPEN_CHOICES_FILE), open_choices()
        )

    def test_the_phrases_are_the_line_and_the_list_as_matched(self):
        words = self.load(
            'line = " Do **As** you like. "\nalready_said = [" Or ELSE "]'
        )

        self.assertEqual(words.line, "Do **As** you like.")
        self.assertEqual(words.phrases, ("do as you like.", "or else"))

    def test_a_file_that_cannot_serve_is_refused(self):
        said = 'already_said = ["or else"]'
        refused = {
            "not TOML": "line = ",
            "no line": said,
            "an empty line": f'line = " "\n{said}',
            "a line of markers only": f'line = "****"\n{said}',
            "a line that is not text": f"line = 3\n{said}",
            "a line that breaks in two": f'line = "Do as\\nyou like."\n{said}',
            "no phrases": 'line = "Do as you like."',
            "an empty list": 'line = "Do as you like."\nalready_said = []',
            "a blank phrase": 'line = "Do as you like."\nalready_said = ["a", " "]',
            "a phrase of markers only": 'line = "Do as."\nalready_said = ["**"]',
            "a phrase that is not text": 'line = "Do as you like."\nalready_said = [1]',
        }
        for label, text in refused.items():
            with self.subTest(label), self.assertRaises(ImproperlyConfigured):
                self.load(text)

    def test_a_missing_file_is_refused(self):
        with TemporaryDirectory() as directory, self.assertRaises(ImproperlyConfigured):
            load_open_choices(Path(directory) / "absent.toml")


class ConfiguredLineTest(SimpleTestCase):
    """The line the server adds is the configured one, added once."""

    @override_settings(
        GM_OPEN_CHOICES=OpenChoices(
            line="**Your** call.", phrases=("your call.", "or else")
        )
    )
    def test_a_reworded_line_is_added_and_never_doubled(self):
        said = with_open_choices(MENU)

        self.assertEqual(said, f"{MENU}\n\n**Your** call.")
        self.assertEqual(with_open_choices(said), said)

    def test_case_and_markers_do_not_hide_a_phrase(self):
        said = f"{MENU}\n\nOr **ANY** *other* action."

        self.assertEqual(with_open_choices(said), said)
