"""The controls a live battle on the hex board would refuse are off, with the
refusal beside them (tarmar-studio #522).

A held character's survival save is the battle's to roll and their wounds the
battle's to write, so the dashboard refuses a save for them, and an Undo of a
line that would write to them. These tests hold each such button to being
disabled with the refusal's own words, and sweep the page for one that is not.
"""

import re
from collections.abc import Iterator

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from battle.models import Battle
from characters import services as character_services
from characters.models import Character
from expeditions import damage_set, services, undo, workbench
from expeditions.models import Expedition, ExpeditionEvent
from expeditions.resolve import FATIGUE_LOST, PAYLOAD_SEATS
from expeditions.seating import figure_ref, member_ref
from expeditions.services import ExpeditionRefusal, set_member_pools
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import (
    LiveBoard,
    pair,
    resolve_pairing,
    roll_member_save,
    survival_save_showing,
)
from .test_close_and_undo import A_BLOW
from .test_encounter_views import found
from .test_refine import form_fields
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase

#: What a box drawn empty is sent with: a name, a cause or a number.
TYPED = "1"


class ControlsInBattleTestCase(LiveBoard, WorkbenchPanelTestCase):
    """Mira of the party and a person met, both dying on live boards."""

    def setUp(self):
        super().setUp()
        self.mira_ref = member_ref(self.mira.pk)
        self.person = self.a_person()
        self.person_ref = figure_ref(self.person.pk)
        character = self.person.character
        assert character is not None
        self.character = character

    def dying(self, *characters: Character) -> None:
        """Leave each deep enough below nothing to owe a survival save."""
        for character in characters:
            Character.objects.filter(pk=character.pk).update(
                fatigue_damage=character.pools()[0] * 2
            )

    def pools_set(self, character: Character) -> ExpeditionEvent:
        """A member's pools set on the dashboard: a line Undo offers."""
        fatigue, body = character.pools()
        return set_member_pools(
            self.expedition.pk,
            self.game_master,
            character.pk,
            fatigue=fatigue - 1,
            body=body,
        )

    def offered(self) -> undo.Offer:
        return undo.offer(Expedition.objects.get(pk=self.expedition.pk))


class TheSaveIsTheBattlesTest(ControlsInBattleTestCase):
    def cards(self) -> dict[str, tuple[str, str]]:
        """Each card that offers a survival save: the card, and whose."""
        content = self.content()
        return {
            "party row": (
                found(
                    rf'<li class="expedition-member[^>]*data-character-id="{self.mira.pk}".*?</li>',
                    content,
                ),
                self.mira.name,
            ),
            "combat card": (self.card(self.mira_ref, self.panel(content)), "Mira"),
            "person's combat card": (
                self.card(self.person_ref, self.panel(content)),
                self.character.name,
            ),
            "person's card": (
                found(
                    rf'<li class="expedition-figure expedition-person[^>]*data-figure-id="{self.person.pk}".*?</li>',
                    content,
                ),
                self.character.name,
            ),
        }

    def button(self, card: str) -> str:
        """The save's button, its opening tag."""
        label = re.escape(escape(words().party_panel.survival_save_button))
        return found(rf"<button[^>]*>{label}</button>", card)

    def test_each_button_is_off_with_the_refusal_beside_it(self):
        self.on_a_live_board(self.mira, self.character)
        self.dying(self.mira, self.character)
        for name, (card, who) in self.cards().items():
            with self.subTest(card=name):
                button = self.button(card)
                self.assertIn(" disabled", button)
                described = found(r'(?<=aria-describedby=")[^"]+', button)
                reason = found(rf'<p[^>]*id="{described}"[^>]*>.*?</p>', card)
                refused = character_services.survival_save_on_the_board(who)
                self.assertIn(escape(refused), reason)

    def test_the_reason_is_what_the_save_is_refused_with(self):
        self.on_a_live_board(self.mira, self.character)
        self.dying(self.mira, self.character)
        for character in (self.mira, self.character):
            with self.subTest(character=character.name):
                self.assertEqual(
                    character_services.survival_save_refusal(
                        Character.objects.get(pk=character.pk), is_game_master=True
                    ),
                    character_services.survival_save_on_the_board(character.name),
                )

    def test_with_no_battle_each_is_on(self):
        self.dying(self.mira, self.character)
        for name, (card, _who) in self.cards().items():
            with self.subTest(card=name):
                self.assertNotIn(" disabled", self.button(card))
                self.assertNotIn("aria-describedby", self.button(card))

    def test_each_is_on_again_at_the_next_draw_once_the_battle_has_finished(self):
        self.on_a_live_board(self.mira, self.character)
        self.dying(self.mira, self.character)
        for name, (card, _who) in self.cards().items():
            with self.subTest(card=name, battle="live"):
                self.assertIn(" disabled", self.button(card))
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        for name, (card, _who) in self.cards().items():
            with self.subTest(card=name, battle="finished"):
                self.assertNotIn(" disabled", self.button(card))
                self.assertNotIn("aria-describedby", self.button(card))

    def test_the_person_s_card_links_the_battle(self):
        battle = self.on_a_live_board(self.character)
        card, _who = self.cards()["person's card"]
        address = reverse("battle:detail", args=[battle.pk])
        self.assertIn(f'<a href="{address}">{escape(battle.name)}</a>', card)


class UndoWaitsForTheBattleTest(ControlsInBattleTestCase):
    def a_blow(self) -> ExpeditionEvent:
        """The wolf's bite on Kael, which hurts him."""
        at_kael = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        return resolve_pairing(
            self.expedition.pk,
            self.game_master,
            at_kael.pk,
            None,
            roller=Named(*A_BLOW),
        )

    def a_set_damage(self) -> ExpeditionEvent:
        """That bite's damage set by hand, to more than it took."""
        blow = self.a_blow()
        shown = damage_set.setting(Expedition.objects.get(pk=self.expedition.pk), blow)
        line = damage_set.set_damage(
            self.expedition.pk,
            self.game_master,
            blow.sequence,
            shown.seen,
            shown.fatigue + 1,
            shown.body,
        )
        assert isinstance(line, ExpeditionEvent)
        return line

    def a_made_save(self) -> ExpeditionEvent:
        """Kael, dying, makes his survival save."""
        self.dying(self.kael)
        with survival_save_showing(1, 1, 1):
            return roll_member_save(self.expedition.pk, self.game_master, self.kael.pk)

    def undo_button(self, content: str) -> str:
        """Undo's button, its opening tag."""
        return found(r'<button[^>]*id="expedition-undo"[^>]*>', content)

    def assert_page_says(self, why_not: str, content: str) -> None:
        """The page gives this as why Undo is stopped."""
        self.assertIn(
            escape(words().log.undo_cannot.format(reason=why_not)),
            found(r'<[^>]*id="expedition-undo-stopped".*?</', content),
        )

    def refused_with(self, offered: undo.Offer) -> str:
        """What a press of the Undo offered is refused with."""
        assert offered.event is not None
        with self.assertRaises(ExpeditionRefusal) as refused:
            undo.undo(self.expedition.pk, self.game_master, offered.event.sequence)
        self.assertNotIsInstance(refused.exception, undo.SetAside)
        return str(refused.exception)

    def assert_waits_for_the_battle(self, line: ExpeditionEvent) -> None:
        """Undo of the newest line, which wrote to Kael, is off with its
        refusal beside it while a battle holds him, and on again after."""
        self.assertEqual((self.offered().event, self.offered().why_not), (line, ""))
        self.on_a_live_board(self.kael)
        offered = self.offered()
        self.assertEqual(offered.event, line)
        self.assertEqual(offered.why_not, self.refusal_of("Kael"))
        self.assertEqual(offered.why_not, self.refused_with(offered))
        content = self.content()
        self.assertIn(
            ' disabled aria-describedby="expedition-undo-stopped"',
            self.undo_button(content),
        )
        self.assert_page_says(offered.why_not, content)
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        self.assertEqual((self.offered().event, self.offered().why_not), (line, ""))
        content = self.content()
        self.assertNotIn(" disabled", self.undo_button(content))
        self.assertNotIn("expedition-undo-stopped", content)

    def test_pools_set(self):
        self.assert_waits_for_the_battle(self.pools_set(self.kael))

    def test_a_blow(self):
        self.assert_waits_for_the_battle(self.a_blow())

    def test_a_set_damage(self):
        self.assert_waits_for_the_battle(self.a_set_damage())

    def test_a_made_save(self):
        self.assert_waits_for_the_battle(self.a_made_save())

    def test_two_held_one_away_from_the_table_are_named_as_undo_names_them(self):
        """A line that hurt two, both held since, the first of them out of
        the party: the page names the one the undo stops at."""
        at_person = pair(self.expedition.pk, self.kael_ref, self.person_ref)
        line = resolve_pairing(
            self.expedition.pk,
            self.game_master,
            at_person.pk,
            None,
            roller=Named(*A_BLOW),
        )
        for side in line.payload[PAYLOAD_SEATS]:
            side[FATIGUE_LOST] = 1
        line.save(update_fields=["payload"])
        PartyMembership.objects.filter(character=self.kael).delete()
        self.on_a_live_board(self.kael, self.character)
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        self.assertEqual(set(services.live_fights(expedition)), {self.character.pk})
        refused = self.refused_with(self.offered())
        self.assertEqual(refused, self.refusal_of("Kael"))
        self.assert_page_says(refused, self.content())

    def test_a_line_an_undo_would_set_aside_stays_on(self):
        """One dead since on a live board: a press passes over the line, so
        that what is older can be undone."""
        self.pools_set(self.mira)
        self.on_a_live_board(self.mira)
        Character.objects.filter(pk=self.mira.pk).update(is_alive=False)
        offered = self.offered()
        assert offered.event is not None
        self.assertEqual(offered.why_not, "")
        with self.assertRaises(undo.SetAside):
            undo.undo(self.expedition.pk, self.game_master, offered.event.sequence)

    def test_a_line_that_took_nothing_from_them_stays_on(self):
        """Their stance and place at the table are the dashboard's own."""
        self.pools_set(self.kael)
        self.on_a_live_board(self.mira)
        self.assertEqual(self.offered().why_not, "")

    def test_the_offer_reads_one_query_more_and_a_second_only_for_one_held(self):
        """Whether a battle holds anybody the line writes to; and, when one
        does, their records, for who the undo would stop at."""
        self.pools_set(self.mira)
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        for held, more in ((False, 1), (True, 2)):
            with self.subTest(held=held):
                if held:
                    self.on_a_live_board(self.mira)
                with CaptureQueriesContext(connection) as alone:
                    event, _why = undo.next_undo(expedition)
                    undo._question(expedition, event)
                    undo._last_stands(expedition, event)
                with self.assertNumQueries(len(alone) + more):
                    undo.offer(expedition)


class NoEnabledButtonIsRefusedForTheBattleTest(ControlsInBattleTestCase):
    """The class of #522, swept: a button that is on is not one the live
    battle refuses."""

    def enabled_posts(self, content: str) -> Iterator[tuple[str, bool, dict[str, str]]]:
        """Every form with a submit button that is on: where it posts,
        whether as the dashboard's own JSON, and its fields. What was drawn
        empty is typed in, and a pool set one lower, so that no post stops at
        an earlier refusal."""
        for form in re.findall(r"<form.*?</form>", content, re.S):
            live = re.sub(
                r"<fieldset[^>]* disabled.*?</fieldset>", "", form, flags=re.S
            )
            buttons = re.findall(r'<button type="submit"[^>]*>', live)
            if all(" disabled" in button for button in buttons):
                continue
            action = found(r'(?<=action=")[^"]*', form)
            checked = re.sub(
                r'<input(?=[^>]*type="radio")(?![^>]*\bchecked\b)[^>]*>', "", form
            )
            fields = {
                name: value or TYPED for name, value in form_fields(checked).items()
            }
            for pool in ("fatigue", "body"):
                if re.fullmatch(r"-?\d+", fields.get(pool, "")):
                    fields[pool] = str(int(fields[pool]) - 1)
            yield action, "data-expedition-action" in form, fields

    def test_every_post_the_page_offers_with_two_held_and_dying(self):
        """Kael's blow at the wolf is chosen, so that its roll waits, and the
        newest line set Mira's pools, so that Undo would write to her."""
        pair(self.expedition.pk, self.mira_ref, self.wolf_ref)
        for name, value in (
            ("actor", self.kael_ref),
            ("target", self.wolf_ref),
            ("letter", ""),
            ("response", workbench.RESPONSE_NONE),
        ):
            bench = self.bench()
            chosen = value or found(
                r'(?<=data-option=")[^"]+(?=" data-option-attack)', bench
            )
            answer = self.post("workbench_choose", {**self.form(bench), name: chosen})
            self.assertEqual(answer.status_code, 200, answer.content)
        self.pools_set(self.mira)
        self.on_a_live_board(self.mira, self.character)
        self.dying(self.mira, self.character)
        refusals = {
            escape(said(character.name))
            for character in (self.mira, self.character)
            for said in (
                self.refusal_of,
                character_services.survival_save_on_the_board,
            )
        }
        posts = list(self.enabled_posts(self.content()))
        addresses = [address for address, _as_json, _fields in posts]
        for name in ("workbench_state", "workbench_roll", "next_turn", "stance"):
            self.assertIn(self.url(name), addresses)
        for address, as_json, fields in posts:
            with self.subTest(address=address, fields=fields):
                with transaction.atomic():
                    answer = (
                        self.post_json(address, fields)
                        if as_json
                        else self.client.post(address, fields)
                    )
                    transaction.set_rollback(True)
                if answer.status_code < 400:
                    continue
                said = escape(answer.json().get("error", ""))
                self.assertNotIn(said, refusals)
