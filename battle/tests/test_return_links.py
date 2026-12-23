"""The way back to the battle setup and to a battle (``battle.return_links``).

The character creator and the sheet used to say "Back to the battle setup"
to everybody they were sent by, a battle's lobby included (tarmar-studio
#427's review). Each says where it really leads now, in configured words.
"""

from django.test import override_settings
from django.urls import reverse

from battle.refusal_words import BattleRefusalWords
from battle.tests.test_setup_views import make_draft
from common.test_helpers import BaseTestCase, create_character
from common.wording import fixed_wording

with_fixed_words = override_settings(
    BATTLE_REFUSAL_WORDS=fixed_wording(BattleRefusalWords)
)


@with_fixed_words
class WayBackWordsTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.character = create_character(self.dm, name="Morwen")

    def link_for(self, url):
        sheet = self.client.get(
            reverse("characters:edit", args=[self.character.pk]), {"next": url}
        )
        creator = self.client.get(reverse("characters:create"), {"next": url})
        self.assertEqual(sheet.context["return_link"], creator.context["return_link"])
        self.assertContains(sheet, 'id="setup-return-link"')
        return sheet.context["return_link"]

    def test_the_setup_s_way_back_is_the_setup_s(self):
        setup_url = reverse("battle:setup", args=[make_draft(self.dm).pk])
        link = self.link_for(setup_url)
        self.assertEqual(
            (link.url, link.label, link.note, link.action_url),
            (setup_url, "return_link.setup", "return_link.setup_note", ""),
        )

    def test_a_battle_s_way_back_is_the_battle_s_not_the_setup_s(self):
        battle_url = reverse("battle:detail", args=[12345])
        link = self.link_for(battle_url)
        self.assertEqual(
            (link.url, link.label, link.note),
            (battle_url, "return_link.battle", "return_link.battle_note"),
        )
