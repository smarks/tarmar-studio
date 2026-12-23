"""The import notice, the Fatigue roll's history lines and what a draft's
pools wait for are configuration (tarmar-studio #249).

Under the string rule (2026-10-17) these are words a player reads and someone
may want to reword. Each test runs under fixed words, so it pins no shipped
sentence: what the code returns is the configured sentence with its names
filled, and the code holds no words of its own.
"""

from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from battle.tests.rulings_words import with_fixed_words
from characters.import_service import player_import_notice
from characters.models import Character
from characters.rules import character_rules
from characters.services import apply_fatigue_roll
from characters.tests.fixed_refusals import with_fixed_refusals
from common.tests.refusal_scan import literal_returns, literal_words

ROOT = Path(settings.BASE_DIR)


class NoSentenceWrittenInCodeTest(SimpleTestCase):
    """The three sites hold no words a player reads (#249)."""

    def test_the_import_notice_writes_no_words(self):
        self.assertEqual(
            literal_words(
                ROOT / "characters/import_service.py",
                functions=frozenset({"player_import_notice"}),
            ),
            [],
        )

    def test_the_fatigue_rolls_history_lines_are_configured(self):
        self.assertEqual(
            literal_returns(ROOT / "characters/services.py", {"apply_fatigue_roll"}),
            [],
        )

    def test_what_the_pools_wait_for_writes_no_words(self):
        self.assertEqual(
            literal_words(
                ROOT / "gm/ledger.py",
                functions=frozenset({"pools_pending", "pools_needed"}),
            ),
            [],
        )
        template = (ROOT / "gm/templates/gm/_panel_sheet.html").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("Needs {{ ledger.pools_pending }} first", template)
        self.assertEqual(template.count('title="{{ ledger.pools_needed }}"'), 2)


@with_fixed_words
@with_fixed_refusals
class TheWordsAreTheConfiguredOnesTest(SimpleTestCase):
    def test_the_notice_is_its_two_sentences_filled(self):
        notice = player_import_notice(
            {}, {}, left_out=("a dagger", "a sword"), site_rolls_kept=("a height",)
        )
        self.assertEqual(
            notice,
            "import_service.player_import_dropped a dagger; common.and_word a sword "
            "import_service.own_export_kept a height",
        )
        self.assertEqual(player_import_notice({}, {}), "")

    def test_a_stated_fatigue_roll_is_its_configured_line(self):
        dice = character_rules().fatigue_roll.dice
        self.assertEqual(
            apply_fatigue_roll(Character(), 9),
            f"history.fatigue_roll_set {dice} 9",
        )

    @patch("characters.services.roll_expression", return_value=([3, 4], 7))
    def test_a_rolled_fatigue_roll_is_its_configured_line(self, _roll):
        dice = character_rules().fatigue_roll.dice
        self.assertEqual(
            apply_fatigue_roll(Character()),
            f"history.fatigue_roll_rolled {dice} 3 common.and_word 4 7",
        )
