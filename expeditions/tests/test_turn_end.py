"""The end of a turn (#583): who has still to act, beside each fighter how
their turn stands, Next turn once everybody who can act has acted, and End turn,
which asks first, before that."""

import re
from http import HTTPStatus

from django.test import Client
from django.utils.html import escape

from battle.models import Battle
from battle.return_links import battle_address
from characters.models import Character
from common.test_helpers import create_character, mark_gate_passed
from expeditions import combat, combat_views, encounters, workbench
from expeditions.dice import HeldDie
from expeditions.models import KIND_TURN, Pairing
from expeditions.panels import ARRANGED_PANELS, PANEL_COMBAT, TURN_PANELS
from expeditions.resolve import PAYLOAD_OPTION
from expeditions.seating import DEFENDING, DODGING, figure_ref, member_ref
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import LiveBoard, set_stance
from .older_release import hold_the_old_way
from .test_encounter_views import found
from .test_refine import form_fields
from .test_workbench_resolve import ResolveTestCase

#: What stands beside a fighter still to act: not acting, no deed, no reason.
NOTHING = (False, "", "")


class TurnEndTestCase(LiveBoard, ResolveTestCase):
    """Kael, then Mira, then the wolf, their rolls for initiative in."""

    def setUp(self) -> None:
        super().setUp()
        self.login_as(self.game_master)
        self.roll_initiative_as_shown()
        for ref, total in (
            (self.kael_ref, 50),
            (self.mira_ref, 40),
            (self.wolf_ref, 30),
        ):
            self.set_initiative_as_shown(ref, total)
        self.wolf_name = self.wolf.display_name

    def standing(self) -> workbench.TurnStanding:
        self.expedition.refresh_from_db()
        return workbench.turn_standing(self.expedition)

    def refs_to_act(self) -> list[str]:
        return [card.ref for card in self.standing().to_act]

    def marks(self) -> dict[str, tuple[bool, str, str]]:
        """How each fighter's turn stands, as the list shows it."""
        return {
            row.ref: (row.is_acting, row.deed, row.cannot) for row in self.read().order
        }

    def lists(self) -> dict[str, tuple[str, list[tuple[str, str]]]]:
        """The list for initiative as the page writes it: what each row says
        of the fighter, and the marks beside it."""
        return {
            ref: (
                re.sub(r"<[^>]*>", "", item.split(' <span class="expedition-chip"')[0]),
                re.findall(r'data-turn-mark="(\w+)">([^<]*)<', item),
            )
            for ref, item in re.findall(
                r'<li data-initiative-ref="([^"]*)"[^>]*>(.*?)</li>', self.page(), re.S
            )
        }

    def begins_the_next_turn(self) -> None:
        """Everybody acts and Next turn is pressed: three rolls are owed."""
        self.everybody_acts()
        combat.next_turn(self.expedition.pk, self.game_master, self.turn())

    def takes(self, ref: str, stance: str, on: bool = True) -> None:
        """Take a stance by hand, or let it go."""
        set_stance(self.expedition.pk, self.game_master, ref, stance, on)

    def dies(self, *characters: Character) -> None:
        Character.objects.filter(pk__in=[one.pk for one in characters]).update(
            is_alive=False, death_cause="a fall"
        )

    def the_wolf_falls(self) -> None:
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])

    def everybody_acts(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.strike(self.mira_ref, self.wolf_ref)
        self.strike(self.wolf_ref, self.kael_ref)

    def page(self) -> str:
        return self.client.get(self.url("dashboard")).content.decode()

    def bench_in(self, content: str) -> str:
        return found(r'<section class="expedition-workbench".*?</section>', content)

    def turn(self) -> int:
        self.expedition.refresh_from_db()
        return self.expedition.turn


class BesideEachFighterTest(TurnEndTestCase):
    def test_the_marks_follow_the_turn_and_undo_takes_them_back(self) -> None:
        said = words().workbench
        acting = (True, "", "")
        # The first to move is on the workbench unasked (issue #579).
        self.assertEqual(
            self.marks(),
            {self.kael_ref: acting, self.mira_ref: NOTHING, self.wolf_ref: NOTHING},
        )
        self.choose(actor=self.kael_ref)
        before = self.marks()
        self.assertEqual(before[self.kael_ref], acting)
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        struck = said.deed_attacked.format(target=self.wolf_name)
        self.assertEqual(
            self.marks(),
            {
                self.kael_ref: (False, struck, ""),
                self.mira_ref: acting,
                self.wolf_ref: (False, said.deed_defended, ""),
            },
        )
        self.undo_last()
        self.assertEqual(self.marks(), before)

    def test_a_stance_taken_by_hand_is_said_as_what_they_did(self) -> None:
        said = words().workbench
        for ref, stance, deed in (
            (self.mira_ref, DEFENDING, said.deed_defended),
            (self.wolf_ref, DODGING, said.deed_dodged),
        ):
            self.takes(ref, stance)
            with self.subTest(stance=stance):
                self.assertEqual(self.marks()[ref], (False, deed, ""))

    def test_a_stance_corrected_by_hand_is_said_as_the_later_one(self) -> None:
        said = words().workbench
        self.takes(self.wolf_ref, DEFENDING)
        self.takes(self.wolf_ref, DODGING)
        self.assertEqual(self.marks()[self.wolf_ref][1], said.deed_dodged)
        # Let go, it was their action all the same; and so it is corrected
        # back.
        self.takes(self.wolf_ref, DODGING, on=False)
        self.assertEqual(self.marks()[self.wolf_ref][1], said.deed_dodged)
        self.takes(self.wolf_ref, DEFENDING)
        self.assertEqual(self.marks()[self.wolf_ref][1], said.deed_defended)

    def test_a_response_corrected_by_hand_is_said_as_the_later_one(self) -> None:
        said = words().workbench
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        self.assertEqual(self.marks()[self.wolf_ref][1], said.deed_defended)
        self.takes(self.wolf_ref, DODGING)
        self.assertEqual(self.marks()[self.wolf_ref][1], said.deed_dodged)

    def test_nothing_done_after_an_attack_renames_it(self) -> None:
        said = words().workbench
        self.strike(self.kael_ref, self.wolf_ref)
        attacked = said.deed_attacked.format(target=self.wolf_name)
        self.strike(self.wolf_ref, self.kael_ref, DEFENDING)
        self.assertEqual(self.marks()[self.kael_ref][1], attacked)
        self.takes(self.kael_ref, DODGING)
        self.assertEqual(self.marks()[self.kael_ref][1], attacked)

    def test_a_response_does_not_rename_a_stance_taken_by_hand(self) -> None:
        self.takes(self.kael_ref, DODGING)
        self.strike(self.wolf_ref, self.kael_ref, DEFENDING)
        self.assertEqual(self.marks()[self.kael_ref][1], words().workbench.deed_dodged)

    def test_undo_takes_back_a_stance_taken_by_hand_and_then_the_blow(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        struck = self.marks()[self.kael_ref][1]
        self.takes(self.mira_ref, DODGING)
        self.undo_last()
        self.assertEqual(self.marks()[self.mira_ref][1], "")
        self.assertEqual(self.marks()[self.kael_ref][1], struck)
        self.undo_last()
        self.assertEqual(self.marks()[self.kael_ref][1], "")

    def test_before_any_roll_is_in_everybody_is_listed_and_marked(self) -> None:
        said = words()
        self.begins_the_next_turn()
        self.takes(self.kael_ref, DODGING)
        self.dies(self.mira)
        cannot = said.combat_panel.initiative_cannot_act.format(
            reason=said.combat_panel.dead
        )
        marks = {
            "Kael": [("acted", said.workbench.deed_dodged)],
            "Mira": [("cannot", cannot)],
            self.wolf_name: [],
        }
        self.assertEqual(
            dict(self.lists().values()),
            {
                said.workbench.actor_entry.format(
                    name=name, initiative=said.workbench.initiative_not_rolled
                ): beside
                for name, beside in marks.items()
            },
        )

    def test_one_who_joined_is_listed_after_the_order_and_marked(self) -> None:
        said = words().workbench
        (late,) = self.stand()
        ref = figure_ref(late.pk)
        self.takes(ref, DEFENDING)
        listed = self.lists()
        self.assertEqual(
            list(listed), [self.kael_ref, self.mira_ref, self.wolf_ref, ref]
        )
        self.assertEqual(
            listed[ref],
            (
                said.actor_entry.format(
                    name=late.display_name, initiative=said.initiative_not_rolled
                ),
                [("acted", said.deed_defended)],
            ),
        )

    def test_one_whose_character_cannot_be_played_says_so(self) -> None:
        unfinished = create_character(self.player, name="Half Made", fatigue_roll=None)
        PartyMembership.objects.create(party=self.party, character=unfinished)
        self.assertEqual(
            self.marks()[member_ref(unfinished.pk)][2],
            words().combat_panel.initiative_cannot_act.format(
                reason=words().workbench.not_playable
            ),
        )

    def test_an_action_of_their_own_is_named_as_the_rules_name_it(self) -> None:
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        for option in read.options:
            if option.why_not or option.is_free:
                continue
            with self.subTest(option=option.name):
                self.choose(actor=self.kael_ref)
                self.choose(actor=self.kael_ref, target=workbench.NOBODY)
                self.choose(
                    actor=self.kael_ref, target=workbench.NOBODY, letter=option.letter
                )
                event = self.resolve_now()
                named = event.payload[PAYLOAD_OPTION]
                deed = self.marks()[self.kael_ref][1]
                self.assertIn(
                    deed,
                    (
                        words().workbench.deed_own.format(option=named.lower()),
                        words().workbench.deed_defended,
                        words().workbench.deed_dodged,
                    ),
                )
                self.undo_last()
                self.assertEqual(self.marks()[self.kael_ref][1], "")

    def test_one_who_cannot_act_says_why(self) -> None:
        said = words().combat_panel
        self.the_wolf_falls()
        self.dies(self.mira)
        self.on_a_live_board(self.kael)
        self.assertEqual(
            {ref: cannot for ref, (_acting, _deed, cannot) in self.marks().items()},
            {
                ref: said.initiative_cannot_act.format(reason=reason)
                for ref, reason in (
                    (self.wolf_ref, said.unconscious),
                    (self.mira_ref, said.dead),
                    (self.kael_ref, words().workbench.held_by_a_battle),
                )
            },
        )

    def test_the_list_writes_them_beside_the_names_and_nothing_else(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.dies(self.mira)
        self.choose(actor="")
        beside = {ref: marks for ref, (_said, marks) in self.lists().items()}
        marks = self.marks()
        self.assertEqual(
            beside,
            {
                self.kael_ref: [("acted", escape(marks[self.kael_ref][1]))],
                self.mira_ref: [("cannot", escape(marks[self.mira_ref][2]))],
                self.wolf_ref: [],
            },
        )


class WhoHoldsTheTurnOpenTest(TurnEndTestCase):
    def test_whoever_can_act_and_has_not_does(self) -> None:
        everybody = [self.kael_ref, self.mira_ref, self.wolf_ref]
        self.assertEqual(self.refs_to_act(), everybody)
        # The wolf's own action is spent in answer.
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        self.assertEqual(self.refs_to_act(), [self.mira_ref])
        self.strike(self.mira_ref, self.wolf_ref)
        self.assertEqual(self.refs_to_act(), [])
        self.assertTrue(self.standing().is_over)

    def test_nobody_down_dead_or_held_by_a_battle_does(self) -> None:
        self.the_wolf_falls()
        self.dies(self.mira)
        self.assertEqual(self.refs_to_act(), [self.kael_ref])
        self.on_a_live_board(self.kael)
        standing = self.standing()
        self.assertTrue(standing.is_over)
        self.assertEqual(
            [card.ref for card in standing.held_by_battles], [self.kael_ref]
        )
        self.assertEqual(len(standing.reasons), 2)
        # Freed, or up again, they do.
        Battle.objects.update(status=Battle.STATUS_FINISHED)
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])
        self.assertEqual(self.refs_to_act(), [self.kael_ref, self.wolf_ref])

    def test_with_nobody_able_to_act_from_the_start_it_is_over_and_says_so(
        self,
    ) -> None:
        self.the_wolf_falls()
        self.dies(self.kael, self.mira)
        self.assertTrue(self.standing().is_over)
        over = self.bench_in(self.page())
        self.assertIn('id="expedition-turn-over"', over)
        self.assertIn("<p>Nobody is left to act this turn.</p>", over)

    def test_one_who_owes_a_roll_for_initiative_does_though_they_dodge(self) -> None:
        self.everybody_acts()
        (late,) = self.stand()
        ref = figure_ref(late.pk)
        self.takes(ref, DODGING)
        self.assertEqual(self.refs_to_act(), [ref])
        with self.assertRaises(MovedOn):
            combat.next_turn(self.expedition.pk, self.game_master, 0)
        self.roll_initiative_as_shown()
        self.assertTrue(self.standing().is_over)

    def test_an_empty_table_has_no_turn_to_end(self) -> None:
        for one in (self.wolf, *self.expedition.figures.exclude(pk=self.wolf.pk)):
            encounters.remove_figure(self.expedition.pk, self.game_master, one.pk)
        self.expedition.party.memberships.all().delete()
        self.assertFalse(self.standing().is_over)
        self.assertNotIn('id="expedition-workbench-foot"', self.page())


class TheServerEnforcesItTest(TurnEndTestCase):
    def test_next_turn_is_refused_while_somebody_can_act(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        answer = self.assert_refused(
            self.post_json(self.url("next_turn"), {"turn": "0"}),
            f"Mira and {self.wolf_name} have not acted. No turn was begun.",
            TURN_PANELS,
        )
        self.assertIn('id="expedition-end-turn"', answer["panels"][PANEL_COMBAT])
        self.assertEqual(self.turn(), 0)

    def test_next_turn_from_a_page_drawn_before_an_action_was_undone(self) -> None:
        self.everybody_acts()
        turn = form_fields(
            found(r'<form[^>]*/combat/next-turn/".*?</form>', self.page())
        )
        self.undo_last()
        response = self.post_json(self.url("next_turn"), {"turn": turn["turn"]})
        self.assertEqual(response.status_code, HTTPStatus.CONFLICT)
        self.assertEqual(self.turn(), 0)

    def test_next_actor_with_nobody_left_to_go_on_to_draws_the_turn_over(self) -> None:
        """The last who could act fell while the page stood: the button it
        still shows is refused, and what there is to press is drawn."""
        self.strike(self.kael_ref, self.wolf_ref)
        self.strike(self.mira_ref, self.wolf_ref)
        read = self.choose(actor=self.kael_ref)
        self.the_wolf_falls()
        answer = self.assert_refused(
            self.post_json(self.url("workbench_next_actor"), {"seen": read.mark}),
            words().workbench.next_actor_none,
            ARRANGED_PANELS,
        )
        self.assertIn('id="expedition-next-turn"', answer["panels"][PANEL_COMBAT])

    def test_end_turn_begins_the_next_exactly_as_next_turn_does(self) -> None:
        self.choose(actor=self.kael_ref)
        event = combat.end_turn(
            self.expedition.pk, self.game_master, 0, self.standing().mark
        )
        self.assertEqual((event.kind, event.payload["turn"]), (KIND_TURN, 1))
        self.assertEqual(self.turn(), 1)
        # The workbench lets go of its choices, and initiative is owed again.
        self.assertEqual(self.read().actor, "")
        self.assertEqual(len(self.initiative_shown()), 3)

    def test_end_turn_without_the_names_it_asked_with_is_refused(self) -> None:
        self.assert_refused(
            self.post_json(self.url("end_turn"), {"turn": "0"}),
            words().refusals.nothing_seen,
        )
        self.assertEqual(self.turn(), 0)

    def test_end_turn_is_refused_once_the_names_have_changed(self) -> None:
        moved = words().refusals.end_turn_moved_on
        asked = self.standing().mark

        # One more to act, one fewer, and nobody left at all.
        for change in (
            lambda: self.stand(),
            lambda: self.strike(self.kael_ref, self.wolf_ref),
        ):
            change()
            self.assert_refused(
                self.post_json(self.url("end_turn"), {"turn": "0", "without": asked}),
                moved,
                TURN_PANELS,
            )
            asked = self.standing().mark
        # Held by a battle, Mira is named still: the question is the same.
        named = {card.ref for card in self.standing().left_out}
        self.on_a_live_board(self.mira)
        self.assertEqual({card.ref for card in self.standing().left_out}, named)
        self.assertEqual(self.turn(), 0)

    def test_end_turn_is_refused_once_everybody_has_acted(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.strike(self.mira_ref, self.wolf_ref)
        asked = self.standing().mark
        self.strike(self.wolf_ref, self.kael_ref)
        for without in (asked, self.standing().mark):
            with self.subTest(without=without), self.assertRaises(MovedOn) as refused:
                combat.end_turn(self.expedition.pk, self.game_master, 0, without)
            self.assertEqual(str(refused.exception), words().refusals.end_turn_moved_on)

    def test_a_player_may_do_neither(self) -> None:
        self.logout()
        self.login_as(self.player)
        for name in ("next_turn", "end_turn"):
            with self.subTest(name=name):
                response = self.post_json(
                    self.url(name), {"turn": "0", "without": self.standing().mark}
                )
                self.assertIn(
                    response.status_code, (HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND)
                )
        self.assertEqual(self.turn(), 0)


class WhatKeepsTheTurnOpenIsSaidTest(TurnEndTestCase):
    """End turn's question and Next turn's refusal, read as the Game Master
    does: nobody who has acted is said not to have."""

    def assert_said(self, still_open: str, asked: str) -> None:
        """The two sentences, as the page and the server write them."""
        form = found(r'<form[^>]*id="expedition-end-turn-form".*?</form>', self.page())
        question = f"{still_open} {asked}"
        self.assertIn(f'data-expedition-confirm="{escape(question)}"', form)
        self.assertIn(f"required> {escape(question)}</label>", form)
        with self.assertRaises(MovedOn) as refused:
            combat.next_turn(self.expedition.pk, self.game_master, self.turn())
        self.assertEqual(str(refused.exception), f"{still_open} No turn was begun.")

    def test_everybody_has_acted_and_those_who_joined_dodge(self) -> None:
        self.everybody_acts()
        (late,) = self.stand()
        name = late.display_name
        self.assert_said(f"{name} has not acted.", "End the turn without them?")
        asked = self.standing().mark
        self.takes(figure_ref(late.pk), DODGING)
        self.assert_said(
            f"{name} has acted, but their roll for initiative is not accepted yet.",
            "End the turn all the same?",
        )
        # The question is another, though it names the same fighter.
        with self.assertRaises(MovedOn):
            combat.end_turn(self.expedition.pk, self.game_master, 0, asked)
        (later,) = self.stand()
        self.takes(figure_ref(later.pk), DODGING)
        names = workbench.listed([card.name for card in self.standing().to_act])
        self.assertIn(later.display_name, names)
        self.assert_said(
            f"{names} have acted, but their rolls for initiative are not accepted yet.",
            "End the turn all the same?",
        )

    def test_a_turn_just_begun_and_some_dodge_by_hand(self) -> None:
        self.begins_the_next_turn()
        everybody = workbench.listed([card.name for card in self.standing().to_act])
        self.assert_said(f"{everybody} have not acted.", "End the turn without them?")
        self.takes(self.kael_ref, DODGING)
        others = workbench.listed(
            [card.name for card in self.standing().to_act if card.name != "Kael"]
        )
        self.assert_said(
            "Kael has acted, but their roll for initiative is not accepted yet. "
            f"{others} have not acted.",
            "End the turn without them?",
        )
        self.takes(self.mira_ref, DEFENDING)
        both = workbench.listed(
            [
                card.name
                for card in self.standing().to_act
                if card.name != self.wolf_name
            ]
        )
        self.assert_said(
            f"{both} have acted, but their rolls for initiative are not accepted yet. "
            f"{self.wolf_name} has not acted.",
            "End the turn without them?",
        )


class WithoutScriptsTest(TurnEndTestCase):
    """The forms sent as a browser with no scripts sends them."""

    def setUp(self) -> None:
        super().setUp()
        self.browser = Client(enforce_csrf_checks=True)
        self.browser.force_login(self.game_master)
        mark_gate_passed(self.browser)

    def fields(self, name: str) -> dict[str, str]:
        """Every field of the form that posts there, its box ticked."""
        content = self.browser.get(self.url("dashboard")).content.decode()
        return form_fields(
            found(rf'<form[^>]*action="{self.url(name)}".*?</form>', content)
        )

    def test_end_turn_ticked_ends_it_and_shows_the_dashboard(self) -> None:
        fields = self.fields("end_turn")
        self.assertEqual(fields[combat_views.CONFIRMED], "1")
        response = self.browser.post(self.url("end_turn"), fields)
        self.assertRedirects(
            response, self.url("dashboard"), fetch_redirect_response=False
        )
        self.assertEqual(self.turn(), 1)

    def test_end_turn_not_ticked_is_refused_in_words(self) -> None:
        fields = self.fields("end_turn")
        del fields[combat_views.CONFIRMED]
        response = self.browser.post(self.url("end_turn"), fields)
        self.assertEqual(response.status_code, HTTPStatus.BAD_REQUEST)
        self.assertEqual(response.json()["error"], words().refusals.nothing_seen)
        self.assertEqual(self.turn(), 0)

    def test_a_page_fallen_behind_begins_nothing_and_shows_the_dashboard(self) -> None:
        end_turn = self.fields("end_turn")
        self.everybody_acts()
        next_turn = self.fields("next_turn")
        for name, fields, turn in (
            ("end_turn", end_turn, 0),
            ("next_turn", next_turn, 1),
            ("next_turn", next_turn, 1),
        ):
            with self.subTest(name=name, turn=turn):
                response = self.browser.post(self.url(name), fields)
                self.assertRedirects(
                    response, self.url("dashboard"), fetch_redirect_response=False
                )
                self.assertEqual(self.turn(), turn)

    def test_next_turn_begins_it_and_a_forged_press_does_not(self) -> None:
        self.everybody_acts()
        fields = self.fields("next_turn")
        forged = {
            name: value
            for name, value in fields.items()
            if name != "csrfmiddlewaretoken"
        }
        self.assertEqual(
            self.browser.post(self.url("next_turn"), forged).status_code,
            HTTPStatus.FORBIDDEN,
        )
        self.assertEqual(self.turn(), 0)
        self.browser.post(self.url("next_turn"), fields)
        self.assertEqual(self.turn(), 1)


class TheFootOfTheWorkbenchTest(TurnEndTestCase):
    """The one place that holds what to press next."""

    def buttons(self) -> set[str]:
        """Which of the three the page draws; each is drawn once, and on."""
        content = self.page()
        foot = re.search(
            r'<div class="expedition-workbench-next" id="expedition-workbench-foot"'
            r".*?</section>",
            content,
            re.S,
        )
        drawn = set()
        for name in ("next-turn", "workbench-next-actor", "end-turn"):
            tag = f'id="expedition-{name}"'
            if tag not in content:
                continue
            self.assertEqual(content.count(tag), 1)
            assert foot is not None
            button = found(rf"<button[^>]*{tag}[^>]*>", foot.group(0))
            self.assertNotIn(" disabled", button)
            drawn.add(name)
        return drawn

    def test_next_actor_and_end_turn_until_it_is_over_then_next_turn(self) -> None:
        self.choose(actor=self.kael_ref)
        both = {"workbench-next-actor", "end-turn"}
        self.assertEqual(self.buttons(), both)
        self.strike(self.kael_ref, self.wolf_ref)
        self.assertEqual(self.buttons(), both)
        self.strike(self.mira_ref, self.wolf_ref)
        # The wolf, the last, is chosen: there is nobody else to move on to.
        self.assertEqual(self.read().actor, self.wolf_ref)
        self.assertEqual(self.buttons(), {"end-turn"})
        self.strike(self.wolf_ref, self.kael_ref)
        self.assertEqual(self.buttons(), {"next-turn"})
        self.undo_last()
        self.assertEqual(self.buttons(), {"end-turn"})

    def test_the_note_says_a_turn_begins_by_either_button(self) -> None:
        said = words()
        note = found(r'<p[^>]*id="expedition-initiative-note".*?</p>', self.page())
        for button in (
            said.combat_panel.next_turn_button,
            said.workbench.end_turn_button,
        ):
            self.assertIn(f"“{button}”", note)

    def test_the_question_names_whoever_has_not_acted_and_whoever_is_held(
        self,
    ) -> None:
        said = words().workbench
        self.strike(self.kael_ref, self.wolf_ref)
        self.on_a_live_board(self.mira)
        question = self.standing().question
        self.assertEqual(
            question,
            f"{self.wolf_name} and Mira have not acted. End the turn without them?",
        )
        form = found(r'<form[^>]*id="expedition-end-turn-form".*?</form>', self.page())
        self.assertIn(f'data-expedition-confirm="{escape(question)}"', form)
        self.assertIn(
            f'data-expedition-confirm-label="{escape(said.end_turn_button)}"', form
        )
        Battle.objects.update(is_deleted=True)
        self.dies(self.mira)
        self.assertEqual(
            self.standing().question,
            f"{self.wolf_name} has not acted. End the turn without them?",
        )


class TheTurnIsOverTest(TurnEndTestCase):
    def test_that_it_is_over_stands_before_every_choice(self) -> None:
        """What is left to choose, for what uses no action, is folded away
        under it."""
        self.strike(self.wolf_ref, self.kael_ref)
        self.strike(self.kael_ref, self.wolf_ref)
        self.on_a_live_board(self.mira)
        said = words().workbench
        bench = self.bench_in(self.page())
        folded = found(
            r'<details[^>]*id="expedition-turn-over-change"[^>]*>.*?</details>', bench
        )
        self.assertNotRegex(folded.split(">")[0], r"\bopen\b")
        self.assertIn('id="expedition-workbench-actor"', folded)
        bench = bench.replace(folded, "")
        self.assertIn(escape(said.turn_over_heading.format(turn=0)), bench)
        self.assertIn(escape(said.turn_over_note), bench)
        idle = found(
            r'<div id="expedition-turn-over-idle">.*?</div>',
            bench,
        )
        battle = Battle.objects.get()
        self.assertIn(battle_address(battle.pk, self.expedition.pk), idle)
        self.assertIn("Mira", idle)
        for gone in (
            "<select",
            'id="expedition-workbench-form"',
            'id="expedition-workbench-options"',
            'id="expedition-workbench-responses"',
            'id="expedition-workbench-line"',
            'id="expedition-action"',
            "data-roll",
        ):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, bench)
        for gone in (
            'id="expedition-workbench-options"',
            'id="expedition-workbench-responses"',
            'id="expedition-action"',
        ):
            with self.subTest(gone_from_the_fold=gone):
                self.assertNotIn(gone, folded)
        # The last result still.
        self.assertIn('id="expedition-workbench-last-blow"', bench)

    def test_undo_of_the_last_action_brings_the_choices_back(self) -> None:
        self.everybody_acts()
        self.assertIn('id="expedition-turn-over"', self.page())
        response = self.post_json(self.url("undo"), {"sequence": self.shown_undo()})
        bench = self.bench_in(response.json()["panels"][PANEL_COMBAT])
        self.assertNotIn('id="expedition-turn-over"', bench)
        self.assertIn('id="expedition-workbench-form"', bench)
        self.assertEqual(self.read().actor, self.wolf_ref)

    def test_dice_held_the_old_way_when_it_ends_are_let_go_by_the_next_press(
        self,
    ) -> None:
        """Their thrower fell with them held, and he was the last to act."""
        self.strike(self.kael_ref, self.wolf_ref)
        self.strike(self.mira_ref, self.wolf_ref)
        self.chosen()
        hold_the_old_way(self.expedition.pk, self.game_master, HeldDie(self.hit()))
        self.the_wolf_falls()
        self.assertTrue(self.standing().is_over)
        self.assertTrue(Pairing.objects.exclude(stated=[]).exists())
        combat.let_go_of_old_dice(self.expedition.pk, self.game_master)
        bench = self.bench_in(self.page())
        self.assertFalse(Pairing.objects.exclude(stated=[]).exists())
        self.assertIn('id="expedition-next-turn"', bench)


class OneWhoHasActedChosenAgainTest(TurnEndTestCase):
    def test_the_page_says_so_and_offers_next_actor_and_a_target_alone(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.choose(actor=self.kael_ref)
        bench = self.bench_in(self.page())
        self.assertIn(
            f'id="expedition-workbench-acted">{escape(self.read().actor_acted)}<',
            bench,
        )
        self.assertIn('id="expedition-workbench-actor"', bench)
        button = found(r'<button[^>]*id="expedition-workbench-next-actor"[^>]*>', bench)
        self.assertIn('class="button"', button)
        self.assertIn(escape(words().workbench.acted_free_left), bench)
        self.assertIn('id="expedition-workbench-target"', bench)
        for gone in (
            'id="expedition-workbench-options"',
            'id="expedition-workbench-calls"',
            'id="expedition-workbench-responses"',
            'id="expedition-action-form"',
        ):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, bench)


class WhatAResponseCostsTest(TurnEndTestCase):
    def test_it_is_said_among_the_responses_before_one_is_chosen(self) -> None:
        read = self.kael_at_the_wolf()
        letter = self.the_attack(read).letter
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter)
        said = words().workbench
        cost = said.response_spends_action.format(
            responses=said.response_defending, name=self.wolf_name
        )
        self.assertEqual((read.response, read.order_note), ("", cost))
        responses = found(
            r'<fieldset[^>]*id="expedition-workbench-responses".*?</fieldset>',
            self.page(),
        )
        self.assertIn(
            f'<p class="expedition-next-step" id="expedition-workbench-order-note">'
            f"{escape(cost)}</p>",
            responses,
        )
        self.assertLess(responses.index(escape(cost)), responses.index("<input"))


class NothingIsRefusedThatIsOfferedTest(TurnEndTestCase):
    def test_accept_is_never_on_the_page_where_it_would_be_refused(self) -> None:
        """At each choice, an Accept sent all the same is refused exactly
        where the page has its button switched off."""
        for given in (
            {"actor": ""},
            {"actor": self.kael_ref, "target": self.wolf_ref},
            {"actor": self.kael_ref, "target": workbench.NOBODY},
        ):
            with self.subTest(given=given):
                if given.get("target"):
                    self.choose(actor=self.kael_ref)
                self.choose(**given)
                accept = found(
                    r'<button[^>]*id="expedition-action-accept"[^>]*>', self.page()
                )
                self.assertIn(" disabled", accept)
                with self.assertRaises(ExpeditionRefusal):
                    self.resolve_now()
