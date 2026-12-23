"""A wording file's role placeholders are filled as the file is read
(tarmar-studio #321), so a rename in config/role-names.toml reaches every
sentence and no sentence spells a name."""

import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from common.role_names import (
    ROLE_PLACEHOLDERS,
    RoleName,
    RoleNames,
    role_names,
    role_placeholders,
)
from common.wording import load_wording, sentence, sentences

#: Names no shipped file uses, so a sentence can show them only by being filled.
NAMES = RoleNames(
    human=RoleName(
        formal="Referee",
        formal_plural="Referees",
        informal="Rf",
        informal_plural="Rfs",
    ),
    ai=RoleName(
        formal="Auto-Referee",
        formal_plural="Auto-Referees",
        informal="Auto-Rf",
        informal_plural="Auto-Rfs",
    ),
)
ROLES = role_placeholders(NAMES)


@dataclass(frozen=True)
class Words:
    plain: str = sentence()
    named: str = sentence("name")
    table: dict[str, str] = sentences("count")


@dataclass(frozen=True)
class Wording:
    common: Words


class LoadWordingFillsRolesTest(SimpleTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "w.toml"

    def load(self, plain: str, named: str, entry: str) -> Words:
        self.path.write_text(
            f'[common]\nplain = "{plain}"\nnamed = "{named}"\n'
            f'[common.table]\none = "{entry}"\n',
            encoding="utf-8",
        )
        return load_wording(self.path, Wording, "WORDS_FILE", names=NAMES).common

    def test_every_role_is_filled_in_a_sentence_that_declares_no_names(self):
        """A role placeholder needs no declaring: any sentence may name one."""
        plain = " ".join(f"{{{placeholder}}}" for placeholder in ROLE_PLACEHOLDERS)
        words = self.load(plain, "{name}", "{count}")
        self.assertEqual(
            words.plain,
            " ".join(ROLES[placeholder] for placeholder in ROLE_PLACEHOLDERS),
        )

    def test_the_other_names_are_left_for_the_code(self):
        words = self.load("x", "{name} asks the {dm}", "{count} for the {game_masters}")
        self.assertEqual(words.named, f"{{name}} asks the {ROLES['dm']}")
        self.assertEqual(words.named.format(name="Aldwin"), "Aldwin asks the Rf")
        self.assertEqual(words.table["one"], "{count} for the Referees")

    def test_a_literal_brace_stays_escaped_where_the_code_formats(self):
        """A sentence the code formats keeps ``{{`` as ``{{``, so formatting it
        still prints one brace."""
        words = self.load("x", "{{set}} by the {game_master}: {name}", "{count}")
        self.assertEqual(words.named, "{{set}} by the Referee: {name}")
        self.assertEqual(words.named.format(name="n"), "{set} by the Referee: n")

    def test_an_unknown_name_is_still_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            self.load("the {gm}", "{name}", "{count}")

    def test_the_configured_names_fill_by_default(self):
        """Without ``names`` the loader reads role-names.toml's."""
        self.path.write_text(
            '[common]\nplain = "{game_master}"\nnamed = "{name}"\n'
            '[common.table]\none = "{count}"\n',
            encoding="utf-8",
        )
        words = load_wording(self.path, Wording, "WORDS_FILE").common
        self.assertNotIn("{", words.plain)
        self.assertEqual(words.plain, role_placeholders(role_names())["game_master"])


class NoSentenceDeclaresARoleTest(SimpleTestCase):
    def test_a_placeholder_named_like_a_role_is_refused(self):
        """The loader fills every role placeholder, so a declared ``{dm}``
        would lose its caller's value without a word."""
        for placeholder in ROLE_PLACEHOLDERS:
            for declare in (sentence, sentences):
                with self.subTest(placeholder=placeholder, declare=declare):
                    with self.assertRaisesRegex(ValueError, placeholder):
                        declare("name", placeholder)
