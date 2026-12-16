"""The sheet, its export and the Games Master's prompt say which rolls being hurt
counts against (#372).

Spencer ruled on 2026-12-15 that the injury table's penalty is not on every
roll, and injury-thresholds-death.md lists which. The sheet, its help and its
export say it in short, in ``config/characters-refusals.toml``'s
``[injury_table]`` words, and the prompt in its own
(``gm.engine.render_injury_rolls``); these tests hold both to the page's list.
"""

import re
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from battle.tests.magic_fixtures import DEFAULT_MAGIC_RULES
from characters.help_text import help_text, injury_table_words
from characters.models import Character, CurrentCondition, PoolReading
from gm.engine import render_injury_rolls

PAGE = (
    Path(settings.BASE_DIR)
    / "reference/content/public-rules/characters/injury-thresholds-death.md"
)

#: Each roll on the page's list, and the words the short form names it by.
SAID_AS = {
    "Initiative": ("initiative",),
    "An attack, and the roll to confirm a critical": ("attacks",),
    "A grapple attempt": ("grapples",),
    "Breaking free of a hold, or disengaging from hand-to-hand": (
        "breaking free of a hold",
        "disengaging from it",
    ),
    "Drawing a dagger in hand-to-hand": ("drawing a dagger in hand-to-hand",),
    "Casting a spell, and aiming it": ("casting", "aiming"),
    "The Anchor Roll, to regain control of a Runaway": ("Anchor Roll",),
    "Keeping your feet when you are pushed with nowhere to go": ("keeping your feet",),
    "A skill or attribute check": ("skill and attribute checks",),
    "Damage, from a weapon or a spell": ("damage",),
    "Healing": ("healing",),
    "The 1d6 on a fumble": ("1d6 on a fumble",),
    "The 1d6 for which way a missed Ball goes": ("which way a missed Ball goes",),
    "A survival save": ("survival save",),
}

#: Where the short form turns from the rolls that count to those that don't.
TURN = "It doesn't count against"


def page_list() -> dict[str, str]:
    """``{roll: "Yes" or "No"}``, the page's list of rolls."""
    return dict(
        re.findall(r"^\| ([^|]+?) +\| (Yes|No) +\|$", PAGE.read_text(), re.MULTILINE)
    )


def hurt_condition() -> CurrentCondition:
    """A character at -1: Fatigue 15 of 30, Body unhurt."""
    character = Character()
    return CurrentCondition.from_pools(
        (
            PoolReading(15, character._pool_injury_thresholds(30)),
            PoolReading(20, character._pool_injury_thresholds(20)),
        )
    )


class InjuryTableWordsTest(SimpleTestCase):
    """The short form agrees with the page, and no surface says "all rolls"."""

    def test_every_roll_on_the_page_has_its_words(self):
        self.assertEqual(set(page_list()), set(SAID_AS))

    def test_each_roll_is_on_the_side_the_page_puts_it(self):
        for source, short_form in (
            ("the sheet", injury_table_words().counts_against),
            ("the prompt", render_injury_rolls(DEFAULT_MAGIC_RULES.runaway)),
        ):
            counted, not_counted = short_form.split(TURN)
            for roll, answer in page_list().items():
                side = counted if answer == "Yes" else not_counted
                other = not_counted if answer == "Yes" else counted
                for phrase in SAID_AS[roll]:
                    with self.subTest(source, roll=roll, phrase=phrase):
                        self.assertIn(phrase, side)
                        self.assertNotIn(phrase, other)

    def test_the_readout_lists_the_rolls_and_links_the_page(self):
        character = Character()
        thresholds = character._pool_injury_thresholds(30)
        thresholds["survival_save_target"] = 12
        html = render_to_string(
            "characters/_injury_thresholds.html",
            {
                "thresholds": {"fatigue": thresholds, "body": thresholds},
                "condition": hurt_condition(),
                "character": character,
            },
        )
        href = reverse(
            "reference:view",
            args=["public-rules/characters/injury-thresholds-death"],
        )
        self.assertInHTML("−1 to most rolls at or below", html)
        self.assertInHTML("−2 to most rolls from", html)
        self.assertIn(f'<a href="{href}">', html)
        self.assertIn("Being hurt counts against initiative", html)
        self.assertNotIn("all rolls", html)

    def test_the_state_is_the_configured_words(self):
        self.assertEqual(hurt_condition().state, "−1 to most rolls")

    def test_the_help_does_not_say_all_rolls(self):
        self.assertNotIn("all rolls", help_text()["injury_thresholds"])
