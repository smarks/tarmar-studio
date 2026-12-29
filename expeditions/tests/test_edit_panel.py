"""The dashboard's edit panel (#427): a character's sheet, framed on the page.

The name of a party member, or of a person among the monsters (#576), opens
their sheet in the panel, and nothing on the page opens it any other way. The
dashboard may frame this site's own
pages and no other page may. After a save on the sheet the dashboard tells the
member's sheet-changed address, which answers with the member's card, the
combat panel and the log, and marks a pairing holding dice with the member in it: it says
its figures may have changed until its dice are resolved or started over.
"""

import re
from html import unescape
from unittest import mock

from django.urls import reverse

from characters import services as character_services
from characters.embedding import embedded_sheet_address
from characters.models import Character
from common.framing import FRAME_ANCESTORS, FRAME_SOURCES
from common.test_helpers import create_character
from common.tests.test_csp import ENFORCED_HEADER, directives
from expeditions import combat, falls, services
from expeditions.cards import member_card_name
from expeditions.combat import read_exchange
from expeditions.dice import Owed
from expeditions.models import Pairing
from expeditions.panels import HAPPENED_PANELS, PANEL_LOG
from expeditions.views import PANEL_COMBAT
from expeditions.wording import words
from parties.models import Party, PartyMembership

from .helpers import (
    ExpeditionTestCase,
    pair,
    start_over,
)
from .test_stated import StatedTestCase

SHEET_CHANGED = "member_sheet_changed"
PERSON_SHEET_CHANGED = "figure_sheet_changed"
SHEET_CHANGED_MARK = "data-sheet-changed"


class EditPanelPageTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)

    def dashboard(self) -> str:
        return unescape(self.client.get(self.url("dashboard")).content.decode())

    def test_the_dashboard_may_frame_this_site_and_nothing_else(self):
        response = self.client.get(self.url("dashboard"))
        policy = directives(response[ENFORCED_HEADER])
        self.assertEqual(policy[FRAME_SOURCES], ["'self'"])
        # Only the frame's own directive is loosened.
        self.assertEqual(policy[FRAME_ANCESTORS], ["'none'"])
        self.assertEqual(response["X-Frame-Options"], "DENY")

    def test_no_other_expedition_page_may_frame_anything(self):
        response = self.client.get(reverse("expeditions:list"))
        policy = directives(response[ENFORCED_HEADER])
        self.assertEqual(policy[FRAME_SOURCES], ["'none'"])

    def test_a_member_s_name_opens_the_sheet_in_the_panel(self):
        content = self.dashboard()
        self.assertIn(
            f'data-expedition-edit-panel="{embedded_sheet_address(self.kael.pk)}"',
            content,
        )
        self.assertIn(
            words().edit_panel.open_editor.format(name=self.kael.name), content
        )
        self.assertIn('data-expedition-edit-panel-name="Kael"', content)

    def test_the_name_is_a_link_to_the_sheet_that_says_it_edits(self):
        """With no script it leads to the same editor, and the word after the
        name says what a press does (#576)."""
        (name,) = re.findall(
            rf'<a [^>]*data-focus-key="member-{self.kael.pk}"[^>]*>',
            self.dashboard(),
        )
        self.assertIn(f'href="{reverse("characters:edit", args=[self.kael.pk])}"', name)
        self.assertIn(f'data-edit-cue="{words().edit_panel.name_cue}"', name)

    def test_nothing_shows_the_sheet_only_to_read(self):
        """Issue #576: no Sheet button and no drawer, on an ended expedition
        either, whose members' names still open the editor."""
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.dashboard()
        self.assertNotIn("data-expedition-sheet", content)
        self.assertNotIn("drawer", content)
        self.assertIn(embedded_sheet_address(self.kael.pk), content)

    def test_a_monster_s_name_opens_nothing(self):
        (wolf,) = self.stand()
        content = self.dashboard()
        card = content.split(f'data-expedition-card="figure-{wolf.pk}"')[1]
        self.assertIn(
            f'<strong class="expedition-figure-name">{wolf.display_name}</strong>',
            card.split("</li>")[0],
        )
        self.assertNotIn(self.url(PERSON_SHEET_CHANGED, wolf.pk), content)

    def test_each_member_s_card_names_where_it_is_drawn_again_from(self):
        content = self.dashboard()
        self.assertIn(
            f'data-expedition-repaint="{self.url(SHEET_CHANGED, self.kael.pk)}"',
            content,
        )

    def test_the_panel_is_on_the_page_with_its_words(self):
        content = self.dashboard()
        said = words().edit_panel
        self.assertIn('id="expedition-edit-panel"', content)
        self.assertIn("js/expedition-edit-panel.js", content)
        for sentence in (said.heading, said.frame_title, said.close, said.waiting):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, content)


class SheetChangedTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        (self.wolf,) = self.stand()
        pair(
            self.expedition.pk,
            combat.member_ref(self.kael.pk),
            combat.figure_ref(self.wolf.pk),
        )

    def tell(self, character_id: int):
        return self.client.post(self.url(SHEET_CHANGED, character_id))

    def test_a_game_master_gets_the_card_the_combat_panel_and_the_log(self):
        self.login_as(self.game_master)
        kinds = self.kinds()
        response = self.tell(self.kael.pk)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertTrue(answer["success"])
        self.assertEqual(list(answer["cards"]), [member_card_name(self.kael.pk)])
        self.assertIn("Kael", answer["cards"][member_card_name(self.kael.pk)])
        self.assertEqual(tuple(answer["panels"]), HAPPENED_PANELS)
        self.assertNotIn("said", answer)
        # No log line is written.
        self.assertEqual(self.kinds(), kinds)

    def test_revived_on_their_sheet_the_answer_no_longer_stops_undo(self):
        """Whether Undo is stopped is read from the sheet, so the log is drawn
        again with it."""
        self.login_as(self.game_master)
        falls.mark_dead(
            self.expedition.pk,
            self.game_master,
            combat.member_ref(self.kael.pk),
            "a fall",
        )
        stopped = 'id="expedition-undo-stopped"'
        self.assertIn(stopped, self.tell(self.kael.pk).json()["panels"][PANEL_LOG])
        character_services.revive(self.kael.pk, actor=self.game_master)
        log = self.tell(self.kael.pk).json()["panels"][PANEL_LOG]
        self.assertNotIn(stopped, log)
        self.assertIn('id="expedition-undo"', log)

    def test_no_held_dice_no_mark_and_no_word_of_a_change(self):
        self.login_as(self.game_master)
        answer = self.tell(self.kael.pk).json()
        self.assertNotIn(SHEET_CHANGED_MARK, answer["panels"][PANEL_COMBAT])
        self.assertFalse(Pairing.objects.filter(sheet_changed_while_held=True).exists())

    def test_a_player_is_refused(self):
        self.login_as(self.player)
        self.assertEqual(self.tell(self.kael.pk).status_code, 403)

    def test_a_character_outside_the_party_is_not_found(self):
        self.login_as(self.game_master)
        stranger = self.create_player(username="repaint-stranger")
        outsider = create_character(stranger, name="Outsider")
        with mock.patch("expeditions.views.note_sheet_changed") as noted:
            self.assertEqual(self.tell(outsider.pk).status_code, 404)
        # Refused before anything is marked.
        noted.assert_not_called()

    def test_with_the_party_gone_or_disbanded_nobody_is_on_its_roster(self):
        """Not found, in the dashboard's words, and not a server error
        (Opusmarrow's review): an expedition outlives its party."""
        self.login_as(self.game_master)
        Party.objects.filter(pk=self.party.pk).update(is_deleted=True)
        with mock.patch("expeditions.views.note_sheet_changed") as noted:
            disbanded = self.tell(self.kael.pk)
            self.party.delete()
            gone = self.tell(self.kael.pk)
        for response in (disbanded, gone):
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json()["error"], words().refusals.not_found)
        noted.assert_not_called()

    def test_a_member_taken_off_the_roster_while_the_answer_is_drawn_is_not_found(
        self,
    ):
        """Nothing locks the roster between asking whether the character is
        on it and drawing their card. Removed in another tab in between,
        there is no card to draw: not found, in the dashboard's words, and
        not a server error."""
        self.login_as(self.game_master)

        def removed_meanwhile(expedition, character_id: int) -> None:
            PartyMembership.objects.filter(
                party=self.party, character_id=character_id
            ).delete()

        with mock.patch(
            "expeditions.views.note_sheet_changed", side_effect=removed_meanwhile
        ) as noted:
            response = self.tell(self.kael.pk)
        noted.assert_called_once()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], words().refusals.not_found)

    def test_a_member_deleted_in_the_panel_is_drawn_as_the_dashboard_draws_them(self):
        self.login_as(self.game_master)
        Character.objects.filter(pk=self.kael.pk).update(is_deleted=True)
        response = self.tell(self.kael.pk)
        self.assertEqual(response.status_code, 200)
        card = response.json()["cards"][member_card_name(self.kael.pk)]
        self.assertIn("expedition-member-gone", card)
        # Not drawn again on a later save: it has no sheet in the panel.
        self.assertNotIn("data-expedition-repaint", card)
        dashboard = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(card.strip(), dashboard)


class HeldDiceSheetChangedTest(StatedTestCase):
    """Kael's die stated against the wolf: the pairing holds it."""

    def setUp(self):
        super().setUp()
        self.state(self.a_hit())
        self.assertTrue(self.held())
        # The page drawn throws the die that is due next, on the site's dice.
        self.never.stop()
        self.login_as(self.game_master)

    def tell(self, character_id: int) -> str:
        answer = self.client.post(
            reverse(
                f"expeditions:{SHEET_CHANGED}", args=[self.expedition.pk, character_id]
            )
        ).json()
        return unescape(answer["panels"][PANEL_COMBAT])

    def marked(self, pairing: Pairing) -> bool:
        return Pairing.objects.get(pk=pairing.pk).sheet_changed_while_held

    def dashboard(self) -> str:
        return unescape(
            self.client.get(
                reverse("expeditions:dashboard", args=[self.expedition.pk])
            ).content.decode()
        )

    def test_the_held_pairing_says_its_figures_may_have_changed(self):
        markup = self.tell(self.kael.pk)
        self.assertTrue(self.marked(self.mine))
        self.assertIn(SHEET_CHANGED_MARK, markup)
        self.assertIn(words().edit_panel.held_dice_changed, markup)

    def test_it_is_said_with_the_changed_member_as_the_target_too(self):
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        self.state(self.a_hit(self.wolf_at_kael), self.wolf_at_kael)
        markup = self.tell(self.kael.pk)
        self.assertTrue(self.marked(self.wolf_at_kael))
        self.assertEqual(markup.count(SHEET_CHANGED_MARK), 1)

    def test_a_pairing_holding_no_dice_is_not_marked(self):
        self.tell(self.kael.pk)
        self.assertFalse(self.marked(self.wolf_at_kael))

    def test_a_save_to_someone_outside_the_pairing_says_nothing_of_it(self):
        markup = self.tell(self.mira.pk)
        self.assertFalse(self.marked(self.mine))
        self.assertNotIn(SHEET_CHANGED_MARK, markup)

    def test_it_stays_said_on_every_drawing_of_the_dashboard(self):
        self.tell(self.kael.pk)
        self.assertIn(words().edit_panel.held_dice_changed, self.dashboard())
        self.assertIn(words().edit_panel.held_dice_changed, self.dashboard())

    def test_it_stays_while_the_dice_are_still_held(self):
        self.tell(self.kael.pk)
        stored = Pairing.objects.get(pk=self.mine.pk)
        stored.save(update_fields=["stated"])
        self.assertTrue(self.marked(self.mine))

    def test_starting_over_takes_it_away(self):
        self.tell(self.kael.pk)
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        self.assertFalse(self.marked(self.mine))
        self.assertNotIn(SHEET_CHANGED_MARK, self.dashboard())

    def test_resolving_the_dice_takes_it_away(self):
        self.tell(self.kael.pk)
        damage = read_exchange(self.fresh(self.mine)).owed
        assert damage is not None
        self.assertNotIsInstance(self.state(damage.minimum), Owed)
        self.assertEqual(self.held(), [])
        self.assertFalse(self.marked(self.mine))

    def test_a_copy_read_before_the_mark_still_takes_it_away_with_the_dice(self):
        before = Pairing.objects.get(pk=self.mine.pk)
        self.tell(self.kael.pk)
        before.stated = []
        before.save(update_fields=["stated"])
        self.assertFalse(self.marked(self.mine))

    def test_a_whole_save_with_no_dice_takes_it_away(self):
        self.tell(self.kael.pk)
        stored = Pairing.objects.get(pk=self.mine.pk)
        stored.stated = []
        stored.save()
        self.assertFalse(self.marked(self.mine))

    def test_a_mark_with_no_dice_held_says_nothing(self):
        """Written around save() (an update of its own), the mark alone is not
        drawn: the words are about dice held."""
        Pairing.objects.filter(pk=self.mine.pk).update(
            stated=[], sheet_changed_while_held=True
        )
        self.assertNotIn(SHEET_CHANGED_MARK, self.dashboard())

    def test_a_copy_read_before_the_dice_saving_other_facts_leaves_it(self):
        """A copy read with no dice held writes only what it saves: the dice
        held since, and the mark beside them, stand."""
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        before = Pairing.objects.get(pk=self.mine.pk)
        self.state(self.a_hit())
        self.tell(self.kael.pk)
        before.modifier = 2
        before.save(update_fields=["modifier"])
        self.assertTrue(self.held())
        self.assertTrue(self.marked(self.mine))

    def test_a_save_of_other_facts_leaves_it(self):
        self.tell(self.kael.pk)
        stored = Pairing.objects.get(pk=self.mine.pk)
        stored.modifier = 2
        stored.save(update_fields=["modifier"])
        self.assertTrue(self.marked(self.mine))
