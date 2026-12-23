"""The battle status labels have one source, the model (#338 item 20)."""

import json
import re
from pathlib import Path

from django.template import Context, Template
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils.html import escape
from django.utils.text import capfirst

from battle.models import Battle
from battle.services import create_battle
from battle.wording import words
from common.test_helpers import BaseTestCase

ROOT = Path(__file__).resolve().parents[2]


class BattleStatusLabelsTagTest(SimpleTestCase):
    def test_it_renders_the_model_labels_for_battle_js(self):
        html = Template("{% load battle_status %}{% battle_status_labels %}").render(
            Context({})
        )

        match = re.fullmatch(
            r'<script id="battle-status-labels" type="application/json">(.*)</script>',
            html,
        )
        assert match is not None, html
        self.assertEqual(json.loads(match.group(1)), dict(Battle.STATUS_CHOICES))

    def test_both_status_chips_are_given_the_labels(self):
        for template in (
            "battle/templates/battle/battle_detail.html",
            "gm/templates/gm/_panel_battle.html",
        ):
            with self.subTest(template=template):
                text = (ROOT / template).read_text()
                self.assertIn('id="battle-status"', text)
                self.assertIn("{% battle_status_labels %}", text)

    def test_battle_js_does_not_restate_a_label(self):
        script = (ROOT / "static" / "js" / "battle.js").read_text()
        for _code, label in Battle.STATUS_CHOICES:
            if " " in label:
                with self.subTest(label=label):
                    self.assertNotIn(f"'{label}'", script)
        self.assertNotIn("STATUS_LABELS", script)


class TurnChipNamesWhatItCountsTest(BaseTestCase):
    """The Turn chip counts finished turns, so while turn N waits for a
    choice it reads N - 1; its label says so, in configured words (#362)."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm()
        self.login_as(self.game_master)
        self.battle = create_battle(self.game_master, name="Count", count=2, seed=3)

    def test_the_battle_page_chip_says_it_counts_turns_played(self):
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertContains(
            page,
            '<span class="battle-chip-label">'
            f"{escape(words().control.turns_played)}</span>"
            f'<strong id="battle-turn">{self.battle.turn_number}</strong>',
            html=False,
        )

    def test_the_battle_list_column_says_so_too(self):
        page = self.client.get(reverse("battle:list"))
        label = escape(capfirst(words().control.turns_played))
        self.assertContains(page, f"<th>{label}</th>")
        self.assertContains(page, f'data-label="{label}"')

    def test_the_game_master_panel_chip_takes_the_same_label(self):
        text = (ROOT / "gm/templates/gm/_panel_battle.html").read_text()
        self.assertIn(
            '<span class="battle-chip-label">{% turns_played_label %}</span>'
            '<strong id="battle-turn">',
            text,
        )
